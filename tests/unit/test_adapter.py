import pytest

from app.adapters.woocommerce_adapter import (
    MockWooAdapter,
    normalize_timestamp_utc,
    parse_amount_minor,
    sign_woo_payload,
    verify_woo_signature,
)


def test_hmac_signature_valid_invalid_and_missing():
    body = b'{"id": 101, "total": "1999.50"}'
    secret = "demo-secret"
    sig = sign_woo_payload(body, secret)

    assert verify_woo_signature(body, sig, secret) is True
    assert verify_woo_signature(body, "wrong-sig", secret) is False
    assert verify_woo_signature(body, None, secret) is False


def test_parse_amount_minor_valid_and_invalid_edge_cases():
    assert parse_amount_minor("2499.50") == 249950
    assert parse_amount_minor("19.99") == 1999
    assert parse_amount_minor(0) == 0

    for bad in ("-10.00", "NaN", "Infinity", "abc"):
        with pytest.raises(ValueError):
            parse_amount_minor(bad)


def test_normalize_timestamp_utc_handles_naive_and_z_formats():
    assert normalize_timestamp_utc("2026-12-02T10:00:00") == "2026-12-02T10:00:00+00:00"
    assert normalize_timestamp_utc("2026-12-02T10:00:00Z") == "2026-12-02T10:00:00+00:00"


def test_guest_checkout_keyed_by_billing_email_and_none_item_name():
    adapter = MockWooAdapter()
    payload = {
        "id": 5001,
        "customer_id": 0,
        "status": "processing",
        "total": "1499.95",
        "currency": "INR",
        "date_created": "2026-12-02T10:00:00",
        "billing": {
            "first_name": "Asha",
            "last_name": "Naik",
            "email": "Asha.Naik@Example.com",
        },
        "line_items": [{"name": None, "quantity": 2}],
    }
    order = adapter.parse_order_payload(payload)
    assert order.woo_order_id == "5001"
    assert order.woo_customer_id is None
    assert order.customer_email == "asha.naik@example.com"
    assert order.customer_name == "Asha Naik"
    assert order.total_amount_minor == 149995
    assert order.items_summary == "Item x2"
    assert order.order_created_at == "2026-12-02T10:00:00+00:00"