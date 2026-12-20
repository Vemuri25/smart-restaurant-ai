"""The specials board: shared memory written by the Menu agent, read by the Waiter agent.

Each special is one record in ("restaurant", "specials"). Only the manager may write
there (enforced by ScopedStore), and only after the manager approved the draft.
Portions sold are counted by the waiter system in ("restaurant", "special_sales"),
so the waiter never needs write access to the specials themselves.

Policy for stale, conflicting and corrected records:
  * stale      every special has a time window; outside it the special is not shown
               (status "upcoming" or "expired"). "until_withdrawn" has no end.
  * conflict   a new approved special with the same name as an active one is a
               correction: it becomes the next version, the newer version wins.
  * corrected  corrections keep the full history (old values, who, when).
  * withdrawn  the manager can withdraw a special; it disappears from the guest menu
               at once, and a guest who was still deciding is told it is no longer available.
  * price lock a guest's proposed order keeps the price it was shown with.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

NS_SPECIALS = ("restaurant", "specials")
NS_SALES = ("restaurant", "special_sales")
WINDOWS = ["today", "tonight", "lunch", "weekend", "until_withdrawn"]
WINDOW_TITLES = {"today": "TODAY'S SPECIALS", "tonight": "TONIGHT'S SPECIALS",
                 "lunch": "LUNCH SPECIALS", "weekend": "WEEKEND SPECIALS",
                 "until_withdrawn": "CHEF'S SPECIALS"}
FIELDS = ["name", "category", "cuisine", "price", "spice_level", "spice_adjustable",
          "vegetarian", "vegan", "portions", "description"]
STATION = {"beverages": "bar", "desserts": "dessert"}
LOW_STOCK = 5                       # "only N left" from this many portions down


def window_bounds(window: str, now: datetime) -> tuple[datetime, datetime | None]:
    """When a special with this window is on the menu. Weekend = Friday 5 pm to Sunday night."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_of_day = day + timedelta(hours=23, minutes=59, seconds=59)
    if window == "today":
        return day, end_of_day
    if window == "tonight":
        return day + timedelta(hours=17), end_of_day
    if window == "lunch":
        return day + timedelta(hours=11), day + timedelta(hours=15)
    if window == "weekend":
        friday = day + timedelta(days=(4 - day.weekday()) % 7) if day.weekday() < 4 \
            else day - timedelta(days=day.weekday() - 4)
        return friday + timedelta(hours=17), friday + timedelta(days=2, hours=23, minutes=59, seconds=59)
    if window == "until_withdrawn":
        return now, None
    raise ValueError(f"window must be one of {WINDOWS}")


class SpecialsBoard:
    def __init__(self, store, clock):
        self.store = store        # ScopedStore: the manager can write specials, the waiter only sales
        self.clock = clock

    # ------------------------------------------------------------- reading
    def all(self) -> list[dict]:
        records = [i.value for i in self.store.search(NS_SPECIALS, limit=100_000)]
        return sorted(records, key=lambda r: r["created_ns"])

    def get(self, special_id: str) -> dict | None:
        item = self.store.get(NS_SPECIALS, special_id)
        return item.value if item else None

    def sold(self, special_id: str) -> int:
        item = self.store.get(NS_SALES, special_id)
        return item.value["sold"] if item else 0

    def portions_left(self, record: dict) -> int | None:
        """None = unlimited."""
        if record.get("portions") is None:
            return None
        return max(record["portions"] - self.sold(record["special_id"]), 0)

    def status(self, record: dict, now: datetime | None = None) -> str:
        """active | upcoming | expired | withdrawn | sold_out"""
        if record["status"] == "withdrawn":
            return "withdrawn"
        now = now or self.clock.now()
        start = datetime.fromisoformat(record["starts_at"])
        end = datetime.fromisoformat(record["ends_at"]) if record["ends_at"] else None
        if now < start:
            return "upcoming"
        if end and now > end:
            return "expired"
        return "sold_out" if self.portions_left(record) == 0 else "active"

    def on_menu(self) -> list[dict]:
        """What guests see right now: active and sold-out specials inside their window."""
        now = self.clock.now()
        return [r for r in self.all() if self.status(r, now) in ("active", "sold_out")]

    def find_current(self, name: str) -> dict | None:
        """The special with this name that is not withdrawn or expired (for corrections)."""
        wanted = name.strip().lower()
        now = self.clock.now()
        return next((r for r in reversed(self.all()) if r["name"].lower() == wanted
                     and self.status(r, now) in ("active", "sold_out", "upcoming")), None)

    # ------------------------------------------------- writing (manager only)
    def publish(self, draft: dict, window: str, approved_by: str, note: str = "") -> dict:
        """Put an approved special on the board. Same name as a current special = new version."""
        now = self.clock.now()
        current = self.find_current(draft["name"])
        if current:
            return self.correct(current["special_id"], draft, approved_by, window=window)
        start, end = window_bounds(window, now)
        special_id = f"SP{len(self.all()) + 1:03d}"
        record = {
            "special_id": special_id, **{f: draft.get(f) for f in FIELDS},
            "window": window, "starts_at": start.isoformat(), "ends_at": end.isoformat() if end else None,
            "version": 1, "status": "published", "approved_by": approved_by,
            "approved_at": now.isoformat(), "source_note": note[:500], "history": [],
            "created_ns": time.time_ns(),
        }
        self.store.put(NS_SPECIALS, special_id, record)
        return record

    def correct(self, special_id: str, changes: dict, approved_by: str, window: str | None = None) -> dict:
        """Apply approved changes as a new version; the old values stay in the history."""
        record = self.get(special_id)
        if record is None:
            raise KeyError(f"Unknown special {special_id}")
        now = self.clock.now()
        diff = {f: {"old": record[f], "new": changes[f]} for f in FIELDS
                if f in changes and changes[f] is not None and changes[f] != record[f]}
        updated = {**record, **{f: d["new"] for f, d in diff.items()}}
        if window and window != record["window"]:
            start, end = window_bounds(window, now)
            diff["window"] = {"old": record["window"], "new": window}
            updated.update(window=window, starts_at=start.isoformat(),
                           ends_at=end.isoformat() if end else None)
        if not diff:
            return record
        updated["version"] = record["version"] + 1
        updated["history"] = record["history"] + [{"version": record["version"], "changes": diff,
                                                   "by": approved_by, "at": now.isoformat()}]
        self.store.put(NS_SPECIALS, special_id, updated)
        return updated

    def withdraw(self, special_id: str, by: str, reason: str = "") -> dict:
        record = self.get(special_id)
        if record is None:
            raise KeyError(f"Unknown special {special_id}")
        now = self.clock.now().isoformat()
        updated = {**record, "status": "withdrawn", "version": record["version"] + 1,
                   "history": record["history"] + [{"version": record["version"],
                                                    "changes": {"status": {"old": "published", "new": "withdrawn"}},
                                                    "by": by, "at": now, "reason": reason}]}
        self.store.put(NS_SPECIALS, special_id, updated)
        return updated

    # ---------------------------------------------- writing (waiter system)
    def record_sale(self, special_id: str, quantity: int) -> int | None:
        """Count portions sold when an order is placed. Returns portions left (None = unlimited)."""
        self.store.put(NS_SALES, special_id, {"sold": self.sold(special_id) + quantity})
        return self.portions_left(self.get(special_id))
