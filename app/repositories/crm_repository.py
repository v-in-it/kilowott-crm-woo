from datetime import datetime, timezone
import json
import sqlite3
from typing import Optional

from app.models.schemas import AgentDecision, NormalizedWooOrder

EXCLUDED_STATUSES = ("cancelled", "failed", "refunded")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CRMRepository:
    """Repository Pattern: isolates all SQLite operations from services and agents."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # ---------- Customers ----------

    def upsert_customer(
        self,
        email: str,
        name: str,
        woo_customer_id: Optional[str] = None,
        commit: bool = True,
    ) -> dict:
        normalized_email = email.strip().lower()
        clean_name = name.strip()
        now = utc_now_iso()

        existing = self.conn.execute(
            "SELECT * FROM customers WHERE email = ?", (normalized_email,)
        ).fetchone()

        if existing:
            effective_name = (
                existing["name"]
                if (not clean_name or clean_name == "Guest Customer")
                else clean_name
            )
            self.conn.execute(
                """
                UPDATE customers
                SET name = ?,
                    woo_customer_id = COALESCE(?, woo_customer_id)
                WHERE id = ?
                """,
                (effective_name, woo_customer_id, existing["id"]),
            )
            if commit:
                self.conn.commit()
            return self.get_customer_by_id(existing["id"])  # type: ignore[return-value]

        cursor = self.conn.execute(
            """
            INSERT INTO customers (woo_customer_id, email, name, segment, created_at)
            VALUES (?, ?, ?, 'NEW', ?)
            """,
            (woo_customer_id, normalized_email, clean_name or "Guest Customer", now),
        )
        if commit:
            self.conn.commit()
        return self.get_customer_by_id(cursor.lastrowid)  # type: ignore[arg-type, return-value]

    def get_customer_by_id(self, customer_id: int) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT * FROM customers WHERE id = ?", (customer_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_customers(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM customers ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def update_customer_segment(
        self, customer_id: int, segment: str, commit: bool = True
    ) -> None:
        self.conn.execute(
            "UPDATE customers SET segment = ? WHERE id = ?",
            (segment, customer_id),
        )
        if commit:
            self.conn.commit()

    def recompute_customer_stats(
        self, customer_id: int, commit: bool = True
    ) -> dict:
        """Recompute order count, spend, and last_order_at excluding invalid statuses."""
        row = self.conn.execute(
            """
            SELECT
                COUNT(*) AS total_orders,
                COALESCE(SUM(total_amount_minor), 0) AS total_spent_minor,
                MAX(created_at) AS last_order_at
            FROM orders
            WHERE customer_id = ?
              AND status NOT IN (?, ?, ?)
            """,
            (customer_id, *EXCLUDED_STATUSES),
        ).fetchone()

        self.conn.execute(
            """
            UPDATE customers
            SET total_orders = ?, total_spent_minor = ?, last_order_at = ?
            WHERE id = ?
            """,
            (
                row["total_orders"],
                row["total_spent_minor"],
                row["last_order_at"],
                customer_id,
            ),
        )
        if commit:
            self.conn.commit()
        return self.get_customer_by_id(customer_id)  # type: ignore[return-value]

    # ---------- Orders ----------

    def upsert_order(
        self, customer_id: int, order: NormalizedWooOrder, commit: bool = True
    ) -> tuple[dict, bool, Optional[str]]:
        """
        Upsert an order by woo_order_id.
        Returns: (order_dict, is_new, previous_status)
        """
        now = utc_now_iso()
        created_at = order.order_created_at or now

        existing = self.conn.execute(
            "SELECT * FROM orders WHERE woo_order_id = ?", (order.woo_order_id,)
        ).fetchone()

        if existing:
            prev_status = existing["status"]
            self.conn.execute(
                """
                UPDATE orders
                SET status = ?,
                    total_amount_minor = ?,
                    currency = ?,
                    items_summary = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    order.status,
                    order.total_amount_minor,
                    order.currency,
                    order.items_summary,
                    now,
                    existing["id"],
                ),
            )
            if commit:
                self.conn.commit()
            updated = self.get_order_by_id(existing["id"])
            return updated, False, prev_status  # type: ignore[return-value]

        cursor = self.conn.execute(
            """
            INSERT INTO orders (
                woo_order_id, customer_id, status,
                total_amount_minor, currency, items_summary,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order.woo_order_id,
                customer_id,
                order.status,
                order.total_amount_minor,
                order.currency,
                order.items_summary,
                created_at,
                now,
            ),
        )
        if commit:
            self.conn.commit()
        created = self.get_order_by_id(cursor.lastrowid)  # type: ignore[arg-type]
        return created, True, None  # type: ignore[return-value]

    def get_order_by_id(self, order_id: int) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT * FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_orders(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM orders ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # ---------- Agent Tool Queries ----------

    def get_customer_history(self, customer_id: int) -> list[dict]:
        """Tool method for CRMWorkflowAgent: returns valid orders newest-first."""
        rows = self.conn.execute(
            """
            SELECT * FROM orders
            WHERE customer_id = ?
              AND status NOT IN (?, ?, ?)
            ORDER BY created_at DESC
            """,
            (customer_id, *EXCLUDED_STATUSES),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_spend_stats(self, customer_id: int) -> dict:
        """Tool method for CRMWorkflowAgent: returns aggregated spend stats."""
        customer = self.get_customer_by_id(customer_id)
        if not customer:
            return {"total_orders": 0, "total_spent_minor": 0, "last_order_at": None}
        return {
            "total_orders": customer["total_orders"],
            "total_spent_minor": customer["total_spent_minor"],
            "last_order_at": customer["last_order_at"],
        }

    # ---------- Communication Logs ----------

    def create_communication_if_not_exists(
        self,
        customer_id: int,
        order_id: int,
        decision: AgentDecision,
        commit: bool = True,
    ) -> Optional[dict]:
        """Inserts a PENDING_APPROVAL draft; returns None if (order_id, action_type) exists."""
        now = utc_now_iso()
        tool_trace_json = json.dumps(decision.tool_calls)
        try:
            cursor = self.conn.execute(
                """
                INSERT INTO communication_logs (
                    customer_id, order_id, segment, action_type,
                    subject, body, reasoning, tool_trace, status, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?)
                """,
                (
                    customer_id,
                    order_id,
                    decision.segment,
                    decision.action_type,
                    decision.subject,
                    decision.body,
                    decision.reasoning,
                    tool_trace_json,
                    now,
                    now,
                ),
            )
            if commit:
                self.conn.commit()
            return self.get_communication_by_id(cursor.lastrowid)  # type: ignore[arg-type]
        except sqlite3.IntegrityError:
            return None

    def get_communication_by_id(self, comm_id: int) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT * FROM communication_logs WHERE id = ?", (comm_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_communications(self, status: Optional[str] = None) -> list[dict]:
        if status:
            rows = self.conn.execute(
                "SELECT * FROM communication_logs WHERE status = ? ORDER BY id DESC",
                (status,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM communication_logs ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def update_communication_status(
        self, comm_id: int, new_status: str, commit: bool = True
    ) -> Optional[dict]:
        """Only transitions drafts currently in PENDING_APPROVAL."""
        now = utc_now_iso()
        cursor = self.conn.execute(
            """
            UPDATE communication_logs
            SET status = ?, updated_at = ?
            WHERE id = ? AND status = 'PENDING_APPROVAL'
            """,
            (new_status, now, comm_id),
        )
        if commit:
            self.conn.commit()
        if cursor.rowcount == 0:
            return None
        return self.get_communication_by_id(comm_id)

    def reject_pending_for_order(
        self, order_id: int, reason_note: str, commit: bool = True
    ) -> int:
        """Auto-reject stale PENDING_APPROVAL drafts when an order is cancelled/failed/refunded."""
        now = utc_now_iso()
        cursor = self.conn.execute(
            """
            UPDATE communication_logs
            SET status = 'REJECTED',
                reasoning = reasoning || ' [' || ? || ']',
                updated_at = ?
            WHERE order_id = ? AND status = 'PENDING_APPROVAL'
            """,
            (reason_note, now, order_id),
        )
        if commit:
            self.conn.commit()
        return cursor.rowcount