from __future__ import annotations

"""Disabled-by-default HTTP boundary for the local fulfillment prototype."""

import hmac
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from fulfillment_engine import (
    FulfillmentError,
    InvalidSignature,
    InvalidTransition,
    LocalFulfillmentEngine,
    UploadRejected,
)


def _engine_from_environment() -> LocalFulfillmentEngine | None:
    if os.getenv("DATAPILOT_FULFILLMENT_ENABLED", "").strip().lower() != "true":
        return None
    secret = os.getenv("DATAPILOT_FULFILLMENT_WEBHOOK_SECRET", "")
    database = os.getenv("DATAPILOT_FULFILLMENT_DATABASE", "")
    storage = os.getenv("DATAPILOT_FULFILLMENT_STORAGE", "")
    if not secret or not database or not storage:
        raise RuntimeError("Fulfillment settings are incomplete.")
    return LocalFulfillmentEngine(database, storage, webhook_secret=secret)


def create_app(engine: LocalFulfillmentEngine | None = None) -> FastAPI:
    """Create the API; inject an engine explicitly in tests and local development."""
    app = FastAPI(title="DataPilot Fulfillment API", version="0.1.0",
                  docs_url=None, redoc_url=None, openapi_url=None)
    configured_engine = engine if engine is not None else _engine_from_environment()
    admin_token = os.getenv("DATAPILOT_FULFILLMENT_ADMIN_TOKEN", "")
    max_request_bytes = 10 * 1024 * 1024

    def require_engine() -> LocalFulfillmentEngine:
        if configured_engine is None:
            raise HTTPException(status_code=503, detail="Fulfillment API is disabled.")
        return configured_engine

    def require_admin(authorization: str | None) -> None:
        if not admin_token or not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Unauthorized.")
        if not hmac.compare_digest(authorization[7:], admin_token):
            raise HTTPException(status_code=401, detail="Unauthorized.")

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "fulfillment": "disabled" if configured_engine is None else "local-prototype"})

    @app.post("/v1/internal/orders")
    async def create_order(request: Request, authorization: str | None = Header(default=None)) -> dict:
        require_admin(authorization)
        service = require_engine()
        try:
            data = await request.json()
            order_id = service.create_pending_order(
                str(data["product_code"]), int(data["amount_minor"]), str(data["currency"])
            )
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid order request.")
        return {"order_id": order_id, "payment_state": "pending"}

    @app.post("/v1/webhooks/normalized")
    async def normalized_webhook(
        request: Request, x_datapilot_signature: str | None = Header(default=None)
    ) -> dict:
        service = require_engine()
        raw_body = await request.body()
        if len(raw_body) > 64 * 1024:
            raise HTTPException(status_code=413, detail="Webhook body is too large.")
        try:
            applied = service.apply_webhook(raw_body, x_datapilot_signature or "")
        except InvalidSignature:
            raise HTTPException(status_code=401, detail="Invalid webhook signature.")
        except FulfillmentError:
            raise HTTPException(status_code=400, detail="Webhook event rejected.")
        return {"accepted": True, "duplicate": not applied}

    @app.post("/v1/orders/{order_id}/upload")
    async def upload(
        order_id: str, request: Request,
        x_upload_token: str | None = Header(default=None),
        x_filename: str | None = Header(default=None),
    ) -> dict:
        service = require_engine()
        payload = await request.body()
        if not payload or len(payload) > max_request_bytes:
            raise HTTPException(status_code=413, detail="Upload is empty or exceeds the byte limit.")
        try:
            result = service.upload_file(
                order_id, x_upload_token or "", Path(x_filename or "upload.csv").name, payload
            )
        except InvalidTransition:
            raise HTTPException(status_code=409, detail="Order is not accepting an upload.")
        except UploadRejected:
            raise HTTPException(status_code=400, detail="Upload rejected by validation.")
        except FulfillmentError:
            raise HTTPException(status_code=400, detail="Upload could not be accepted.")
        return {"accepted": True, **result}

    @app.get("/v1/internal/orders/{order_id}")
    async def inspect_order(
        order_id: str, authorization: str | None = Header(default=None)
    ) -> dict:
        require_admin(authorization)
        order = require_engine().get_order(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        return order

    return app


app = create_app()
