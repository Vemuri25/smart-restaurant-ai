"""Feedback tool: verified dish ratings that feed back into recommendations.

Flow: an order is registered when it is submitted -> after the meal the customer
rates each dish they ordered (1-5 stars, optional comment and photo) plus their
overall experience, or skips -> dish scores update -> the menu's live ratings
change, so the welcome screen and the agent's recommendations follow real feedback.

Design rules (see docs/decisions.md):
  * Everyone can rate, not just happy customers (avoids survivorship bias).
  * Only dishes from the customer's own submitted order can be rated (no fake reviews).
  * One feedback per order; skipping is always allowed and never blocks payment.
  * Scores are a weighted (Bayesian) average, so one review cannot jump a dish to #1.
  * Personal details typed into comments are redacted before storage.

Feedback is restaurant-wide data, so it lives in its own namespaces, separate
from each customer's personal memory.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from langgraph.store.base import BaseStore

from app.memory import SENSITIVE_PATTERNS
from app.tools.menu_tool import MenuTool

PRIOR_WEIGHT = 5          # the menu's existing rating counts as 5 "virtual" reviews
MAX_COMMENT = 500
ATTENTION_THRESHOLD = 3.0
ATTENTION_MIN_REVIEWS = 3

NS_ORDERS = ("feedback", "orders")
NS_OVERALL = ("feedback", "overall")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact(text: str) -> str:
    """Replace card numbers, phone numbers, emails etc. with [removed]."""
    for name, pattern in SENSITIVE_PATTERNS.items():
        if name in ("payment card", "email", "phone"):
            text = pattern.sub("[removed]", text)
    return text


class FeedbackError(ValueError):
    """The feedback could not be accepted."""


class FeedbackTool:
    def __init__(self, store: BaseStore, menu: MenuTool):
        self.store = store
        self.menu = menu

    @staticmethod
    def _dish_ns(dish_id: str) -> tuple[str, str, str]:
        return ("feedback", "dishes", dish_id)

    # ---------------------------------------------------------- registration
    def register_order(self, order_id: str, customer_id: str, dish_ids: list[str]) -> None:
        """Called when an order is submitted: these dishes become rateable."""
        self.store.put(NS_ORDERS, order_id, {
            "order_id": order_id, "customer_id": customer_id,
            "dish_ids": sorted(set(dish_ids)), "status": "awaiting_feedback",
            "created_at": _now(),
        })

    def rateable_dishes(self, order_id: str) -> list[dict]:
        order = self._get_order(order_id)
        return [{"id": d, "name": self.menu.get_item(d).name} for d in order["dish_ids"]]

    def status(self, order_id: str) -> str:
        """awaiting_feedback | submitted | skipped"""
        return self._get_order(order_id)["status"]

    def _get_order(self, order_id: str) -> dict:
        item = self.store.get(NS_ORDERS, order_id)
        if item is None:
            raise FeedbackError(f"Unknown order {order_id}")
        return item.value

    # ------------------------------------------------------------- submitting
    def submit(self, order_id: str, dish_ratings: dict[str, dict], overall: dict | None = None) -> dict:
        """dish_ratings: {"M001": {"stars": 5, "comment": "...", "photo": "img.jpg"}}
        overall: {"stars": 4, "comment": "..."}  (optional)"""
        order = self._get_order(order_id)
        if order["status"] != "awaiting_feedback":
            raise FeedbackError(f"Feedback for {order_id} was already {order['status']}")
        if not dish_ratings and not overall:
            raise FeedbackError("Nothing to submit; use skip() instead")

        clean: dict[str, dict] = {}
        for dish_id, rating in dish_ratings.items():
            if dish_id not in order["dish_ids"]:
                raise FeedbackError(f"{dish_id} was not part of order {order_id}")
            clean[dish_id] = self._clean_rating(rating)
        clean_overall = self._clean_rating(overall) if overall else None

        for dish_id, rating in clean.items():
            self.store.put(self._dish_ns(dish_id), uuid.uuid4().hex[:12],
                           {**rating, "order_id": order_id, "created_at": _now()})
            self._refresh_live_rating(dish_id)
        if clean_overall:
            self.store.put(NS_OVERALL, order_id, {**clean_overall, "created_at": _now()})
        self.store.put(NS_ORDERS, order_id, {**order, "status": "submitted"})
        return {"order_id": order_id, "dishes_rated": len(clean),
                "overall_rated": clean_overall is not None,
                "new_scores": {d: self.dish_score(d)["score"] for d in clean}}

    def skip(self, order_id: str) -> None:
        order = self._get_order(order_id)
        if order["status"] == "awaiting_feedback":
            self.store.put(NS_ORDERS, order_id, {**order, "status": "skipped"})

    @staticmethod
    def _clean_rating(rating: dict) -> dict:
        stars = rating.get("stars")
        if not isinstance(stars, int) or isinstance(stars, bool) or not 1 <= stars <= 5:
            raise FeedbackError("stars must be a whole number from 1 to 5")
        comment = redact(str(rating.get("comment") or "").strip())[:MAX_COMMENT]
        photo = rating.get("photo") or None
        return {"stars": stars, "comment": comment, "photo": photo}

    # ---------------------------------------------------------------- scores
    def dish_reviews(self, dish_id: str) -> list[dict]:
        return [i.value for i in self.store.search(self._dish_ns(dish_id), limit=10_000)]

    def dish_score(self, dish_id: str) -> dict:
        item = self.menu.get_item(dish_id)
        base, base_count = self.menu.base_rating(dish_id)
        reviews = self.dish_reviews(dish_id)
        n = len(reviews)
        total = sum(r["stars"] for r in reviews)
        weight = PRIOR_WEIGHT if base_count else 0          # new dishes and specials have no prior
        score = (weight * base + total) / (weight + n) if weight + n else 0.0
        return {"dish_id": dish_id, "name": item.name, "score": round(score, 2),
                "new_reviews": n, "new_average": round(total / n, 2) if n else None,
                "photos": sum(1 for r in reviews if r["photo"])}

    def reload_live_ratings(self) -> int:
        """After a restart, re-apply stored ratings to the menu. Returns dishes updated."""
        updated = 0
        for item in self.menu.all_items():
            if self.dish_reviews(item.id):
                self._refresh_live_rating(item.id)
                updated += 1
        return updated

    def _refresh_live_rating(self, dish_id: str) -> None:
        score = self.dish_score(dish_id)
        _, base_count = self.menu.base_rating(dish_id)
        self.menu.set_live_rating(dish_id, score["score"], base_count + score["new_reviews"])

    # ------------------------------------------------------ welcome & manager
    def top_dishes(self, n: int = 5, category: str | None = None) -> list[dict]:
        """For the welcome screen: best available dishes by live customer score."""
        items = self.menu.search(categories=[category] if category else None)
        return [{"id": i.id, "name": i.name, "category": i.category, "rating": i.rating,
                 "reviews": i.review_count} for i in items[:n]]

    def dishes_needing_attention(self) -> list[dict]:
        """Dishes whose new reviews average below 3 stars: a signal for the kitchen."""
        flagged = []
        for item in self.menu.all_items():
            s = self.dish_score(item.id)
            if s["new_reviews"] >= ATTENTION_MIN_REVIEWS and s["new_average"] < ATTENTION_THRESHOLD:
                comments = [r["comment"] for r in self.dish_reviews(item.id) if r["comment"]]
                flagged.append({**s, "recent_comments": comments[-3:]})
        return flagged

    def experience_summary(self) -> dict:
        orders = [i.value for i in self.store.search(NS_ORDERS, limit=10_000)]
        overall = [i.value["stars"] for i in self.store.search(NS_OVERALL, limit=10_000)]
        done = [o for o in orders if o["status"] != "awaiting_feedback"]
        submitted = sum(1 for o in done if o["status"] == "submitted")
        return {"orders": len(orders), "feedback_submitted": submitted,
                "feedback_skipped": len(done) - submitted,
                "response_rate": round(submitted / len(done), 2) if done else None,
                "overall_average": round(sum(overall) / len(overall), 2) if overall else None}
