from fulfillment_engine import LocalFulfillmentEngine
from fulfillment_api import create_app


def test_fulfillment_api_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DATAPILOT_FULFILLMENT_ENABLED", raising=False)
    app = create_app()
    paths = {route.path for route in app.routes}
    assert "/health" in paths
    assert "/v1/webhooks/normalized" in paths
    assert app.docs_url is None
    assert app.openapi_url is None


def test_fulfillment_api_exposes_only_scoped_prototype_routes(tmp_path):
    engine = LocalFulfillmentEngine(
        tmp_path / "orders.sqlite3",
        tmp_path / "private",
        webhook_secret="test-only-secret",
    )
    app = create_app(engine=engine)
    paths = {route.path for route in app.routes}
    assert "/v1/internal/orders" in paths
    assert "/v1/internal/orders/{order_id}" in paths
    assert "/v1/orders/{order_id}/upload" in paths
    assert not any("checkout" in path for path in paths)
