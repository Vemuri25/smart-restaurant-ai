"""The restaurant clock. Specials are only shown inside their time window
(tonight, lunch, weekend...), so the clock decides what guests see.

For demos the manager can set a simulated time ("it is Saturday 7 pm"). It is
stored in the shared database, so the guest screen in another terminal sees the
same time. With no simulated time the real local time is used.
"""

from __future__ import annotations

from datetime import datetime

NS_SETTINGS = ("restaurant", "settings")
FORMAT = "%Y-%m-%d %H:%M"


class Clock:
    def __init__(self, store):
        self.store = store          # a ScopedStore: only the manager may change the clock

    def now(self) -> datetime:
        item = self.store.get(NS_SETTINGS, "clock")
        simulated = item.value.get("simulated") if item else None
        return datetime.fromisoformat(simulated) if simulated else datetime.now().replace(microsecond=0)

    @property
    def simulated(self) -> bool:
        item = self.store.get(NS_SETTINGS, "clock")
        return bool(item and item.value.get("simulated"))

    def set(self, when: str | datetime | None) -> None:
        """'2026-12-26 19:00' or a datetime: simulate that time. None: back to the real clock."""
        if isinstance(when, str):
            when = datetime.strptime(when.strip(), FORMAT)
        self.store.put(NS_SETTINGS, "clock", {"simulated": when.isoformat() if when else None})
