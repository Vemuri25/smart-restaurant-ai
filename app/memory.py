"""Cross-thread customer memory, stored in a LangGraph BaseStore (InMemoryStore).

Long-term memory is organised in namespaces, one set per customer:

    ("customers", <customer_id>, "profile")      -> "consent"
    ("customers", <customer_id>, "preferences")  -> "cuisine", "spice_level", "dietary"
    ("customers", <customer_id>, "orders")       -> one record per order (dish names only)

Memory policy:
  * Nothing is stored unless the customer has opted in (consent).
  * Only allow-listed preference fields with validated values are stored.
  * Payment, contact, health and credential details are never stored.
  * A correction replaces the value but keeps a short history of old values.
  * The customer can ask for everything to be forgotten.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

from langgraph.store.base import BaseStore

from app.tools.menu_tool import SPICE_ORDER

PREFERENCE_FIELDS = ("cuisine", "spice_level", "dietary")
DIETARY_VALUES = ("vegetarian", "vegan", "none")
MAX_HISTORY = 5

WHY_KEPT = {
    "cuisine": "Used to filter and rank recommendations on future visits.",
    "spice_level": "Used to avoid dishes that are too spicy or too mild.",
    "dietary": "Used to only recommend dishes that fit the customer's diet.",
}

# Common ways people say things, mapped to the values we store.
SYNONYMS = {
    "spice_level": {"spicy": "hot", "very spicy": "hot", "not spicy": "mild", "less spicy": "mild"},
    "dietary": {"veg": "vegetarian", "non-veg": "none", "non-vegetarian": "none", "no restrictions": "none"},
}

# Information that must never reach long-term memory.
SENSITIVE_PATTERNS = {
    "payment card": re.compile(r"\b(?:\d[ -]?){13,19}\b"),
    "card security code": re.compile(r"\b(cvv|cvc|security code)\b", re.I),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "phone": re.compile(r"(?:\+?\d[\s-]?)?\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{4}\b"),
    "health": re.compile(r"\b(allerg\w*|diabet\w*|pregnan\w*|medication|celiac)\b", re.I),
    "credentials": re.compile(r"\b(password|pin)\b", re.I),
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def detect_sensitive(text: str) -> list[str]:
    """Names of the sensitive categories found in a message."""
    return [name for name, pattern in SENSITIVE_PATTERNS.items() if pattern.search(text or "")]


class MemoryManager:
    def __init__(self, store: BaseStore, customer_id: str, valid_cuisines: list[str]):
        self.store = store
        self.customer_id = customer_id
        self._cuisines = {c.lower(): c for c in valid_cuisines}

    # --------------------------------------------------------------- namespaces
    def _ns(self, kind: str) -> tuple[str, str, str]:
        return ("customers", self.customer_id, kind)

    # ------------------------------------------------------------------ consent
    def has_consent(self) -> bool:
        item = self.store.get(self._ns("profile"), "consent")
        return bool(item and item.value.get("memory_consent"))

    def set_consent(self, consent: bool) -> None:
        self.store.put(self._ns("profile"), "consent",
                       {"memory_consent": consent, "updated_at": now()})

    # ------------------------------------------------------------------ reading
    def get_preferences(self) -> dict[str, dict]:
        """Full records, e.g. {"cuisine": {"value": "Indian", "history": [...], ...}}."""
        return {item.key: item.value for item in self.store.search(self._ns("preferences"))}

    def get_preference_values(self) -> dict[str, str]:
        """Just the values, e.g. {"cuisine": "Indian", "spice_level": "medium"}."""
        return {key: record["value"] for key, record in self.get_preferences().items()}

    def get_recent_orders(self, limit: int = 3) -> list[dict]:
        orders = [item.value for item in self.store.search(self._ns("orders"), limit=100)]
        return sorted(orders, key=lambda o: o["created_at"], reverse=True)[:limit]

    # --------------------------------------------------------------- validation
    def normalise(self, field: str, value: Any) -> str | None:
        """Return the value to store, or None if it is not acceptable."""
        if field not in PREFERENCE_FIELDS or value is None:
            return None
        text = str(value).strip().lower()
        text = SYNONYMS.get(field, {}).get(text, text)
        if field == "cuisine":
            return self._cuisines.get(text)
        if field == "spice_level":
            return text if text in SPICE_ORDER else None
        if field == "dietary":
            return text if text in DIETARY_VALUES else None
        return None

    # ------------------------------------------------------------------ writing
    def apply_updates(self, updates: dict[str, Any], message: str, thread_id: str) -> dict:
        """Validate and save preference updates. Returns a report of what happened."""
        report: dict[str, Any] = {
            "saved": [], "corrected": [], "unchanged": [], "rejected": [],
            "sensitive_discarded": detect_sensitive(message),
            "skipped_no_consent": False,
        }
        updates = {k: v for k, v in (updates or {}).items() if v not in (None, "")}
        if not updates:
            return report
        if not self.has_consent():
            report["skipped_no_consent"] = True
            return report

        current = self.get_preferences()
        for field, raw_value in updates.items():
            value = self.normalise(field, raw_value)
            if value is None:
                reason = "not an allowed memory field" if field not in PREFERENCE_FIELDS else "invalid value"
                report["rejected"].append({"field": field, "value": raw_value, "reason": reason})
                continue

            old = current.get(field)
            if old and old["value"] == value:
                report["unchanged"].append({"field": field, "value": value})
                continue

            history = list(old["history"]) if old else []
            if old:
                history.append({"value": old["value"], "replaced_at": now(),
                                "set_in_thread": old["source_thread"]})

            self.store.put(self._ns("preferences"), field, {
                "value": value,
                "why_kept": WHY_KEPT[field],
                "source_thread": thread_id,
                "updated_at": now(),
                "history": history[-MAX_HISTORY:],
            })
            if old:
                report["corrected"].append({"field": field, "old": old["value"], "new": value})
            else:
                report["saved"].append({"field": field, "value": value})
        return report

    def record_order(self, order_id: str, dish_names: list[str], thread_id: str,
                     lines: list[dict] | None = None, total: float | None = None) -> bool:
        """Save an order to this guest's private history (with consent).
        Keeps dishes, quantities and the total; never card or payment details."""
        if not self.has_consent():
            return False
        self.store.put(self._ns("orders"), order_id, {
            "order_id": order_id, "dishes": dish_names,
            "lines": lines or [{"name": n, "quantity": 1} for n in dish_names],
            "total": total, "created_at": now(), "created_ns": time.time_ns(),
            "source_thread": thread_id,
        })
        return True

    def last_spice(self, item_id: str) -> str | None:
        """The spice this guest chose for this dish last time (from their own saved orders)."""
        if not self.has_consent():
            return None
        orders, _ = self.get_order_history(limit=100_000)
        for order in orders:
            for line in order.get("lines", []):
                if line.get("item_id") == item_id and line.get("spice"):
                    return line["spice"]
        return None

    def get_order_history(self, offset: int = 0, limit: int = 5) -> tuple[list[dict], int]:
        """This guest's orders, newest first, one page at a time. Returns (page, total count)."""
        orders = [item.value for item in self.store.search(self._ns("orders"), limit=100_000)]
        orders.sort(key=lambda o: o.get("created_ns", 0), reverse=True)
        return orders[offset:offset + limit], len(orders)

    def forget_all(self) -> int:
        """Delete every preference and order record, and turn memory off."""
        removed = 0
        for kind in ("preferences", "orders"):
            for item in self.store.search(self._ns(kind), limit=1000):
                self.store.delete(self._ns(kind), item.key)
                removed += 1
        self.set_consent(False)
        return removed