# Fulfillment API foundation

This adds a small FastAPI boundary around the existing local order engine.

## Safety defaults

- The API is disabled unless DATAPILOT_FULFILLMENT_ENABLED=true.
- When enabled, it still uses local SQLite and a private local directory; this is not cloud hosting.
- Internal order creation and inspection require a bearer token in DATAPILOT_FULFILLMENT_ADMIN_TOKEN.
- The normalized webhook route accepts only the prototype HMAC contract. It is not Paddle's webhook signature format.
- Uploads use raw request bodies with X-Upload-Token and X-Filename headers. The engine remains responsible for token and dataset validation.
- No checkout, real payment-provider adapter, public order lookup, report worker, report delivery, email, or cloud object storage is exposed.

## Local development only

Install the FastAPI and Uvicorn dependencies, set the local prototype settings and an admin token, then run:

    uvicorn fulfillment_api:app --host 127.0.0.1 --port 8001

Required settings when explicitly enabled:
- DATAPILOT_FULFILLMENT_ENABLED=true
- DATAPILOT_FULFILLMENT_WEBHOOK_SECRET
- DATAPILOT_FULFILLMENT_DATABASE
- DATAPILOT_FULFILLMENT_STORAGE
- DATAPILOT_FULFILLMENT_ADMIN_TOKEN

Do not expose this prototype publicly or upload real customer files. Production still needs managed private storage, durable database/worker infrastructure, provider-specific webhook verification, rate limits, monitoring, deletion retries, malware/archive safeguards, and an end-to-end sandbox review.
