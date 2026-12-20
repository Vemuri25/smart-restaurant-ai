"""Menu lookup tool: the agent's single source of truth for the menu.

The LLM never invents dishes, prices or availability. It only sees what this
tool returns, and the bill is always calculated here with plain arithmetic.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MENU_PATH = PROJECT_ROOT / "data" / "menu.json"

SPICE_ORDER = ["mild", "medium", "hot"]
CATEGORIES = ["appetizers", "main_course", "breads", "beverages", "desserts"]
# Per-dish spice choice: the guest types l, m or h (or says it in words).
SPICE_KEYS = {"l": "mild", "m": "medium", "h": "hot"}
SPICE_WORD = {"mild": "low", "medium": "medium", "hot": "hot"}      # how a choice is shown
OPTIONAL_FIELDS = {"spice_adjustable": False, "special": False}   # may be left out of menu.json
STATIONS = ["kitchen", "bar", "dessert"]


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
    spice_adjustable: bool = False   # the kitchen can make it low, medium or hot
    special: bool = False            # comes from the specials board, not menu.json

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
        self._items: dict[str, MenuItem] = {}
        for position, raw in enumerate(data["items"], start=1):
            item = self._validate(raw, position)
            if item.id in self._items:
                raise ValueError(f"menu.json item #{position}: duplicate id '{item.id}'")
            self._items[item.id] = item
        self._sold_out: dict[str, bool] = {}   # live changes from the kitchen
        self._live_ratings: dict[str, tuple[float, int]] = {}   # from customer feedback
        self.specials = None                   # SpecialsBoard, attached by the agents

    # --------------------------------------------------------------- specials
    def attach_specials(self, board) -> None:
        """Let today's approved specials appear on the menu next to the regular dishes."""
        self.specials = board

    def _special_item(self, record: dict) -> MenuItem:
        status = self.specials.status(record)
        return MenuItem(
            id=record["special_id"], name=record["name"], category=record["category"],
            cuisine=record.get("cuisine") or "Chef's special", spice_level=record["spice_level"],
            vegetarian=record["vegetarian"], vegan=record["vegan"], price=record["price"],
            rating=0.0, review_count=0, available=status == "active",
            station={"beverages": "bar", "desserts": "dessert"}.get(record["category"], "kitchen"),
            description=record.get("description") or "", spice_adjustable=record["spice_adjustable"],
            special=True)

    def special_items(self) -> list[MenuItem]:
        """Specials guests can see now (in their time window), sold out ones included."""
        if self.specials is None:
            return []
        return [self._live(self._special_item(r)) for r in self.specials.on_menu()]

    # ------------------------------------------------------------- validation
    @staticmethod
    def _validate(raw: dict, position: int) -> MenuItem:
        """Turn one JSON entry into a MenuItem, or explain exactly what is wrong."""
        where = f"menu.json item #{position} ({raw.get('id', 'no id')})"
        expected = {f.name for f in fields(MenuItem)}
        raw = {**OPTIONAL_FIELDS, **raw}
        missing, extra = expected - raw.keys(), raw.keys() - expected
        if missing:
            raise ValueError(f"{where}: missing field(s) {sorted(missing)}")
        if extra:
            raise ValueError(f"{where}: unknown field(s) {sorted(extra)}")
        checks = [
            (raw["category"] in CATEGORIES, f"category must be one of {CATEGORIES}"),
            (raw["spice_level"] in SPICE_ORDER, f"spice_level must be one of {SPICE_ORDER}"),
            (raw["station"] in STATIONS, f"station must be one of {STATIONS}"),
            (isinstance(raw["price"], (int, float)) and raw["price"] > 0, "price must be a positive number"),
            (isinstance(raw["rating"], (int, float)) and 0 <= raw["rating"] <= 5, "rating must be between 0 and 5"),
            (all(isinstance(raw[k], bool) for k in ("vegetarian", "vegan", "available", "spice_adjustable")),
             "vegetarian, vegan, available and spice_adjustable must be true or false"),
            (raw["special"] is False, "specials are added by the manager, not in menu.json"),
            (not raw["vegan"] or raw["vegetarian"], "a vegan dish must also be vegetarian"),
        ]
        for ok, message in checks:
            if not ok:
                raise ValueError(f"{where}: {message}")
        return MenuItem(**raw)

    # ---------------------------------------------------------------- lookups
    def all_items(self) -> list[MenuItem]:
        return [self._live(item) for item in self._items.values()] + self.special_items()

    def get_item(self, item_id: str) -> MenuItem | None:
        item = self._items.get(item_id)
        if item:
            return self._live(item)
        record = self.specials.get(item_id) if self.specials else None
        return self._live(self._special_item(record)) if record else None   # also old specials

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
        if self.get_item(item_id) is None:
            raise KeyError(f"Unknown item {item_id}")
        self._sold_out[item_id] = available

    def base_rating(self, item_id: str) -> tuple[float, int]:
        """Rating and review count from menu.json, before any live feedback (specials start at 0)."""
        item = self._items.get(item_id)
        return (item.rating, item.review_count) if item else (0.0, 0)

    def set_live_rating(self, item_id: str, rating: float, review_count: int) -> None:
        """Called by the feedback tool so rankings follow what customers think."""
        if self.get_item(item_id) is None:
            raise KeyError(f"Unknown item {item_id}")
        self._live_ratings[item_id] = (round(rating, 2), review_count)

    def _live(self, item: MenuItem) -> MenuItem:
        if item.id in self._sold_out:
            item = replace(item, available=self._sold_out[item.id])
        if item.id in self._live_ratings:
            rating, count = self._live_ratings[item.id]
            item = replace(item, rating=rating, review_count=count)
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
            spice = line.get("spice") if item.spice_adjustable else None
            if spice is not None and spice not in SPICE_ORDER:
                raise ValueError(f"spice must be one of {SPICE_ORDER}")
            priced.append({
                "item_id": item.id, "name": item.name, "quantity": qty, "spice": spice,
                "unit_price": item.price, "line_total": round(item.price * qty, 2),
                "station": item.station, "category": item.category,
            })
        subtotal = round(sum(p["line_total"] for p in priced), 2)
        tax = round(subtotal * self.tax_rate, 2)
        return {"lines": priced, "subtotal": subtotal, "tax": tax,
                "total": round(subtotal + tax, 2), "currency": self.currency}


def parse_spice(text: str | None) -> str | None:
    """'l' / 'm' / 'h', or words like 'not spicy', 'medium', 'extra hot' -> mild | medium | hot.
    Empty or unclear -> None (keep the default). Spice never changes the price."""
    t = (text or "").strip().lower()
    if t in SPICE_KEYS:
        return SPICE_KEYS[t]
    if re.search(r"\b(not spicy|no spice|less spicy|low|mild)\b", t):
        return "mild"
    if re.search(r"\b(extra hot|very spicy|spicy|hot)\b", t):
        return "hot"
    if re.search(r"\b(medium|normal|regular)\b", t):
        return "medium"
    return None
