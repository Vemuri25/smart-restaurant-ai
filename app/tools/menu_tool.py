"""Menu lookup tool: the agent's single source of truth for the menu.

The LLM never invents dishes, prices or availability. It only sees what this
tool returns, and the bill is always calculated here with plain arithmetic.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MENU_PATH = PROJECT_ROOT / "data" / "menu.json"

SPICE_ORDER = ["mild", "medium", "hot"]
CATEGORIES = ["appetizers", "main_course", "beverages", "desserts"]


@dataclass(frozen=True)
class MenuItem:
    id: str
    name: str
    category: str
    cuisine: str
    spice_level: str
    vegetarian: bool
    vegan: bool
    price: float
    rating: float
    review_count: int
    available: bool
    station: str
    description: str

    def to_dict(self) -> dict:
        return asdict(self)


def spice_levels_up_to(level: str | None) -> list[str] | None:
    """A guest who likes 'medium' can also have 'mild', but not 'hot'."""
    if level not in SPICE_ORDER:
        return None
    return SPICE_ORDER[: SPICE_ORDER.index(level) + 1]


class MenuTool:
    def __init__(self, menu_path: str | Path = DEFAULT_MENU_PATH):
        with open(menu_path, encoding="utf-8") as f:
            data = json.load(f)
        self.restaurant: str = data["restaurant"]
        self.currency: str = data["currency"]
        self.tax_rate: float = data["tax_rate"]
        self._items = {raw["id"]: MenuItem(**raw) for raw in data["items"]}
        self._sold_out: dict[str, bool] = {}   # live changes from the kitchen

    # ---------------------------------------------------------------- lookups
    def all_items(self) -> list[MenuItem]:
        return [self._live(item) for item in self._items.values()]

    def get_item(self, item_id: str) -> MenuItem | None:
        item = self._items.get(item_id)
        return self._live(item) if item else None

    def find_by_name(self, name: str) -> MenuItem | None:
        wanted = name.strip().lower()
        return next((i for i in self.all_items() if i.name.lower() == wanted), None)

    def cuisines(self) -> list[str]:
        return sorted({i.cuisine for i in self._items.values()})

    def search(
        self,
        cuisine: str | None = None,
        max_spice: str | None = None,
        vegetarian: bool = False,
        vegan: bool = False,
        categories: Iterable[str] | None = None,
        max_price: float | None = None,
        exclude_ids: Iterable[str] = (),
        only_available: bool = True,
    ) -> list[MenuItem]:
        """Filter the menu. Best-rated, most-reviewed dishes come first."""
        allowed_spice = spice_levels_up_to(max_spice)
        cats = set(categories) if categories else None
        excluded = set(exclude_ids)
        results = [
            item for item in self.all_items()
            if not (only_available and not item.available)
            and not (cuisine and item.cuisine.lower() != cuisine.lower())
            and not (allowed_spice and item.spice_level not in allowed_spice)
            and not (vegetarian and not item.vegetarian)
            and not (vegan and not item.vegan)
            and not (cats and item.category not in cats)
            and not (max_price is not None and item.price > max_price)
            and item.id not in excluded
        ]
        return sorted(results, key=lambda i: (-i.rating, -i.review_count))

    # ----------------------------------------------------------- availability
    def set_available(self, item_id: str, available: bool) -> None:
        if item_id not in self._items:
            raise KeyError(f"Unknown item {item_id}")
        self._sold_out[item_id] = available

    def _live(self, item: MenuItem) -> MenuItem:
        if item.id in self._sold_out:
            return replace(item, available=self._sold_out[item.id])
        return item

    # ---------------------------------------------------------------- billing
    def price_order(self, lines: list[dict]) -> dict:
        """lines: [{"item_id": "M001", "quantity": 2}, ...] -> itemised bill."""
        priced = []
        for line in lines:
            item = self.get_item(line["item_id"])
            if item is None:
                raise ValueError(f"Unknown item {line['item_id']}")
            qty = int(line.get("quantity", 1))
            if qty < 1:
                raise ValueError("Quantity must be at least 1")
            priced.append({
                "item_id": item.id, "name": item.name, "quantity": qty,
                "unit_price": item.price, "line_total": round(item.price * qty, 2),
                "station": item.station, "category": item.category,
            })
        subtotal = round(sum(p["line_total"] for p in priced), 2)
        tax = round(subtotal * self.tax_rate, 2)
        return {"lines": priced, "subtotal": subtotal, "tax": tax,
                "total": round(subtotal + tax, 2), "currency": self.currency}