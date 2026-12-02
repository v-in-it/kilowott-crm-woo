from abc import ABC, abstractmethod
import base64
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import hmac
from typing import Any, Optional

from app.models.schemas import NormalizedWooOrder


def sign_woo_payload(raw_body: bytes, secret: str) -> str:
    """Generate WooCommerce-compatible Base64 HMAC-SHA256 signature."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def verify_woo_signature(
    raw_body: bytes, signature_header: Optional[str], secret: str
) -> bool:
    """Constant-time verification of X-WC-Webhook-Signature."""
    if not signature_header:
        return False
    expected = sign_woo_payload(raw_body, secret)
    return hmac.compare_digest(expected, signature_header.strip())


def parse_amount_minor(raw_amount: Any) -> int:
    """Parse string/numeric currency amount into integer minor units (paise)."""
    try:
        dec = Decimal(str(raw_amount).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"Invalid order total: {raw_amount!r}") from exc
    if not dec.is_finite() or dec < 0:
        raise ValueError("Order total must be a finite non-negative number")
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def normalize_timestamp_utc(raw_ts: Optional[str]) -> str:
    """Normalize WooCommerce naive/offset timestamps into UTC ISO-8601 (+00:00)."""
    if not raw_ts or not str(raw_ts).strip():
        return datetime.now(timezone.utc).isoformat()
    cleaned = str(raw_ts).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


class WooCommerceAdapter(ABC):
    """Adapter Pattern: decouples WooCommerce payloads from core CRM domain models."""

    @abstractmethod
    def parse_order_payload(self, payload: dict[str, Any]) -> NormalizedWooOrder:
        raise NotImplementedError


class MockWooAdapter(WooCommerceAdapter):
    """Default offline-safe adapter for WooCommerce webhooks and simulated events."""

    def parse_order_payload(self, payload: dict[str, Any]) -> NormalizedWooOrder:
        if "id" not in payload or payload["id"] is None:
            raise ValueError("Webhook payload missing order 'id'")

        billing = payload.get("billing") or {}
        email = (billing.get("email") or payload.get("customer_email") or "").strip().lower()
        if not email:
            raise ValueError("Order payload missing billing email")

        first = (billing.get("first_name") or "").strip()
        last = (billing.get("last_name") or "").strip()
        full_name = f"{first} {last}".strip() or payload.get("customer_name") or "Guest Customer"

        raw_cid = payload.get("customer_id")
        woo_customer_id = str(raw_cid) if raw_cid not in (None, 0, "0", "") else None

        line_items = payload.get("line_items") or []
        items_summary = ", ".join(
            f"{item.get('name') or 'Item'} x{item.get('quantity') or 1}"
            for item in line_items
            if isinstance(item, dict)
        )

        raw_date = payload.get("date_created_gmt") or payload.get("date_created")

        return NormalizedWooOrder(
            woo_order_id=str(payload["id"]),
            woo_customer_id=woo_customer_id,
            customer_email=email,
            customer_name=full_name,
            status=str(payload.get("status") or "processing").strip().lower(),
            total_amount_minor=parse_amount_minor(payload.get("total", "0")),
            currency=str(payload.get("currency") or "INR").strip().upper(),
            items_summary=items_summary,
            order_created_at=normalize_timestamp_utc(raw_date),
        )


class LiveWooAdapter(MockWooAdapter):
    """
    Extension stub for live WooCommerce REST API v3 sync.
    Currently inherits webhook payload normalization; REST polling is out of scope.
    """
    pass