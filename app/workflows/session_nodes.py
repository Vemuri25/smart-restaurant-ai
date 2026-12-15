"""Nodes for the rest of the dining session: browsing the menu, rating the meal,
getting the bill and paying. They extend the core ordering nodes in nodes.py."""

from __future__ import annotations

import re

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END
from langgraph.types import interrupt

from app.presenters import format_bill, format_menu
from app.tools.feedback_tool import FeedbackError
from app.workflows.nodes import APPROVE, RestaurantNodes, _reply, _step
from app.workflows.state import RestaurantState

CASH = re.compile(r"\bcash\b", re.I)
ONLINE = re.compile(r"\b(online|card|qr|upi|apple pay|google pay|pay online)\b", re.I)


class SessionNodes(RestaurantNodes):
    # ------------------------------------------- sold-out dish: ask first
    def confirm_replacement(self, state: RestaurantState, config: RunnableConfig) -> dict:
        offer = state["replacement_offers"][0]
        first = offer["options"][0]
        second = offer["options"][1] if len(offer["options"]) > 1 else None
        question = f"Sorry, {offer['missing']} is sold out tonight. Would you like {first['name']} instead? (y/n)"
        if second:
            question += f"\n(Or type '{second['name']}' if you prefer that.)"
        # Pause: the guest decides; nothing is swapped without a yes.
        answer = str(interrupt({"type": "replacement", "message": question, "offer": offer})).lower()

        if second and second["name"].lower() in answer:
            chosen = second
        elif APPROVE.search(answer) or first["name"].lower() in answer:
            chosen = first
        else:
            chosen = None
        proposed = list(state.get("proposed_order", []))
        if chosen:
            proposed.append({"item_id": chosen["id"], "quantity": offer["quantity"]})
            note = f"Added {chosen['name']} in place of {offer['missing']}."
        else:
            note = f"No problem, I left out {offer['missing']}."
        message = " ".join(m for m in (state["recommendation"].get("message", ""), note) if m)
        return {"proposed_order": proposed, "replacement_offers": state["replacement_offers"][1:],
                "recommendation": {**state["recommendation"], "message": message},
                "trace": _step(state, f"confirm_replacement[{'yes' if chosen else 'no'}]")}

    def nothing_to_order(self, state: RestaurantState, config: RunnableConfig) -> dict:
        note = state.get("recommendation", {}).get("message", "")
        return _reply(state, "nothing_to_order",
                      f"{note} Nothing has been ordered. Press 1 to browse the menu or tell me "
                      "what you'd like instead.".strip())

    # ------------------------------------------------------------ browse menu
    def show_menu(self, state: RestaurantState, config: RunnableConfig) -> dict:
        filters = state.get("request_filters", {})
        text = format_menu(self.menu, filters.get("categories") or None,
                           vegetarian_only=filters.get("dietary") in ("vegetarian", "vegan"))
        return _reply(state, "show_menu", text)

    # ------------------------------------------- feedback before the bill
    def _unrated_orders(self, state: RestaurantState) -> list[str]:
        return [o for o in state.get("thread_orders", []) if self.feedback.status(o) == "awaiting_feedback"]

    def collect_feedback(self, state: RestaurantState, config: RunnableConfig) -> dict:
        if not state.get("thread_orders"):
            return {"feedback_result": {"status": "no_orders"}, "trace": _step(state, "collect_feedback[no orders]")}
        unrated = self._unrated_orders(state)
        if not unrated:
            return {"feedback_result": {"status": "already_done"},
                    "trace": _step(state, "collect_feedback[already done]")}

        dishes = {d["id"]: d["name"] for o in unrated for d in self.feedback.rateable_dishes(o)}
        # Pause: the screen shows star ratings for each dish, plus Skip.
        answer = interrupt({
            "type": "feedback",
            "message": "How was your meal? Rate each dish and your overall experience (1-5 stars). "
                       "You can add one comment and a photo at the end, or skip straight to the bill.",
            "dishes": [{"id": k, "name": v} for k, v in dishes.items()],
        })
        if not isinstance(answer, dict) or answer.get("skip"):
            for order_id in unrated:
                self.feedback.skip(order_id)
            return {"feedback_result": {"status": "skipped"}, "trace": _step(state, "collect_feedback[skipped]")}

        ratings = answer.get("dishes", {})
        overall = answer.get("overall")
        submitted, errors = 0, []
        for i, order_id in enumerate(unrated):
            order_dishes = {d["id"] for d in self.feedback.rateable_dishes(order_id)}
            mine = {k: v for k, v in ratings.items() if k in order_dishes}
            try:
                if mine or (overall and i == 0):
                    self.feedback.submit(order_id, mine, overall if i == 0 else None)
                    submitted += 1
                else:
                    self.feedback.skip(order_id)
            except FeedbackError as exc:
                errors.append(str(exc))
                self.feedback.skip(order_id)
        status = "submitted" if submitted else "skipped"
        return {"feedback_result": {"status": status, "errors": errors},
                "trace": _step(state, f"collect_feedback[{status}]")}

    # --------------------------------------------------------------- the bill
    def billing(self, state: RestaurantState, config: RunnableConfig) -> dict:
        if state.get("feedback_result", {}).get("status") == "no_orders":
            return _reply(state, "billing[no orders]",
                          "You haven't placed an order yet, so there's nothing to pay. "
                          "Would you like to see the menu?", bill_due=0.0)
        unpaid = self.orders.unpaid(state.get("thread_orders", []))
        if not unpaid:
            return _reply(state, "billing[already paid]",
                          "Your bill is already settled. Thank you for dining with us!", bill_due=0.0)
        thanks = {"submitted": "Thank you for your feedback! It helps the next guest choose.\n",
                  "skipped": "No problem, maybe next time.\n"}.get(state["feedback_result"]["status"], "")
        bill_text = thanks + "\n" + format_bill(unpaid)
        due = round(sum(o["bill"]["total"] for o in unpaid), 2)
        return {"bill_due": due, "payment_prompt": bill_text, "payment_status": "none",
                "messages": [{"role": "assistant", "content": bill_text}],
                "trace": _step(state, "billing")}

    # ---------------------------------------------------------------- payment
    def payment(self, state: RestaurantState, config: RunnableConfig) -> dict:
        # Pause: the guest chooses online or cash.
        answer = str(interrupt({"type": "payment", "message": state["payment_prompt"],
                                "total": state["bill_due"]}))
        order_ids = [o["order_id"] for o in self.orders.unpaid(state.get("thread_orders", []))]
        due = state["bill_due"]
        if CASH.search(answer):
            self.orders.mark_paid(order_ids, "cash_requested")
            return _reply(state, "payment[cash]",
                          f"🛎  A waiter is on the way to collect ${due:.2f} in cash. "
                          "Thank you for dining with us!", payment_status="cash")
        if ONLINE.search(answer):
            receipt = self.orders.mark_paid(order_ids, "online")
            return _reply(state, "payment[online]",
                          f"✅ Payment of ${due:.2f} received (test mode: real card payments come "
                          f"with the web version). Receipt {receipt}. Thank you for dining with us!",
                          payment_status="online")
        return {"payment_status": "invalid",
                "payment_prompt": f"Please type 'online' or 'cash' to pay ${due:.2f}.",
                "trace": _step(state, "payment[unclear]")}

    # ---------------------------------------------------------------- routing
    @staticmethod
    def route_after_recommend(state: RestaurantState) -> str:
        if state.get("replacement_offers"):
            return "confirm_replacement"
        return "price_order" if state.get("proposed_order") else "nothing_to_order"

    @staticmethod
    def route_after_billing(state: RestaurantState) -> str:
        return "payment" if state.get("bill_due") else END

    @staticmethod
    def route_after_payment(state: RestaurantState) -> str:
        return END if state.get("payment_status") in ("cash", "online") else "payment"
