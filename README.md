# Kilowott WooCommerce AI CRM

A lightweight, structured Customer Relationship Management (CRM) system integrated with WooCommerce. Incoming WooCommerce order webhooks are verified via HMAC-SHA256, synced into SQLite with idempotent total recomputation, analyzed by a deterministic tool-using CRM agent, and queued behind a **human-in-the-loop approval gate**.

---

## Quick Start (Single Process)

```powershell
# 1. Create virtual environment and install pinned dependencies
python -m venv .venv
.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 2. (Optional) Set webhook secret in your shell — defaults to "demo-secret"
$env:WOOCOMMERCE_WEBHOOK_SECRET="demo-secret"

# 3. Run the app (single worker only — API + Single-Page Dashboard)
uvicorn app.main:app --reload
```

- **Dashboard:** `[http://127.0.0.1:8000](http://127.0.0.1:8000)`
- **Swagger API Docs:** `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`
- **Run All 28 Tests (21 Unit + 7 E2E):**
  ```powershell
  python -m pytest -q
  ```

---

## System Architecture

```mermaid
flowchart LR
    WC["WooCommerce Store / Signed Simulator"] -->|POST Webhook + HMAC| API["FastAPI App"]
    API --> ADP["WooCommerce Adapter"]
    ADP --> SVC["CRM Service (Thread-Safe + Atomic)"]
    SVC --> REPO[("SQLite Repositories")]
    SVC --> AGENT["CRMWorkflowAgent"]
    AGENT -->|Tools: history & spend| REPO
    AGENT -->|Structured JSON + Tool Trace| REPO
    UI["Single-Page Dashboard (/)"] <-->|REST API| API
    UI -->|Human Approve / Reject| SVC
```

### Design Patterns Used
- **Repository Pattern (`app/repositories/`):** Isolates SQLite schema and queries from business logic.
- **Adapter Pattern (`app/adapters/`):** Decouples WooCommerce payload normalization, `Decimal` money parsing, UTC timestamp normalization, and HMAC-SHA256 verification from core domain models.
- **Strategy / Agent Pattern (`app/agents/`):** `CRMWorkflowAgent` implements `BaseCRMAgent`, executing tool calls (`get_customer_history`, `get_spend_stats`) and recording an explicit `tool_trace` for every draft.

---

## Connecting a Real WooCommerce Store

1. Set `WOOCOMMERCE_WEBHOOK_SECRET` in your environment before starting `uvicorn` (`.env.example` is provided as a reference template; `python-dotenv` is not used).
2. Expose your local server via a public HTTPS tunnel (e.g., `ngrok http 8000`) — **note:** do not expose this demo publicly without adding authentication in front of `/customers`, `/orders`, `/communications`, and `/simulate/order`.
3. In WordPress Admin → **WooCommerce → Settings → Advanced → Webhooks → Add webhook**:
   - **Status:** Active
   - **Topic:** Create webhooks for `Order created` (`order.created`) and `Order updated` (`order.updated`)
   - **Delivery URL:** `https://<your-tunnel-host>/webhooks/woocommerce/order`
   - **Secret:** Same value as `WOOCOMMERCE_WEBHOOK_SECRET`
   - **API Version:** WP REST API Integration v3
4. Non-order activation pings return `200 OK` safely; all real deliveries are verified via `X-WC-Webhook-Signature` (Base64 HMAC-SHA256 over raw body bytes).

---

## Explicit Assumptions & Known Limitations

### Assumptions
- **Currency (INR Only):** Segmentation thresholds (VIP: `≥ ₹10,000` or `≥ 5` valid orders; Repeat: `2–4` orders; Returning gap: `> 90 days`) assume INR. Non-INR currencies are stored as-is without FX conversion.
- **Guest Checkouts:** Orders with `customer_id: 0` or null are keyed and deduplicated by normalized `billing.email`. Sparse updates do not overwrite an existing customer name with `"Guest Customer"`.
- **Order Totals:** Recomputed via SQL (`COUNT`/`SUM`/`MAX`) after every upsert, excluding `cancelled`, `failed`, and `refunded` orders. `pending` and `on-hold` orders currently count toward spend until cancelled/failed; partial refunds are not deducted.
- **Monetary Precision:** Parsed via `Decimal` (`ROUND_HALF_UP`, rejecting `NaN`/`Infinity`/negatives) and stored as integer minor units (paise).

### Known Limitations & Extension Points
- **Deterministic Agent (No LLM Calls):** `CRMWorkflowAgent` is a deterministic, rule-based tool-calling agent with an explicit tool-call trace so tests and demos run reliably offline. An LLM-backed `LLMAgent(BaseCRMAgent)` is documented as an unbuilt extension point.
- **Mock Approval (No Email Sent):** Clicking **Approve (Mock Send)** only updates the record status to `SENT` in SQLite (`delivery_mode: "mock-outbox"` in the API response). No external email or separate outbox table exists.
- **LiveWooAdapter Stub:** Included as a documented extension stub; no live WooCommerce REST polling exists.
- **Single-Worker Only:** Uses an in-process `threading.Lock` over SQLite; run with a single worker (`--workers 1`).
- **No Auth on Demo Endpoints:** All dashboard, simulator, and approval endpoints are unauthenticated for local demo use.
- **Out-of-Order Webhooks & Stale Segments:** Late replayed webhooks (e.g., an old `processing` event arriving after `cancelled`) are not currently rejected by `date_modified` comparison, and `customers.segment` refreshes on the next agent run after a cancellation.
- **Minor Demo Notes:** Importing `app.main` creates an empty `crm_data.db` file (ignored by `.gitignore`); E2E tests run against an isolated `:memory:` DB via `create_app(db_path=":memory:")`. Simulator `cancel_latest` strips the trailing `xN` suffix for single-item orders.

---

## Documentation
- **[IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md):** Phase 1 scope, schema, thresholds, API spec, and test plan.
- **[AI_USAGE.md](./AI_USAGE.md):** Honest log of multi-AI workflow (Gemini for drafting/scaffolding, Claude for adversarial peer review) and concrete bugs caught and fixed.