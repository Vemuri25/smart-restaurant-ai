"""Order board: where approved orders go (stands in for kitchen, bar and dessert screens).

Each order is split into station tickets, and every line gets a serving course
following the restaurant's serving sequence: starters and drinks first, then
mains, then desserts.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

COURSE = {"appetizers": 1, "beverages": 1, "main_course": 2, "desserts": 3}


class OrderBoard:
    def __init__(self) -> None:
        self.orders: list[dict] = []

    def submit(self, customer_id: str, thread_id: str, bill: dict) -> dict:
        tickets: dict[str, list[dict]] = {}
        for line in bill["lines"]:
            tickets.setdefault(line["station"], []).append({
                "item_id": line["item_id"], "name": line["name"], "quantity": line["quantity"],
                "course": COURSE.get(line["category"], 2), "status": "queued",
            })
        for lines in tickets.values():
            lines.sort(key=lambda l: l["course"])
        order = {
            "order_id": "ORD-" + uuid.uuid4().hex[:8].upper(),
            "customer_id": customer_id, "thread_id": thread_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "bill": bill, "station_tickets": tickets, "status": "submitted",
            "payment": None,                # None until paid: "cash_requested" | "online"
        }
        self.orders.append(order)
        return order

    def unpaid(self, order_ids: list[str]) -> list[dict]:
        return [o for o in self.orders if o["order_id"] in order_ids and o["payment"] is None]

    def mark_paid(self, order_ids: list[str], method: str) -> str:
        """Record the payment method for these orders and return a receipt number."""
        receipt = "PAY-" + uuid.uuid4().hex[:8].upper()
        for order in self.orders:
            if order["order_id"] in order_ids:
                order["payment"] = method
                order["receipt"] = receipt
        return receipt

    def for_customer(self, customer_id: str) -> list[dict]:
        return [o for o in self.orders if o["customer_id"] == customer_id]
