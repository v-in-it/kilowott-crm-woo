# AI Tool Usage Log

## Tools Used
- **Gemini:** Initial scoping, stack selection, implementation plan drafting, and setup commands.
- **Claude:** Adversarial peer review of the architecture, edge cases, and implementation plan.
- **Verification Approach:** Used a multi-AI peer-review workflow rather than blind copy-paste; every architectural decision and code module is manually verified and backed by automated tests.

## Prompt & Review Log
1. **Scope Reduction:** Trimmed the initial multi-process stack (FastAPI + Streamlit + SQLAlchemy) down to a single-process FastAPI + SQLite + plain HTML dashboard to fit the 3-hour execution window reliably.
2. **Plan Peer Review (Bugs Caught Before Coding):**
   - Fixed a broken Mermaid node label (`UI[Single-Page Dashboard /]`) that would fail to render.
   - Replaced non-standard WooCommerce `"delayed"` status with core WooCommerce `on-hold`.
   - Renamed returning-customer action from `WINBACK_OFFER` to `WELCOME_BACK` (since an incoming order means they already returned).
   - Switched customer spend/count tracking from incremental counters to SQL recomputation (`COUNT`/`SUM`/`MAX` excluding `cancelled`, `failed`, `refunded`) for guaranteed idempotency.
   - Routed `/simulate/order` through the same HMAC-SHA256 signed webhook path so security verification is tested live.
3. **Phase 2A (Models & Repositories):** Generated Pydantic schemas, SQLite schema, and `CRMRepository` with Gemini; peer-reviewed with Claude (identifying UTC timestamp normalization, thread-locking, and current-order exclusion for `WELCOME_BACK` to address in Phase 2B) and verified with 4 `pytest` unit tests.