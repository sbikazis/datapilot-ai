# DataPilot AI — Self-serve SaaS launch plan

## Current verified product state

The Streamlit app already supports CSV/TSV/XLSX/XLS/JSON uploads, deterministic profiling and exploratory analysis, optional Groq explanations, HTML and XLSX exports, and a synthetic first-run demo.

It is **not yet a paid self-serve SaaS**. There are no customer accounts, persistent workspaces, checkout, subscription entitlements, background jobs, recurring reports, or automated billing-to-delivery workflow. Do not market those as available.

## Phase 1 — Public discovery and product-led demo

- Publish a fast, mobile-friendly landing page at the project website.
- Keep the Streamlit sample dataset as the no-login product demo.
- Make supported formats, exports, privacy boundaries and limitations explicit.
- Track only aggregate, privacy-respecting traffic and conversion events after a consent-aware analytics decision.
- Add a real contact / feedback route only when a monitored destination and spam controls are configured.

Acceptance: landing page loads on mobile and desktop; demo link works; no false claims about checkout, accounts or persistent storage.

## Phase 2 — Paid report checkout (one-time purchase)

Preferred candidate: Paddle, subject to successful merchant application, identity/business verification, payout setup and product approval. Morocco is not on Paddle's published unsupported-supplier list, but this is not a guarantee of approval. Never deploy a checkout until the merchant account and payout route are approved.

Implementation requirements:
- Server-side checkout creation; never expose API secrets in Streamlit/browser code.
- Verify webhook signatures and idempotency.
- Store only order ID, product, payment state, delivery state and minimum customer contact data.
- Never accept an uploaded file as proof of payment.
- Keep upload and paid-order association server-side; do not rely on query parameters alone.
- Clearly disclose price, currency, scope, refunds, delivery window and support.
- Do not accept customer files until payment is confirmed and upload is bound to the paid order.

## Phase 3 — Automated report pipeline

- Move long-running analysis out of the interactive Streamlit request path into a job worker/queue.
- Use private object storage with short-lived signed upload/download URLs and automatic expiry.
- Validate file extension, MIME type, size, archive expansion, row/column limits and parser errors.
- Scan uploads where infrastructure supports it; never execute uploaded content.
- Isolate each order/job; enforce retention and deletion at the storage layer.
- Generate HTML/XLSX, run output validation, then notify the customer with a short-lived download link.
- Add retries, failure states, refund/manual-review handling, logs without source data, and operational alerts.
- Keep AI opt-in and send only minimized aggregate context; no raw customer rows to an AI provider by default.

Acceptance: paid test order can be uploaded, processed, delivered, expired and deleted end-to-end; duplicate webhooks do not duplicate work or charges; failed jobs are recoverable.

## Phase 4 — Accounts and recurring SaaS

Only after one-time purchases are reliable:
- Add authentication and verified email.
- Add plans, quotas and subscription entitlements.
- Add scheduled reports only with explicit customer configuration.
- Add saved report history only with retention controls, export and deletion.
- Add workspace roles only when collaboration is needed.

## Zero-budget sequence

1. Publish landing page and improve the free sample funnel.
2. Validate demand with the existing demo and direct customer feedback.
3. Apply to Paddle and confirm payout eligibility before coding checkout.
4. Build payment integration only after approval.
5. Add storage/worker infrastructure only when a real paid workflow justifies its cost.

## Non-negotiable product integrity

- Never imply the synthetic sample is a customer result.
- Never claim profit, ROI, causality, forecasts or business outcomes unless the uploaded data and agreed definitions support them.
- Do not upload personal or confidential customer data without a lawful basis and informed permission.
- Do not call the product fully automated until payment, processing, delivery, deletion and failure handling are all tested in production.
