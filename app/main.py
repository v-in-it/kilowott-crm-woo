from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import random
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.adapters.woocommerce_adapter import (
    MockWooAdapter,
    sign_woo_payload,
    verify_woo_signature,
)
from app.agents.crm_agent import CRMWorkflowAgent
from app.repositories.crm_repository import CRMRepository
from app.repositories.database import DEFAULT_DB_PATH, get_connection, init_db
from app.services.crm_service import CRMService

STATIC_DIR = Path(__file__).parent / "static"


class SimulateOrderRequest(BaseModel):
    scenario: Literal[
        "first_time", "vip", "on_hold", "returning", "cancel_latest"
    ] = "first_time"


def _seed_demo_data(service: CRMService) -> None:
    """Seed 2 realistic demo orders only when the database is empty."""
    if service.list_orders():
        return

    now = datetime.now(timezone.utc)
    seed_payloads = [
        {
            "id": 1001,
            "customer_id": 11,
            "status": "completed",
            "total": "12500.00",
            "currency": "INR",
            "date_created_gmt": (now - timedelta(days=5)).isoformat(),
            "billing": {
                "first_name": "Ananya",
                "last_name": "Desai",
                "email": "ananya.desai@example.com",
            },
            "line_items": [{"name": "Kilowott Smart Energy Hub", "quantity": 1}],
        },
        {
            "id": 1002,
            "customer_id": 12,
            "status": "completed",
            "total": "1800.00",
            "currency": "INR",
            "date_created_gmt": (now - timedelta(days=110)).isoformat(),
            "billing": {
                "first_name": "Rohan",
                "last_name": "Naik",
                "email": "rohan.naik@example.com",
            },
            "line_items": [{"name": "Smart Plug Mini", "quantity": 2}],
        },
    ]
    for payload in seed_payloads:
        service.process_order_event(payload, topic="order.created")


def create_app(
    db_path: str | Path = DEFAULT_DB_PATH,
    webhook_secret: Optional[str] = None,
    seed_demo: bool = True,
) -> FastAPI:
    env_secret = os.getenv("WOOCOMMERCE_WEBHOOK_SECRET")
    secret = (
        webhook_secret
        if webhook_secret is not None
        else (env_secret or "demo-secret")
    )

    conn = get_connection(db_path)
    init_db(conn)
    repo = CRMRepository(conn)
    service = CRMService(repo, MockWooAdapter(), CRMWorkflowAgent())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if seed_demo:
            _seed_demo_data(service)
        yield
        conn.close()

    app = FastAPI(
        title="Kilowott WooCommerce AI CRM",
        version="1.0.0",
        lifespan=lifespan,
    )

    def _handle_webhook_bytes(
        raw_body: bytes, topic: Optional[str], signature: Optional[str]
    ) -> dict[str, Any]:
        # 1. Activation ping guard: non-JSON or missing order 'id' returns 200 and skips
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
            is_order = isinstance(parsed, dict) and "id" in parsed
        except Exception:
            is_order = False
        if not is_order:
            return {"status": "ignored", "reason": "WooCommerce activation ping"}

        # 2. Verify Base64 HMAC-SHA256 signature on raw bytes before processing
        if secret and not verify_woo_signature(raw_body, signature, secret):
            raise HTTPException(
                status_code=401, detail="Invalid WooCommerce webhook signature"
            )

        # 3. Run CRM Service (Adapter -> Atomic Repository -> Tool-Using Agent)
        try:
            result = service.process_order_event(parsed, topic=topic)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        return {"status": "processed", **result}

    @app.get("/", include_in_schema=False)
    def serve_dashboard():
        return FileResponse(STATIC_DIR / "index.html")

    @app.post("/webhooks/woocommerce/order")
    async def woocommerce_order_webhook(request: Request):
        raw_body = await request.body()
        topic = request.headers.get("X-WC-Webhook-Topic")
        signature = request.headers.get("X-WC-Webhook-Signature")
        return _handle_webhook_bytes(raw_body, topic, signature)

    @app.post("/simulate/order")
    def simulate_order(req: SimulateOrderRequest = SimulateOrderRequest()):
        """Build a realistic WooCommerce payload, sign it with HMAC, and run the real webhook handler."""
        now_iso = datetime.now(timezone.utc).isoformat()
        order_num = random.randint(2000, 99999)
        topic = "order.created"

        if req.scenario == "vip":
            payload = {
                "id": order_num,
                "customer_id": 11,
                "status": "processing",
                "total": "14500.00",
                "currency": "INR",
                "date_created_gmt": now_iso,
                "billing": {
                    "first_name": "Ananya",
                    "last_name": "Desai",
                    "email": "ananya.desai@example.com",
                },
                "line_items": [{"name": "Enterprise AI Sensor Kit", "quantity": 1}],
            }
        elif req.scenario == "on_hold":
            payload = {
                "id": order_num,
                "customer_id": 0,
                "status": "on-hold",
                "total": "3200.00",
                "currency": "INR",
                "date_created_gmt": now_iso,
                "billing": {
                    "first_name": "Meera",
                    "last_name": "Kamat",
                    "email": "meera.kamat@example.com",
                },
                "line_items": [{"name": "Smart Thermostat", "quantity": 1}],
            }
        elif req.scenario == "returning":
            payload = {
                "id": order_num,
                "customer_id": 12,
                "status": "processing",
                "total": "2400.00",
                "currency": "INR",
                "date_created_gmt": now_iso,
                "billing": {
                    "first_name": "Rohan",
                    "last_name": "Naik",
                    "email": "rohan.naik@example.com",
                },
                "line_items": [{"name": "Smart LED Strip", "quantity": 2}],
            }
        elif req.scenario == "cancel_latest":
            orders = service.list_orders()
            if not orders:
                raise HTTPException(status_code=400, detail="No orders available to cancel")
            latest = orders[0]
            customers = {c["id"]: c for c in service.list_customers()}
            cust = customers[latest["customer_id"]]
            topic = "order.updated"
            clean_item = (latest["items_summary"] or "Order Item").rsplit(" x", 1)[0]
            payload = {
                "id": latest["woo_order_id"],
                "customer_id": cust["woo_customer_id"] or 0,
                "status": "cancelled",
                "total": f"{latest['total_amount_minor'] / 100:.2f}",
                "currency": latest["currency"],
                "date_created_gmt": latest["created_at"],
                "billing": {
                    "first_name": cust["name"],
                    "last_name": "",
                    "email": cust["email"],
                },
                "line_items": [{"name": clean_item, "quantity": 1}],
            }
        else:  # first_time guest
            payload = {
                "id": order_num,
                "customer_id": 0,
                "status": "processing",
                "total": "1999.00",
                "currency": "INR",
                "date_created_gmt": now_iso,
                "billing": {
                    "first_name": "Guest",
                    "last_name": f"Buyer{order_num % 100}",
                    "email": f"guest{order_num}@example.com",
                },
                "line_items": [{"name": "Starter Smart Plug", "quantity": 1}],
            }

        raw_body = json.dumps(payload).encode("utf-8")
        signature = sign_woo_payload(raw_body, secret) if secret else None
        return _handle_webhook_bytes(raw_body, topic=topic, signature=signature)

    @app.get("/customers")
    def get_customers():
        return service.list_customers()

    @app.get("/orders")
    def get_orders():
        return service.list_orders()

    @app.get("/communications")
    def get_communications(status: Optional[str] = Query(default=None)):
        return service.list_communications(status=status)

    @app.post("/communications/{comm_id}/approve")
    def approve_communication(comm_id: int):
        existing = service.get_communication_by_id(comm_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Communication draft not found")
        if existing["status"] != "PENDING_APPROVAL":
            raise HTTPException(
                status_code=409,
                detail=f"Draft already processed (current status: {existing['status']})",
            )
        updated = service.approve_communication(comm_id)
        if updated is None:
            raise HTTPException(status_code=409, detail="Draft already processed")
        return {
            "status": "approved",
            "delivery_mode": "mock-outbox",
            "communication": updated,
        }

    @app.post("/communications/{comm_id}/reject")
    def reject_communication(comm_id: int):
        existing = service.get_communication_by_id(comm_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Communication draft not found")
        if existing["status"] != "PENDING_APPROVAL":
            raise HTTPException(
                status_code=409,
                detail=f"Draft already processed (current status: {existing['status']})",
            )
        updated = service.reject_communication(comm_id)
        if updated is None:
            raise HTTPException(status_code=409, detail="Draft already processed")
        return {"status": "rejected", "communication": updated}

    return app


app = create_app()