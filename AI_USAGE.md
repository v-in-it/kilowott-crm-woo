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
4. **Phase 2B (Adapter, Agent, Service & Peer-Reviewed Bug Fixes):** Built WooCommerce adapter, `CRMWorkflowAgent`, and `CRMService` with Gemini; peer-reviewed with Claude and caught & fixed 5 concrete flaws before wiring the API:
   - `Decimal("NaN")`/`"Infinity"` bypassing `ValueError` in `parse_amount_minor` (added `dec.is_finite()` guard + unit tests).
   - Potential lost drafts on webhook retries (wrapped `process_order_event` in an atomic SQLite transaction with `commit=False` on intermediate writes).
   - Stale `PENDING_APPROVAL` drafts lingering after an order is cancelled/failed/refunded (added `reject_pending_for_order`).
   - Guarded `update_communication_status` to only transition from `PENDING_APPROVAL` and preserved VIP customer tier during `WELCOME_BACK` actions.
   - Added explicit `tool_calls` trace to `AgentDecision` + `communication_logs` and added 5 dedicated `CRMService` unit tests.
   5. **Phase 2C (FastAPI, Dashboard & E2E Tests):** Built the 8 API endpoints, offline dashboard, and E2E tests with Gemini; peer-reviewed with Claude and fixed 4 issues before committing:
   - Added `get_communication_by_id` to `CRMService` for accurate `404` vs `409` responses.
   - Added post-update `if updated is None: raise HTTPException(409)` race guards on approve/reject.
   - Simplified WooCommerce activation ping handling to ignore any non-JSON / missing-`id` payload regardless of headers.
   - Fixed `cancel_latest` single-item duplication (`x1 x1`), confirmed via `git status` that `crm_data.db` is ignored, manually verified approve/reject/cancel flows in the browser, and added 2 E2E tests (`NaN` → `400`, reject-then-approve → `409`) for 26 passing tests.
   6. **Final Audit Fixes (Gemini + Claude):** Fixed sparse `"Guest Customer"` payloads overwriting real customer names in `upsert_customer`, prevented empty `WOOCOMMERCE_WEBHOOK_SECRET=""` from failing open, added a 20-request `ThreadPoolExecutor` concurrency test + name-overwrite test (bringing the suite to 28 passing tests: 21 unit + 7 E2E), and aligned `README.md` with honest limitations and PowerShell env-var setup.