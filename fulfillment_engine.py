from __future__ import annotations

"""Local, testable one-time-report fulfillment prototype.

This is not a production payment integration. Webhook events are verified with a
configured HMAC secret, files live in a private local directory, and the caller
supplies the report builder. Production deployment requires private object
storage, a real provider adapter, secrets management, and operational controls.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import uuid
from typing import Callable

import pandas as pd

from upload_intelligence import read_dataset_upload


class FulfillmentError(Exception):
    """Base exception for safe, expected fulfillment failures."""


class InvalidSignature(FulfillmentError):
    pass


class InvalidTransition(FulfillmentError):
    pass


class UploadRejected(FulfillmentError):
    pass


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int = 10 * 1024 * 1024
    max_rows: int = 100_000
    max_columns: int = 250


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _token_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def sign_webhook(raw_body: bytes, secret: str) -> str:
    """Create the prototype HMAC signature used by tests and local adapter."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, sha256).hexdigest()
    return f"sha256={digest}"


class LocalFulfillmentEngine:
    """SQLite-backed order state machine with private local file storage."""

    def __init__(
        self,
        database_path: str | Path,
        storage_dir: str | Path,
        *,
        webhook_secret: str,
        limits: UploadLimits | None = None,
        upload_token_ttl: timedelta = timedelta(hours=2),
        download_token_ttl: timedelta = timedelta(days=3),
    ) -> None:
        if not webhook_secret:
            raise ValueError("A non-empty webhook secret is required.")
        self.database_path = str(database_path)
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.storage_dir, 0o700)
        except OSError:
            pass
        self.webhook_secret = webhook_secret
        self.limits = limits or UploadLimits()
        self.upload_token_ttl = upload_token_ttl
        self.download_token_ttl = download_token_ttl
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA journal_mode = WAL")
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    product_code TEXT NOT NULL,
                    amount_minor INTEGER NOT NULL CHECK(amount_minor > 0),
                    currency TEXT NOT NULL,
                    customer_email TEXT,
                    payment_state TEXT NOT NULL,
                    fulfillment_state TEXT NOT NULL,
                    upload_token_hash TEXT,
                    upload_token_expires TEXT,
                    upload_key TEXT,
                    report_key TEXT,
                    download_token_hash TEXT,
                    download_token_expires TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    safe_error_code TEXT
                );
                CREATE TABLE IF NOT EXISTS provider_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    received_at TEXT NOT NULL
                );
                """
            )

    def create_pending_order(
        self, product_code: str, amount_minor: int, currency: str, customer_email: str | None = None
    ) -> str:
        if not product_code.strip() or amount_minor <= 0 or len(currency) != 3:
            raise ValueError("A product, positive amount and three-letter currency are required.")
        order_id = str(uuid.uuid4())
        now = _iso(_utcnow())
        with self._connect() as db:
            db.execute(
                """INSERT INTO orders
                (id, product_code, amount_minor, currency, customer_email,
                 payment_state, fulfillment_state, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', 'awaiting_payment', ?, ?)""",
                (order_id, product_code.strip(), amount_minor, currency.upper(), customer_email, now, now),
            )
        return order_id

    def apply_webhook(self, raw_body: bytes, signature: str) -> bool:
        """Verify signature and apply one idempotent provider event.

        Expected normalized event shape:
        {"id":"evt_...", "type":"payment.paid|payment.refunded",
         "order_id":"...", "status":"paid|refunded"}
        Returns False for a previously processed event.
        """
        expected = sign_webhook(raw_body, self.webhook_secret)
        if not hmac.compare_digest(expected, signature or ""):
            raise InvalidSignature("Webhook signature verification failed.")
        try:
            event = json.loads(raw_body.decode("utf-8"))
            event_id = str(event["id"])
            event_type = str(event["type"])
            order_id = str(event["order_id"])
            status = str(event["status"])
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise FulfillmentError("Malformed payment event.") from exc
        if event_type not in {"payment.paid", "payment.refunded"}:
            raise FulfillmentError("Unsupported payment event type.")
        if (event_type, status) not in {("payment.paid", "paid"), ("payment.refunded", "refunded")}:
            raise FulfillmentError("Payment event state does not match its type.")

        now = _iso(_utcnow())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO provider_events(event_id, event_type, received_at) VALUES (?, ?, ?)",
                    (event_id, event_type, now),
                )
            except sqlite3.IntegrityError:
                db.rollback()
                return False
            order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                db.rollback()
                raise FulfillmentError("Payment event references an unknown order.")
            if event_type == "payment.paid":
                if order["payment_state"] != "pending":
                    db.rollback()
                    raise InvalidTransition("Only pending orders can become paid.")
                db.execute(
                    """UPDATE orders SET payment_state='paid',
                    fulfillment_state='awaiting_upload', updated_at=? WHERE id=?""",
                    (now, order_id),
                )
            else:
                if order["payment_state"] not in {"paid", "pending"}:
                    db.rollback()
                    raise InvalidTransition("Order cannot be refunded from its current state.")
                db.execute(
                    """UPDATE orders SET payment_state='refunded',
                    fulfillment_state='refunded', upload_token_hash=NULL,
                    download_token_hash=NULL, updated_at=? WHERE id=?""",
                    (now, order_id),
                )
            db.commit()
        if event_type == "payment.refunded":
            self._delete_order_objects(order_id)
        return True

    def issue_upload_token(self, order_id: str) -> str:
        token = secrets.token_urlsafe(32)
        expires = _iso(_utcnow() + self.upload_token_ttl)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if order is None or order["payment_state"] != "paid" or order["fulfillment_state"] != "awaiting_upload":
                db.rollback()
                raise InvalidTransition("A verified paid order awaiting upload is required.")
            db.execute(
                "UPDATE orders SET upload_token_hash=?, upload_token_expires=?, updated_at=? WHERE id=?",
                (_token_hash(token), expires, _iso(_utcnow()), order_id),
            )
            db.commit()
        return token

    def upload_file(self, order_id: str, token: str, filename: str, payload: bytes) -> dict:
        if not payload or len(payload) > self.limits.max_bytes:
            raise UploadRejected("File is empty or exceeds the configured byte limit.")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if order is None or order["payment_state"] != "paid" or order["fulfillment_state"] != "awaiting_upload":
                db.rollback()
                raise InvalidTransition("This order is not accepting an upload.")
            expiry = datetime.fromisoformat(order["upload_token_expires"]) if order["upload_token_expires"] else None
            if (
                not token or not order["upload_token_hash"]
                or not hmac.compare_digest(_token_hash(token), order["upload_token_hash"])
                or expiry is None or expiry <= _utcnow()
            ):
                db.rollback()
                raise UploadRejected("Upload token is invalid or expired.")
            try:
                frame, metadata = read_dataset_upload(filename, payload)
            except Exception as exc:
                db.rollback()
                raise UploadRejected(f"Dataset could not be validated: {exc}") from exc
            if len(frame) > self.limits.max_rows or len(frame.columns) > self.limits.max_columns:
                db.rollback()
                raise UploadRejected("Dataset exceeds the configured row or column limit.")
            extension = Path(filename).suffix.lower()
            object_key = f"{uuid.uuid4().hex}{extension}"
            self._write_private(object_key, payload)
            db.execute(
                """UPDATE orders SET upload_key=?, upload_token_hash=NULL,
                upload_token_expires=NULL, fulfillment_state='queued', updated_at=? WHERE id=?""",
                (object_key, _iso(_utcnow()), order_id),
            )
            db.commit()
        return {"rows": len(frame), "columns": len(frame.columns), "format": metadata["format"]}

    def process_order(
        self, order_id: str, report_builder: Callable[[pd.DataFrame, dict], bytes]
    ) -> str:
        """Process one queued order. The builder returns report bytes."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if order is None or order["payment_state"] != "paid" or order["fulfillment_state"] != "queued":
                db.rollback()
                raise InvalidTransition("Only a paid queued order can be processed.")
            db.execute(
                "UPDATE orders SET fulfillment_state='processing', updated_at=? WHERE id=?",
                (_iso(_utcnow()), order_id),
            )
            upload_key = order["upload_key"]
            db.commit()

        try:
            payload = self._read_private(upload_key)
            source_name = "customer-upload" + Path(upload_key).suffix
            frame, metadata = read_dataset_upload(source_name, payload)
            report = report_builder(frame, metadata)
            if not isinstance(report, bytes) or not report:
                raise ValueError("Report builder returned no report bytes.")
            report_key = f"{uuid.uuid4().hex}.report"
            self._write_private(report_key, report)
            download_token = secrets.token_urlsafe(32)
            expires = _iso(_utcnow() + self.download_token_ttl)
            with self._connect() as db:
                db.execute(
                    """UPDATE orders SET report_key=?, download_token_hash=?,
                    download_token_expires=?, fulfillment_state='delivered',
                    updated_at=?, safe_error_code=NULL WHERE id=? AND fulfillment_state='processing'""",
                    (report_key, _token_hash(download_token), expires, _iso(_utcnow()), order_id),
                )
                if db.total_changes != 1:
                    raise InvalidTransition("Order changed while the report was being generated.")
            return download_token
        except Exception as exc:
            with self._connect() as db:
                db.execute(
                    """UPDATE orders SET fulfillment_state='failed',
                    safe_error_code='REPORT_PROCESSING_FAILED', updated_at=?
                    WHERE id=? AND fulfillment_state='processing'""",
                    (_iso(_utcnow()), order_id),
                )
            raise FulfillmentError("Report processing failed; the order can be reviewed and retried.") from exc


    def retry_order(self, order_id: str) -> None:
        """Re-queue a failed paid order without creating another payment or upload."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if (
                order is None or order["payment_state"] != "paid"
                or order["fulfillment_state"] != "failed" or not order["upload_key"]
            ):
                db.rollback()
                raise InvalidTransition("Only a failed paid order with a retained upload can be retried.")
            db.execute(
                "UPDATE orders SET fulfillment_state='queued', safe_error_code=NULL, updated_at=? WHERE id=?",
                (_iso(_utcnow()), order_id),
            )
            db.commit()

    def download_report(self, order_id: str, token: str) -> bytes:
        with self._connect() as db:
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if order is None or order["fulfillment_state"] != "delivered" or not order["report_key"]:
            raise InvalidTransition("Report is not available.")
        expiry = datetime.fromisoformat(order["download_token_expires"]) if order["download_token_expires"] else None
        if (
            not token or not order["download_token_hash"]
            or not hmac.compare_digest(_token_hash(token), order["download_token_hash"])
            or expiry is None or expiry <= _utcnow()
        ):
            raise UploadRejected("Download token is invalid or expired.")
        return self._read_private(order["report_key"])

    def expire_order(self, order_id: str) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if order is None:
                db.rollback()
                return
            if order["fulfillment_state"] == "processing":
                db.rollback()
                raise InvalidTransition("A processing order cannot be expired.")
            db.execute(
                """UPDATE orders SET fulfillment_state='expired',
                upload_token_hash=NULL, download_token_hash=NULL,
                updated_at=? WHERE id=?""",
                (_iso(_utcnow()), order_id),
            )
            db.commit()
        self._delete_order_objects(order_id)

    def get_order(self, order_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            return None
        return {key: row[key] for key in (
            "id", "product_code", "amount_minor", "currency", "payment_state",
            "fulfillment_state", "created_at", "updated_at", "safe_error_code"
        )}

    def _write_private(self, key: str, payload: bytes) -> None:
        path = self.storage_dir / key
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)

    def _read_private(self, key: str | None) -> bytes:
        if not key or Path(key).name != key:
            raise FulfillmentError("Stored object reference is invalid.")
        return (self.storage_dir / key).read_bytes()

    def _delete_order_objects(self, order_id: str) -> None:
        with self._connect() as db:
            row = db.execute("SELECT upload_key, report_key FROM orders WHERE id=?", (order_id,)).fetchone()
        if row:
            for key in (row["upload_key"], row["report_key"]):
                if key and Path(key).name == key:
                    try:
                        (self.storage_dir / key).unlink(missing_ok=True)
                    except OSError:
                        pass
