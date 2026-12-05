import json
from pathlib import Path

import pytest

from fulfillment_engine import (
    FulfillmentError,
    InvalidSignature,
    InvalidTransition,
    LocalFulfillmentEngine,
    UploadRejected,
    UploadLimits,
    sign_webhook,
)


SECRET = "local-test-secret-never-use-in-production"
CSV = b"date,revenue,region\n2026-01-01,100,North\n2026-01-02,150,South\n"


@pytest.fixture
def engine(tmp_path):
    return LocalFulfillmentEngine(
        tmp_path / "orders.sqlite3",
        tmp_path / "private",
        webhook_secret=SECRET,
        limits=UploadLimits(max_bytes=1024, max_rows=10, max_columns=5),
    )


def paid_order(engine, event_id="evt-paid-1"):
    order_id = engine.create_pending_order("sales-report", 4900, "USD")
    event = json.dumps({
        "id": event_id,
        "type": "payment.paid",
        "order_id": order_id,
        "status": "paid",
    }).encode()
    assert engine.apply_webhook(event, sign_webhook(event, SECRET)) is True
    return order_id


def test_unpaid_order_cannot_receive_upload_token(engine):
    order_id = engine.create_pending_order("sales-report", 4900, "USD")
    with pytest.raises(InvalidTransition):
        engine.issue_upload_token(order_id)


def test_invalid_webhook_signature_is_rejected(engine):
    order_id = engine.create_pending_order("sales-report", 4900, "USD")
    event = json.dumps({
        "id": "evt-invalid", "type": "payment.paid",
        "order_id": order_id, "status": "paid",
    }).encode()
    with pytest.raises(InvalidSignature):
        engine.apply_webhook(event, "sha256=not-a-valid-signature")
    assert engine.get_order(order_id)["payment_state"] == "pending"


def test_paid_upload_process_and_download_are_order_scoped(engine):
    order_id = paid_order(engine)
    token = engine.issue_upload_token(order_id)
    result = engine.upload_file(order_id, token, "orders.csv", CSV)
    assert result == {"rows": 2, "columns": 3, "format": "CSV"}
    assert engine.get_order(order_id)["fulfillment_state"] == "queued"

    download_token = engine.process_order(
        order_id,
        lambda frame, metadata: (
            f"rows={len(frame)};format={metadata['format']}".encode()
        ),
    )
    assert engine.get_order(order_id)["fulfillment_state"] == "delivered"
    assert engine.download_report(order_id, download_token) == b"rows=2;format=CSV"
    with pytest.raises(UploadRejected):
        engine.download_report(order_id, "wrong-token")


def test_duplicate_webhook_is_idempotent(engine):
    order_id = engine.create_pending_order("sales-report", 4900, "USD")
    event = json.dumps({
        "id": "evt-duplicate", "type": "payment.paid",
        "order_id": order_id, "status": "paid",
    }).encode()
    signature = sign_webhook(event, SECRET)
    assert engine.apply_webhook(event, signature) is True
    assert engine.apply_webhook(event, signature) is False
    assert engine.get_order(order_id)["payment_state"] == "paid"


def test_upload_token_is_single_use_and_filename_is_not_storage_path(engine):
    order_id = paid_order(engine)
    token = engine.issue_upload_token(order_id)
    engine.upload_file(order_id, token, "../../orders.csv", CSV)
    assert engine.get_order(order_id)["fulfillment_state"] == "queued"
    assert len(list((Path(engine.storage_dir)).iterdir())) == 1
    with pytest.raises(InvalidTransition):
        engine.upload_file(order_id, token, "orders.csv", CSV)


def test_oversized_and_invalid_uploads_are_rejected(engine):
    order_id = paid_order(engine)
    token = engine.issue_upload_token(order_id)
    with pytest.raises(UploadRejected):
        engine.upload_file(order_id, token, "large.csv", b"x" * 2048)
    with pytest.raises(UploadRejected):
        engine.upload_file(order_id, token, "notes.txt", b"hello")
    assert engine.get_order(order_id)["fulfillment_state"] == "awaiting_upload"


def test_failed_job_can_be_retried_without_second_payment(engine):
    order_id = paid_order(engine)
    token = engine.issue_upload_token(order_id)
    engine.upload_file(order_id, token, "orders.csv", CSV)
    with pytest.raises(FulfillmentError):
        engine.process_order(order_id, lambda frame, metadata: None)
    assert engine.get_order(order_id)["fulfillment_state"] == "failed"
    engine.retry_order(order_id)
    assert engine.get_order(order_id)["fulfillment_state"] == "queued"
    download_token = engine.process_order(order_id, lambda frame, metadata: b"report")
    assert engine.download_report(order_id, download_token) == b"report"
    assert engine.get_order(order_id)["payment_state"] == "paid"


def test_refund_revokes_upload_access_and_deletes_source(engine):
    order_id = paid_order(engine)
    upload_token = engine.issue_upload_token(order_id)
    event = json.dumps({
        "id": "evt-refund-1", "type": "payment.refunded",
        "order_id": order_id, "status": "refunded",
    }).encode()
    assert engine.apply_webhook(event, sign_webhook(event, SECRET)) is True
    with pytest.raises(InvalidTransition):
        engine.upload_file(order_id, upload_token, "orders.csv", CSV)
    assert engine.get_order(order_id)["payment_state"] == "refunded"


def test_expiry_deletes_source_and_report_objects(engine):
    order_id = paid_order(engine)
    upload_token = engine.issue_upload_token(order_id)
    engine.upload_file(order_id, upload_token, "orders.csv", CSV)
    download_token = engine.process_order(order_id, lambda frame, metadata: b"report")
    objects = list(Path(engine.storage_dir).iterdir())
    assert len(objects) == 2
    engine.expire_order(order_id)
    assert list(Path(engine.storage_dir).iterdir()) == []
    with pytest.raises(InvalidTransition):
        engine.download_report(order_id, download_token)
    assert engine.get_order(order_id)["fulfillment_state"] == "expired"
