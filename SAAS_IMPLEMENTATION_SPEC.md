# DataPilot AI — SaaS implementation specification

This document turns the rollout plan into an implementation contract. It deliberately keeps live checkout disabled until the merchant owner completes Paddle verification and confirms an approved payout route.

## 1. Launch boundary

### Available today
- Streamlit analysis workspace with CSV, TSV, XLSX, XLS and JSON intake.
- Deterministic profiling and exploratory analysis.
- Optional Groq explanations with explicit user consent.
- HTML and XLSX report exports.
- Synthetic sample workspace.

### Not available yet
- Customer authentication or persistent accounts.
- Paid checkout, order records or subscription entitlements.
- Private cloud upload storage or background processing.
- Automatic email delivery, retention jobs or customer support queue.
- Production privacy/terms/refund pages with verified legal identity and support contacts.

The landing page and free demo must continue to describe these boundaries accurately.

## 2. Target architecture (one-time report purchase first)

Keep the current Streamlit app as the interactive free demo. Build the paid workflow as a separate server-side service so payment credentials and customer files never enter browser code or public Streamlit session state.

1. **Public landing page** — product scope, sample demo, clear price/scope once approved, privacy/terms/refunds/support.
2. **Checkout API** — creates a Paddle transaction server-side only after merchant approval. Returns only the provider's hosted checkout URL.
3. **Webhook endpoint** — verifies the provider signature against the raw request body before parsing; stores provider event ID under a unique constraint; acknowledges duplicate events without repeating work.
4. **Order service** — creates an order only from a verified paid event; generates a random, single-order upload token with expiry and limited attempts.
5. **Private object storage** — private bucket only; short-lived signed upload/download URLs; object keys are random and contain no customer names or original filenames.
6. **Job worker** — claims queued work atomically, validates and parses the upload, runs the existing deterministic analysis/report functions, validates outputs, and records completion or a recoverable failure.
7. **Delivery service** — sends a short-lived report link only after output validation; never attaches source data or reports to public URLs.
8. **Retention worker** — expires source uploads and report objects, then deletes object data and associated temporary credentials; keeps only the minimum order/accounting record required by the applicable retention rules.

Do not build subscriptions, saved workspaces or team collaboration before the one-time report workflow is reliable.

## 3. Minimal data model

Use a relational database with migrations and unique constraints. Never store source file contents in database rows.

### orders
- id: random UUID primary key
- provider: paddle
- provider_transaction_id: unique, nullable until verified
- product_code, amount_minor, currency
- payment_state: pending | paid | refunded | disputed
- fulfillment_state: awaiting_upload | queued | processing | delivered | failed | expired
- customer_email: only if needed for delivery
- created_at, paid_at, delivered_at, expires_at

### provider_events
- provider_event_id: unique
- event_type
- received_at
- signature_verified
- processing_state
- minimal error code (no raw payload or personal data)

### uploads
- id, order_id, opaque_object_key
- detected_format, byte_size, sha256
- validation_state
- uploaded_at, delete_after, deleted_at

### jobs
- id, order_id, attempt_count, state
- started_at, finished_at
- safe_error_code, next_retry_at

### deliveries
- id, order_id, report_object_key
- token_hash (never store raw download token)
- sent_at, expires_at, revoked_at

Do not create a user account just to deliver a one-time report. Add accounts only when a validated product need requires persistent customer access.

## 4. State transitions and invariants

- An order can enter `awaiting_upload` only after a verified paid event.
- An upload token is scoped to exactly one order, expires, has bounded attempts and cannot change the order's payment state.
- A job can be queued only when the order is paid and its upload passed validation.
- A worker claims a job atomically; retries reuse the same job/order and never create a second charge.
- A delivered state requires the report object to exist and pass output validation.
- Refund/dispute events revoke outstanding upload and download tokens and stop unstarted work. Already-running work must reach a safe cancellation boundary.
- Duplicate webhooks are idempotent. Out-of-order events cannot downgrade a terminal state without an explicit reconciliation rule.
- Expiry deletes source and generated objects; deletion failures are retried and surfaced to operations.
- Logs contain correlation IDs and safe error codes, never source rows, uploaded content, API secrets, signed URLs or raw webhook payloads.

## 5. Upload and report security

- Accept only the documented formats. Enforce a conservative byte limit, row/column limits, parser timeouts and decompression limits.
- Check extension, detected content type and parser behavior; do not trust the browser MIME type.
- Reject encrypted/unsupported workbooks, malformed archives and files that exceed configured limits.
- Treat every cell as untrusted data. Never execute formulas, macros, scripts, embedded links or uploaded code.
- Store objects in a private bucket with encryption at rest and transport encryption.
- Use random object keys, short-lived signed URLs and least-privilege service credentials.
- Never expose the storage bucket, database or worker to the public internet.
- Keep AI disabled by default for paid customer files. If later enabled, require a separate explicit consent step and send only minimized, de-identified aggregate context. Never send raw rows by default.
- HTML reports must escape user-controlled labels and values; downloadable workbooks must neutralize formula-leading strings in text cells.
- Add malware scanning if the chosen hosting platform supports it; scanning does not replace parsing limits or isolation.

## 6. Failure handling and operations

- Retry transient provider/storage/worker failures with bounded exponential backoff and jitter.
- Do not retry permanent validation failures automatically.
- Provide an operator-visible queue for failed jobs, refunds, disputes and deletion failures.
- Never tell a customer a report is ready until the delivery link is verified.
- Use a manual refund/review path until automated refund policy and provider permissions are proven.
- Add health checks and alerts for webhook failures, stuck jobs, delivery failures and overdue deletion.
- Test restore/recovery for the database and document the recovery point/object retention policy before launch.

## 7. Paddle activation gate

Live payment code and public checkout must remain disabled until all of the following are true:

- The adult account owner has personally completed Paddle's required identity/business checks using their own accurate details.
- Paddle has approved the business/product and the payout method is configured and confirmed.
- The owner has reviewed and accepted the provider's terms directly.
- Product price, currency, deliverable, turnaround, refund terms and support contact are finalized.
- Published Terms, Privacy and Refund pages contain accurate operator identity and contact details.
- Sandbox tests pass for paid, duplicate webhook, invalid signature, refund, dispute, delayed upload and failed fulfillment.
- A live low-value end-to-end test succeeds, including payout eligibility confirmation.

Do not bypass an identity/liveness step, substitute another person's face, falsify age/details, or ask a minor to operate an adult-owned merchant account. If the provider requires the owner to be physically present for a check, wait until they have a reliable connection and can complete it themselves.

## 8. Zero-budget implementation order

1. Keep the free demo and landing page operational; finish product copy and non-payment QA.
2. Confirm which hosting, database and private object-storage services are already available and their free-tier limits. Do not provision paid resources or add a card requirement.
3. Implement the order state machine and tests locally with a fake payment-provider adapter.
4. Implement upload validation, worker processing, output validation and deletion tests using local temporary storage.
5. Add provider sandbox integration behind a disabled feature flag only after the owner can access the provider account.
6. Deploy private infrastructure only after verifying free-tier limits, secrets handling, backups and deletion behavior.
7. Enable live checkout only after every Paddle activation gate above is satisfied.

## 9. Definition of done

A release is not SaaS-ready until automated tests prove:
- invalid and duplicate webhook events cannot create paid orders or duplicate work;
- an unpaid order cannot upload or process a customer file;
- cross-order upload/download access is impossible;
- malicious, malformed and oversized files are rejected safely;
- retries do not duplicate delivery or charges;
- report output is valid and does not execute uploaded content;
- expired links stop working;
- source and report objects are actually deleted after expiry;
- refund/dispute transitions revoke access;
- logs and AI context do not contain raw customer data;
- a full sandbox purchase-to-delivery-to-deletion journey succeeds.

Until these tests and the provider approval gate are complete, describe DataPilot AI as a free analysis demo and a product in preparation—not a live paid SaaS.
