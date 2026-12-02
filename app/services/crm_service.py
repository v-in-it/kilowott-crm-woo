import threading
from typing import Any, Optional

from app.adapters.woocommerce_adapter import WooCommerceAdapter
from app.agents.crm_agent import BaseCRMAgent
from app.repositories.crm_repository import CRMRepository, EXCLUDED_STATUSES


class CRMService:
    """Coordinates Adapter -> Repository -> Agent with thread-safe, atomic SQLite access."""

    def __init__(
        self,
        repo: CRMRepository,
        adapter: WooCommerceAdapter,
        agent: BaseCRMAgent,
    ) -> None:
        self.repo = repo
        self.adapter = adapter
        self.agent = agent
        self._lock = threading.Lock()

    def process_order_event(
        self, payload: dict[str, Any], topic: Optional[str] = None
    ) -> dict[str, Any]:
        normalized = self.adapter.parse_order_payload(payload)

        with self._lock:
            with self.repo.conn:
                customer = self.repo.upsert_customer(
                    email=normalized.customer_email,
                    name=normalized.customer_name,
                    woo_customer_id=normalized.woo_customer_id,
                    commit=False,
                )
                order, is_new, prev_status = self.repo.upsert_order(
                    customer["id"], normalized, commit=False
                )
                customer = self.repo.recompute_customer_stats(
                    customer["id"], commit=False
                )

                draft = None
                auto_rejected = 0

                if order["status"] in EXCLUDED_STATUSES:
                    auto_rejected = self.repo.reject_pending_for_order(
                        order["id"],
                        f"Auto-rejected: order status changed to {order['status']}",
                        commit=False,
                    )
                else:
                    is_actionable_transition = (
                        order["status"] == "on-hold" and prev_status != "on-hold"
                    )
                    if is_new or is_actionable_transition:
                        decision = self.agent.decide(customer, order, self.repo)
                        self.repo.update_customer_segment(
                            customer["id"], decision.segment, commit=False
                        )
                        customer = (
                            self.repo.get_customer_by_id(customer["id"]) or customer
                        )
                        draft = self.repo.create_communication_if_not_exists(
                            customer["id"], order["id"], decision, commit=False
                        )

            return {
                "customer": customer,
                "order": order,
                "is_new_order": is_new,
                "draft_created": draft is not None,
                "auto_rejected_drafts": auto_rejected,
                "communication": draft,
                "topic": topic,
            }

    def list_customers(self) -> list[dict]:
        with self._lock:
            return self.repo.list_customers()

    def list_orders(self) -> list[dict]:
        with self._lock:
            return self.repo.list_orders()

    def list_communications(self, status: Optional[str] = None) -> list[dict]:
        with self._lock:
            return self.repo.list_communications(status=status)

    def approve_communication(self, comm_id: int) -> Optional[dict]:
        with self._lock:
            return self.repo.update_communication_status(comm_id, "SENT")

    def reject_communication(self, comm_id: int) -> Optional[dict]:
        with self._lock:
            return self.repo.update_communication_status(comm_id, "REJECTED")

    def get_communication_by_id(self, comm_id: int) -> Optional[dict]:
        with self._lock:
            return self.repo.get_communication_by_id(comm_id)