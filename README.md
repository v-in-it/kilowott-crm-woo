# Kilowott WooCommerce AI CRM

A lightweight, production-structured Customer Relationship Management (CRM) system integrated with WooCommerce. Incoming WooCommerce order webhooks are verified via HMAC-SHA256, synced into SQLite with idempotent total recomputation, analyzed by a tool-using CRM agent, and queued behind a **human-in-the-loop approval gate**.

---

## Quick Start (2 Commands)

```bash
# 1. Create venv and install pinned dependencies
python -m venv .venv
# Windows PowerShell: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# 2. Run the app (API + Single-Page Dashboard)
uvicorn app.main:app --reload
```

- **Dashboard:** `[http://127.0.0.1:8000](http://127.0.0.1:8000)`
- **Swagger API Docs:** `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`
- **Run All 26 Tests (Unit + E2E):**
  ```bash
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
- **Strategy / Agent Pattern (`app/agents/`):** `CRMWorkflowAgent` implements `BaseCRMAgent`, executing tool calls (`get_customer_history`, `get_spend_stats`) and logging an explicit `tool_trace` for every draft.

---

## Connecting a Real WooCommerce Store

1. Copy `.env.example` to `.env` and set `WOOCOMMERCE_WEBHOOK_SECRET=<your-secret>` (defaults to `demo-secret` for local testing).
2. In WordPress Admin → **WooCommerce → Settings → Advanced → Webhooks → Add webhook**:
   - **Status:** Active
   - **Topic:** Create webhooks for `Order created` (`order.created`) and `Order updated` (`order.updated`)
   - **Delivery URL:** `https://<your-host>/webhooks/woocommerce/order`
   - **Secret:** Same value as `WOOCOMMERCE_WEBHOOK_SECRET`
   - **API Version:** WP REST API Integration v3
3. Non-order activation pings return `200 OK` safely; all real deliveries are verified via `X-WC-Webhook-Signature` (Base64 HMAC-SHA256 over raw body bytes).

---

## Explicit Assumptions & Known Limitations

### Assumptions
- **Currency:** INR (₹) only for segmentation thresholds (VIP: `≥ ₹10,000` or `≥ 5` valid orders; Repeat: `2–4` orders; Returning gap: `> 90 days`). Other currencies are stored as-is without FX conversion.
- **Guest Checkouts:** Orders with `customer_id: 0` or null are keyed and deduplicated by normalized `billing.email`.
- **Order Totals:** Recomputed from SQL (`COUNT`/`SUM`/`MAX`) after every upsert, excluding `cancelled`, `failed`, and `refunded` orders (`pending` orders count until cancelled/failed).
- **Monetary Precision:** Parsed via `Decimal` (`ROUND_HALF_UP`, rejecting `NaN`/`Infinity`/negatives) and stored as integer minor units (paise).

### Known Limitations & Extension Points
- **Mock Outbox Delivery:** Clicking **Approve (Mock Send)** marks a draft `SENT` in SQLite (`delivery_mode: "mock-outbox"`) without hitting a live SMTP server.
- **LiveWooAdapter:** Included as a documented extension stub; live WooCommerce REST polling is out of scope.
- **LLMAgent Extension:** `CRMWorkflowAgent` is a deterministic, rule-based tool-calling agent so tests and demos run offline reliably. An LLM-backed `LLMAgent(BaseCRMAgent)` can be swapped in behind the same interface.
- **No Auth on Demo Endpoints:** `/simulate/order` and `/communications/{id}/approve|reject` have no authentication for local demo ease.
- **Segment Staleness on Cancellation:** If a customer's order is cancelled, totals recompute immediately and pending drafts are auto-rejected, but the stored `customers.segment` label updates on the next agent run.
- **SQLite Import Side Effect:** Importing `app.main` initializes an empty `crm_data.db` file (ignored by `.gitignore`); E2E tests run against an isolated `:memory:` database via `create_app(db_path=":memory:")`.
- **Simulator cancel_latest Item Summary: Strips the trailing quantity suffix for single-item orders; multi-item summaries may keep earlier item quantities.
---

## Documentation
- **[IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md):** Full Phase 1 scope, schema, thresholds, API spec, and test plan.
- **[AI_USAGE.md](./AI_USAGE.md):** Honest log of multi-AI workflow (Gemini + Claude peer review) and concrete bugs caught and fixed during development.