# Implementation Plan: WooCommerce-Integrated AI CRM

## 1. Problem & Scope
Build a lightweight, production-structured Customer Relationship Management (CRM) system integrated with WooCommerce. When WooCommerce order events arrive, the CRM syncs customer and order records, tracks order status updates, runs a tool-using AI workflow agent to segment customers, and queues personalized follow-up communications behind a **human-in-the-loop approval gate**.

### In Scope
- **Customer Data Management:** Upsert customer profiles and recompute lifetime spend, order counts, and last-order timestamps from order records.
- **Order Tracking:** Persist WooCommerce orders and update statuses (`pending`, `processing`, `on-hold`, `completed`, `cancelled`, `refunded`, `failed`) on `order.updated` events, visible live on the dashboard.
- **WooCommerce Integration:** Adapter pattern supporting webhook ingestion (`POST /webhooks/woocommerce/order`) with HMAC-SHA256 Base64 signature verification, plus a built-in `POST /simulate/order` demo simulator that signs and sends payloads through the exact same webhook path.
- **Agentic AI Workflow:** Tool-using `CRMWorkflowAgent` that inspects customer history and spend stats, classifies customers across 5 actionable scenarios, and outputs structured JSON drafts (`PENDING_APPROVAL`).
- **Human-in-the-Loop Dashboard:** Single-page UI served by FastAPI (`/`) to view customers, track orders, trigger simulated WooCommerce events, and approve/reject AI-drafted communications.
- **Automated Testing:** Unit tests (HMAC, segmentation rules, repositories, adapter) and an end-to-end test covering the full signed webhook-to-approval pipeline.

### Out of Scope
- Multi-tenant authentication / RBAC.
- Proactive batch scanning for silent churned customers (event-driven on incoming orders; a scheduled `POST /agent/scan-at-risk` endpoint is noted as a future extension).
- Live SMTP email delivery (mocked and logged in SQLite).
- Cloud deployment (runs locally via a single `uvicorn` command).

---

## 2. Explicit Assumptions
1. **Offline-First Reliability:** `MockWooAdapter` and a deterministic `RuleBasedCRMAgent` are the default execution paths so the app and tests run with zero external keys or internet dependency. An optional `LLMAgent` sits behind the same interface (off by default, enabled via env var).
2. **Database:** Python's built-in `sqlite3` is used behind a Repository pattern so storage can be swapped to PostgreSQL without modifying service or agent logic.
3. **Guest Checkouts:** Guest WooCommerce orders (`customer_id: 0` or null) are keyed and deduplicated by normalized billing email (`billing.email`).
4. **Currency & Monetary Precision:** Store currency is assumed to be **INR (₹)** for all segmentation thresholds (e.g., ₹10,000 VIP threshold). Because WooCommerce sends totals as strings (e.g., `"2499.50"`), all amounts are parsed via Python's `Decimal` and stored as integer minor units (paise) to avoid floating-point errors.
5. **Idempotent Totals Recomputation:** Customer `total_orders`, `total_spent_minor`, and `last_order_at` are recomputed from the `orders` table (`COUNT`/`SUM`/`MAX`) after every upsert, excluding `cancelled`, `failed`, and `refunded` orders—preventing double-counting on repeated webhooks and automatically handling cancellations.
6. **Webhook Security & Activation Pings:** If a request lacks `X-WC-Webhook-Topic` and its body is not valid JSON with an order `id` (e.g., WooCommerce's activation ping), return `200 OK` without processing. For all real order events, when `WOOCOMMERCE_WEBHOOK_SECRET` is configured (defaulting to `demo-secret` per `.env.example`), `X-WC-Webhook-Signature` (Base64 HMAC-SHA256 over raw bytes) is verified before processing.
7. **Duplicate Draft Prevention:** Orders are upserted on every event (`order.created` or `order.updated`). AI drafts are generated **only** on `order.created` or when status transitions to an actionable state (`on-hold`), and a `UNIQUE(order_id, action_type)` constraint prevents duplicate drafts.
8. **Communication Delivery:** Approving a draft marks it `SENT` and logs the payload in `communication_logs` instead of hitting a live SMTP server.

---

## 3. System Architecture

```mermaid
flowchart LR
    WC["WooCommerce Store / Signed Simulator"] -->|POST Webhook + HMAC| API["FastAPI App"]
    API --> ADP["WooCommerce Adapter"]
    ADP --> SVC["CRM Service"]
    SVC --> REPO[("SQLite Repositories")]
    SVC --> AGENT["CRMWorkflowAgent"]
    AGENT -->|Tools: history & spend| REPO
    AGENT -->|Structured JSON Draft| REPO
    UI["Single-Page Dashboard (/)"] <-->|REST API| API
    UI -->|Human Approve / Reject| SVC
```

---

## 4. Database Schema (SQLite — 3 Tables)
1. **`customers`**: `id`, `woo_customer_id`, `email` (unique), `name`, `segment`, `total_orders`, `total_spent_minor`, `last_order_at`, `created_at`
2. **`orders`**: `id`, `woo_order_id` (unique), `customer_id` (FK), `status`, `total_amount_minor`, `currency`, `items_summary`, `created_at`, `updated_at`
3. **`communication_logs`**: `id`, `customer_id` (FK), `order_id` (FK), `segment`, `action_type`, `subject`, `body`, `reasoning`, `status` (`PENDING_APPROVAL` | `SENT` | `REJECTED`), `created_at`, `updated_at` — with `UNIQUE(order_id, action_type)` to block duplicate drafts.

---

## 5. Agentic AI Loop & Segmentation Thresholds (`CRMWorkflowAgent`)
1. **Observe:** Receives the newly synced or status-changed order and customer ID.
2. **Call Tools:** Invokes `get_customer_history(customer_id)` and `get_spend_stats(customer_id)` via the repository layer.
3. **Decide (Priority Order & Explicit INR Thresholds):**
   - **On-Hold Order** (`status == "on-hold"`) → `ON_HOLD_APOLOGY`
   - **Returning After Gap** (previous non-cancelled order was `> 90 days` ago) → `WELCOME_BACK`
   - **VIP Customer** (lifetime spend `≥ ₹10,000` or `≥ 5` valid orders) → `VIP_THANK_YOU`
   - **Repeat Buyer** (`2–4` valid orders) → `REPEAT_DISCOUNT`
   - **First-Time Buyer** (`1` valid order) → `FIRST_ORDER_WELCOME`
4. **Act (Structured Output):** Produces `{segment, action_type, subject, body, reasoning}` and saves it with status `PENDING_APPROVAL`.
5. **Human Gate:** Staff reviews the reasoning and message on the dashboard and clicks **Approve** or **Reject**.

---

## 6. API Endpoints

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/` | Serves the single-page CRM dashboard (`index.html`) |
| `POST` | `/webhooks/woocommerce/order` | Receives WooCommerce webhooks (ping-safe, HMAC-verified) |
| `POST` | `/simulate/order` | Signs and dispatches realistic WooCommerce order events |
| `GET` | `/customers` | Lists all customers with segment, order count, and spend |
| `GET` | `/orders` | Lists all tracked orders with live status |
| `GET` | `/communications` | Lists AI drafts & sent logs (optional `?status=` filter) |
| `POST` | `/communications/{id}/approve` | Human approval gate — marks draft `SENT` |
| `POST` | `/communications/{id}/reject` | Human rejection gate — marks draft `REJECTED` |

---

## 7. Design Patterns & Engineering Quality
- **Repository Pattern (`app/repositories/`):** Isolates all SQLite queries from business logic.
- **Adapter Pattern (`app/adapters/`):** Decouples WooCommerce payload normalization and HMAC verification from internal CRM models (`MockWooAdapter` default, `LiveWooAdapter` interface ready).
- **Agent / Strategy Pattern (`app/agents/`):** Separates decision-making from routes, supporting deterministic `RuleBasedCRMAgent` by default and an optional `LLMAgent` behind the same interface.

---

## 8. Test Plan (`python -m pytest`)
- **Unit Tests (`tests/unit/`):**
  - HMAC-SHA256 Base64 signature validation (valid, invalid, missing, activation ping).
  - WooCommerce adapter payload parsing (guest checkout email fallback, string-to-minor-units `Decimal` parsing).
  - Repository CRUD, order status upserts, recomputed totals excluding cancelled/refunded orders, and duplicate draft prevention.
  - Agent segmentation rules covering all 5 thresholds (`ON_HOLD_APOLOGY`, `WELCOME_BACK`, `VIP_THANK_YOU`, `REPEAT_DISCOUNT`, `FIRST_ORDER_WELCOME`).
- **End-to-End Test (`tests/e2e/`):**
  - Full pipeline via FastAPI `TestClient`: signed `POST /webhooks/woocommerce/order` → customer & order persisted → AI draft created (`PENDING_APPROVAL`) → duplicate webhook does not duplicate draft → `POST /communications/{id}/approve` → status becomes `SENT`.

---

## 9. AI Tool Usage Strategy
AI tools (Gemini for initial design/scaffolding and Claude for adversarial plan review) are used as engineering accelerators, with all decisions and code manually reviewed and verified via automated tests. Detailed prompts, iterations, and caught edge cases are logged live in `AI_USAGE.md`.