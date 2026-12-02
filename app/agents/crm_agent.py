from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone

from app.models.schemas import AgentDecision
from app.repositories.crm_repository import CRMRepository

VIP_SPEND_THRESHOLD_MINOR = 1_000_000  # ₹10,000.00 in paise
VIP_ORDER_THRESHOLD = 5
WELCOME_BACK_GAP_DAYS = 90


def _parse_utc(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class BaseCRMAgent(ABC):
    """Strategy/Agent interface allowing deterministic or LLM-backed agents."""

    @abstractmethod
    def decide(self, customer: dict, order: dict, repo: CRMRepository) -> AgentDecision:
        raise NotImplementedError


class CRMWorkflowAgent(BaseCRMAgent):
    """
    Tool-using deterministic CRM Agent:
    1. Observe incoming order & customer.
    2. Call tools: repo.get_customer_history() & repo.get_spend_stats(), recording a tool_calls trace.
    3. Decide action using explicit INR & recency thresholds (preserving customer tier).
    4. Return structured AgentDecision JSON for human-in-the-loop approval.
    """

    def decide(self, customer: dict, order: dict, repo: CRMRepository) -> AgentDecision:
        # Step 2: Tool calls + explicit execution trace
        history = repo.get_customer_history(customer["id"])
        stats = repo.get_spend_stats(customer["id"])

        total_orders: int = stats["total_orders"]
        total_spent_minor: int = stats["total_spent_minor"]
        total_spent_inr = total_spent_minor / 100

        tool_calls = [
            {
                "tool": "get_customer_history",
                "args": {"customer_id": customer["id"]},
                "result": f"{len(history)} valid order(s) found",
            },
            {
                "tool": "get_spend_stats",
                "args": {"customer_id": customer["id"]},
                "result": f"total_orders={total_orders}, total_spent=₹{total_spent_inr:,.2f}",
            },
        ]

        name = customer["name"]
        woo_order_id = order["woo_order_id"]

        # Derive customer tier (never overwritten by event triggers like WELCOME_BACK)
        if total_spent_minor >= VIP_SPEND_THRESHOLD_MINOR or total_orders >= VIP_ORDER_THRESHOLD:
            segment = "VIP"
        elif total_orders >= 2:
            segment = "REPEAT"
        else:
            segment = "FIRST_TIME"

        # Priority 1: On-Hold Order
        if order["status"] == "on-hold":
            return AgentDecision(
                segment=segment,
                action_type="ON_HOLD_APOLOGY",
                subject=f"Update on your order #{woo_order_id} — we're on it!",
                body=(
                    f"Hi {name}, we noticed your order #{woo_order_id} is currently on hold. "
                    "Our team is reviewing it on priority and will update you shortly."
                ),
                reasoning=(
                    f"Order #{woo_order_id} has status 'on-hold'. "
                    "Triggered proactive apology and status reassurance."
                ),
                tool_calls=tool_calls,
            )

        # Priority 2: Returning customer after >90-day gap (exclude current order!)
        previous_orders = [o for o in history if o["id"] != order["id"]]
        if previous_orders:
            current_dt = _parse_utc(order["created_at"])
            prev_dt = _parse_utc(previous_orders[0]["created_at"])
            gap = current_dt - prev_dt
            if gap > timedelta(days=WELCOME_BACK_GAP_DAYS):
                return AgentDecision(
                    segment=segment,
                    action_type="WELCOME_BACK",
                    subject=f"Great to see you again, {name}!",
                    body=(
                        f"Hi {name}, thank you for placing order #{woo_order_id}! "
                        "It's great to have you back—enjoy priority handling on this order."
                    ),
                    reasoning=(
                        f"Previous valid order was {gap.days} days ago (> {WELCOME_BACK_GAP_DAYS} days). "
                        f"Preserved tier '{segment}' and drafted welcome-back message."
                    ),
                    tool_calls=tool_calls,
                )

        # Priority 3: VIP Customer
        if segment == "VIP":
            return AgentDecision(
                segment="VIP",
                action_type="VIP_THANK_YOU",
                subject=f"Thank you for being a VIP member, {name}!",
                body=(
                    f"Hi {name}, thank you for order #{woo_order_id}! "
                    "As one of our valued VIP customers, you have complimentary express support."
                ),
                reasoning=(
                    f"Customer has {total_orders} valid order(s) and ₹{total_spent_inr:,.2f} lifetime spend "
                    "(meets VIP threshold: >= ₹10,000 or >= 5 orders)."
                ),
                tool_calls=tool_calls,
            )

        # Priority 4: Repeat Buyer (2–4 orders)
        if 2 <= total_orders <= 4:
            return AgentDecision(
                segment="REPEAT",
                action_type="REPEAT_DISCOUNT",
                subject=f"Thanks for coming back, {name} — here's 10% off next time!",
                body=(
                    f"Hi {name}, thanks for your repeat order #{woo_order_id}! "
                    "Use code REPEAT10 on your next checkout for 10% off."
                ),
                reasoning=(
                    f"Customer has {total_orders} valid orders (2–4 range) and ₹{total_spent_inr:,.2f} spend. "
                    "Drafted repeat-buyer loyalty incentive."
                ),
                tool_calls=tool_calls,
            )

        # Priority 5: First-Time Buyer
        return AgentDecision(
            segment="FIRST_TIME",
            action_type="FIRST_ORDER_WELCOME",
            subject=f"Welcome to our store, {name}! (Order #{woo_order_id})",
            body=(
                f"Hi {name}, welcome aboard! We've received your first order #{woo_order_id} "
                "and will notify you as soon as it ships."
            ),
            reasoning=(
                f"First valid order for customer (total_orders={total_orders}, "
                f"spend=₹{total_spent_inr:,.2f}). Drafted onboarding welcome message."
            ),
            tool_calls=tool_calls,
        )