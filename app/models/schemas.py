from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

OrderStatus = Literal[
    "pending",
    "processing",
    "on-hold",
    "completed",
    "cancelled",
    "refunded",
    "failed",
]

CommStatus = Literal["PENDING_APPROVAL", "SENT", "REJECTED"]

ActionType = Literal[
    "ON_HOLD_APOLOGY",
    "WELCOME_BACK",
    "VIP_THANK_YOU",
    "REPEAT_DISCOUNT",
    "FIRST_ORDER_WELCOME",
]


class NormalizedWooOrder(BaseModel):
    """Internal representation produced by WooCommerce adapters."""
    woo_order_id: str
    woo_customer_id: Optional[str] = None
    customer_email: str
    customer_name: str
    status: str = "processing"
    total_amount_minor: int = Field(ge=0)
    currency: str = "INR"
    items_summary: str = ""
    order_created_at: Optional[str] = None


class CustomerOut(BaseModel):
    id: int
    woo_customer_id: Optional[str]
    email: str
    name: str
    segment: str
    total_orders: int
    total_spent_minor: int
    last_order_at: Optional[str]
    created_at: str


class OrderOut(BaseModel):
    id: int
    woo_order_id: str
    customer_id: int
    status: str
    total_amount_minor: int
    currency: str
    items_summary: str
    created_at: str
    updated_at: str


class AgentDecision(BaseModel):
    segment: str
    action_type: ActionType
    subject: str
    body: str
    reasoning: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)


class CommunicationLogOut(BaseModel):
    id: int
    customer_id: int
    order_id: int
    segment: str
    action_type: str
    subject: str
    body: str
    reasoning: str
    tool_trace: str = "[]"
    status: CommStatus
    created_at: str
    updated_at: str