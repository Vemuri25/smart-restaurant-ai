"""Workflow nodes and routing functions.

One LLM-powered agent runs this workflow. The LLM only understands messages and
writes recommendations; menu search, availability checks, billing, routing and
order submission are deterministic code.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.config import get_store
from langgraph.types import interrupt

from app.agents.llm import LLMError, RestaurantLLM
from app.memory import MemoryManager
from app.tools.feedback_tool import FeedbackTool
from app.tools.menu_tool import MenuTool
from app.tools.order_board import OrderBoard
from app.workflows.state import RestaurantState

log = logging.getLogger("restaurant")

MAX_DISHES = 3
APPROVE = re.compile(r"^\s*(y|yes|yeah|yep|ok|okay|approve[d]?|confirm|sure|go ahead|place it|sounds good|perfect)\b", re.I)
LABEL = {"cuisine": "cuisine", "spice_level": "spice level", "dietary": "dietary preference"}
COURSE_ORDER = ["main_course", "appetizers", "beverages", "desserts"]


def _ids(config: RunnableConfig) -> tuple[str, str]:
    c = config["configurable"]
    return c["customer_id"], c["thread_id"]


def _step(state: RestaurantState, name: str) -> list[str]:
    return list(state.get("trace", [])) + [name]


def _reply(state: RestaurantState, node: str, text: str, **extra: Any) -> dict:
    return {"response": text, "messages": [{"role": "assistant", "content": text}],
            "trace": _step(state, node), **extra}


def balanced_pick(candidates: list[dict], n: int) -> list[dict]:
    """Best dish per course (main, starter, drink, dessert), then fill up by rating."""
    picks: list[dict] = []
    for course in COURSE_ORDER:
        best = next((c for c in candidates if c["category"] == course), None)
        if best and len(picks) < n:
            picks.append(best)
    for c in candidates:
        if len(picks) >= n:
            break
        if c not in picks:
            picks.append(c)
    return picks


class RestaurantNodes:
    def __init__(self, llm: RestaurantLLM, menu: MenuTool, orders: OrderBoard, feedback: FeedbackTool):
        self.llm = llm
        self.menu = menu
        self.orders = orders
        self.feedback = feedback

    def _memory(self, config: RunnableConfig) -> MemoryManager:
        customer_id, _ = _ids(config)
        return MemoryManager(get_store(), customer_id, self.menu.cuisines())

    # ----------------------------------------------------------- 1. load memory
    def load_memory(self, state: RestaurantState, config: RunnableConfig) -> dict:
        mm = self._memory(config)
        consent = mm.has_consent()
        return {
            "turn": state.get("turn", 0) + 1,
            "messages": [{"role": "user", "content": state["user_input"]}],
            "memory_consent": consent,
            "memory_prefs": mm.get_preference_values() if consent else {},
            # reset everything that belongs to a single turn
            "intent": "other", "request_filters": {}, "preference_updates": {},
            "requested_items": [], "memory_report": {}, "effective_filters": {},
            "candidates": [], "notes": [], "validation": {}, "recommendation": {},
            "proposed_order": [], "bill": {}, "approval": {}, "order_status": "none",
            "order_id": None, "response": "",
            "excluded_items": state.get("excluded_items", []),
            "trace": ["load_memory"],
        }

    # ------------------------------------------------- 2. understand (LLM call)
    def understand_request(self, state: RestaurantState, config: RunnableConfig) -> dict:
        try:
            u = self.llm.understand(state["user_input"], self.menu, state.get("memory_prefs", {}))
        except LLMError as exc:
            log.warning("understand failed: %s", exc)
            return {"intent": "unclear", "trace": _step(state, "understand_request[llm_error]")}

        requested, notes = [], []
        for item in u.requested_items:
            match = self.menu.find_by_name(item.name)
            if match:
                requested.append({"item_id": match.id, "name": match.name, "quantity": item.quantity})
            else:
                notes.append(f"'{item.name}' is not on our menu.")
        intent = u.intent
        if intent == "order" and not requested:
            intent = "recommend"
        return {
            "intent": intent,
            "preference_updates": u.preference_updates.model_dump(exclude_none=True),
            "request_filters": u.request_filters.model_dump(exclude_none=True, exclude_defaults=True),
            "requested_items": requested, "notes": notes,
            "trace": _step(state, f"understand_request[{intent}]"),
        }

    # ------------------------------------------------------- 3. update memory
    def update_memory(self, state: RestaurantState, config: RunnableConfig) -> dict:
        _, thread_id = _ids(config)
        mm = self._memory(config)
        report = mm.apply_updates(state.get("preference_updates", {}), state["user_input"], thread_id)
        prefs = mm.get_preference_values() if mm.has_consent() else {}
        return {"memory_report": report, "memory_prefs": prefs, "trace": _step(state, "update_memory")}

    def forget_memory(self, state: RestaurantState, config: RunnableConfig) -> dict:
        removed = self._memory(config).forget_all()
        return _reply(state, "forget_memory",
                      f"Done. I deleted {removed} saved record(s) and turned memory off. "
                      "I won't remember your preferences unless you opt in again.",
                      memory_prefs={}, memory_consent=False)

    def confirm_preferences(self, state: RestaurantState, config: RunnableConfig) -> dict:
        text = describe_memory_report(state.get("memory_report", {})) or "Noted."
        return _reply(state, "confirm_preferences", f"{text} Would you like a recommendation?")

    def general_reply(self, state: RestaurantState, config: RunnableConfig) -> dict:
        if state.get("intent") == "unclear":
            text = "Sorry, I didn't quite catch that. Could you say it another way?"
        else:
            text = ("I can recommend dishes or take your order. Try 'What do you recommend?' "
                    "or 'I'd like a Mango Lassi'.")
        warning = describe_memory_report(state.get("memory_report", {}), warnings_only=True)
        return _reply(state, "general_reply", f"{warning} {text}".strip())

    # ------------------------------------------------- 4. menu lookup (tool)
    def _effective_filters(self, state: RestaurantState) -> dict:
        filters = dict(state.get("memory_prefs", {}))
        filters.update(state.get("preference_updates", {}))     # usable now, even without consent
        filters.update(state.get("request_filters", {}))        # this request wins
        return filters

    def _search(self, f: dict, exclude: set[str]) -> list[dict]:
        dietary = f.get("dietary")
        return [i.to_dict() for i in self.menu.search(
            cuisine=f.get("cuisine"), max_spice=f.get("spice_level"),
            vegetarian=dietary in ("vegetarian", "vegan"), vegan=dietary == "vegan",
            categories=f.get("categories"), max_price=f.get("max_price"), exclude_ids=exclude)]

    def menu_lookup(self, state: RestaurantState, config: RunnableConfig) -> dict:
        filters = self._effective_filters(state)
        if state["intent"] == "order":
            candidates = [self.menu.get_item(r["item_id"]).to_dict() for r in state["requested_items"]]
        else:
            candidates = self._search(filters, set(state.get("excluded_items", [])))
        return {"effective_filters": filters, "candidates": candidates,
                "trace": _step(state, f"menu_lookup[{len(candidates)} dishes]")}

    # --------------------------------------- 5. validation (conditional route)
    def check_availability(self, state: RestaurantState, config: RunnableConfig) -> dict:
        issues = []
        if state["intent"] == "order":
            issues = [{"type": "unavailable", "item_id": c["id"], "name": c["name"]}
                      for c in state["candidates"] if not c["available"]]
        elif not state["candidates"]:
            issues = [{"type": "no_match"}]
        valid = not issues
        return {"validation": {"valid": valid, "issues": issues},
                "trace": _step(state, f"check_availability[{'valid' if valid else 'invalid'}]")}

    def find_alternatives(self, state: RestaurantState, config: RunnableConfig) -> dict:
        notes = list(state.get("notes", []))
        exclude = set(state.get("excluded_items", []))
        filters = dict(state["effective_filters"])

        if state["intent"] == "order":
            candidates = [c for c in state["candidates"] if c["available"]]
            for issue in state["validation"]["issues"]:
                dish = self.menu.get_item(issue["item_id"])
                exclude.add(dish.id)
                similar = self._search({"cuisine": dish.cuisine, "categories": [dish.category],
                                        "dietary": "vegetarian" if dish.vegetarian else filters.get("dietary"),
                                        "spice_level": filters.get("spice_level")}, exclude)[:2]
                candidates += [s for s in similar if s["id"] not in {c["id"] for c in candidates}]
                names = ", ".join(s["name"] for s in similar)
                notes.append(f"{dish.name} is unavailable right now" + (f"; similar: {names}." if names else "."))
        else:
            candidates = []
            # Relax optional filters one at a time. Dietary needs are never relaxed.
            for key, label in (("max_price", "budget"), ("spice_level", "spice"),
                               ("categories", "course"), ("cuisine", "cuisine")):
                if key in filters:
                    filters.pop(key)
                    notes.append(f"Nothing matched exactly, so I relaxed the {label} filter.")
                    candidates = self._search(filters, exclude)
                    if candidates:
                        break
        return {"candidates": candidates, "notes": notes, "effective_filters": filters,
                "trace": _step(state, f"find_alternatives[{len(candidates)} found]")}

    def ask_clarification(self, state: RestaurantState, config: RunnableConfig) -> dict:
        notes = " ".join(state.get("notes", []))
        return _reply(state, "ask_clarification",
                      f"{notes} I couldn't find a dish that fits. Could you try a different "
                      "cuisine, course or budget?".strip())

    # ------------------------------------------------- 6. recommend (LLM call)
    def recommend(self, state: RestaurantState, config: RunnableConfig) -> dict:
        candidates = state["candidates"]
        by_id = {c["id"]: c for c in candidates}
        memory_note = describe_memory_report(state.get("memory_report", {}), changes_only=True)

        # A direct order with everything available needs no LLM.
        if state["intent"] == "order" and state["validation"]["valid"]:
            proposed = [{"item_id": r["item_id"], "quantity": r["quantity"]} for r in state["requested_items"]]
            return {"recommendation": {"ids": list(by_id), "message": f"{memory_note} Great choice!".strip(),
                                       "source": "direct"},
                    "proposed_order": proposed, "trace": _step(state, "recommend[direct]")}

        prefs_used = {**state.get("memory_prefs", {}), **state.get("preference_updates", {})}
        rejected = [self.menu.get_item(i).name for i in state.get("excluded_items", [])]
        try:
            rec = self.llm.recommend(state["user_input"], self.menu, candidates, prefs_used,
                                     state.get("notes", []), rejected, MAX_DISHES)
            ids = [i for i in rec.recommended_ids if i in by_id][:MAX_DISHES]      # guardrail
            proposed = [{"item_id": l.item_id, "quantity": l.quantity}
                        for l in rec.proposed_order if l.item_id in by_id]
            message, source = rec.message, "llm"
        except LLMError as exc:
            log.warning("recommend failed: %s", exc)
            ids, proposed, source = [], [], "fallback"
            message = "Here are our best-rated dishes that match what you asked for."
        if not ids:
            ids = [c["id"] for c in balanced_pick(candidates, MAX_DISHES)]
        if not proposed:
            proposed = [{"item_id": i, "quantity": 1} for i in ids]
        if state["intent"] == "order":
            # keep the available dishes the customer asked for, plus one alternative
            asked = [{"item_id": r["item_id"], "quantity": r["quantity"]} for r in state["requested_items"]
                     if by_id.get(r["item_id"], {}).get("available")]
            extra = [p for p in proposed if p["item_id"] not in {a["item_id"] for a in asked}][:1]
            proposed = asked + extra
        return {"recommendation": {"ids": ids, "message": f"{memory_note} {message}".strip(), "source": source},
                "proposed_order": proposed, "trace": _step(state, f"recommend[{source}]")}

    # ------------------------------------------------- 7. price (deterministic)
    def price_order(self, state: RestaurantState, config: RunnableConfig) -> dict:
        bill = self.menu.price_order(state["proposed_order"])
        lines = "\n".join(f"  {l['quantity']} x {l['name']}  ${l['line_total']:.2f}" for l in bill["lines"])
        message = (f"{state['recommendation']['message']}\n\nProposed order:\n{lines}\n"
                   f"  Total incl. tax: ${bill['total']:.2f}\n"
                   "Shall I place this order? Please approve or reject.")
        return {"bill": bill, "order_status": "pending_approval",
                "recommendation": {**state["recommendation"], "message": message},
                "messages": [{"role": "assistant", "content": message}],
                "trace": _step(state, "price_order")}

    # ------------------------------------------------- 8. human approval point
    def human_approval(self, state: RestaurantState, config: RunnableConfig) -> dict:
        # The graph pauses here. Nothing is submitted until the customer answers.
        answer = interrupt({"type": "order_approval",
                            "message": state["recommendation"]["message"],
                            "bill": state["bill"]})
        if isinstance(answer, dict):
            text = str(answer.get("feedback", ""))
            decision = "approve" if str(answer.get("decision", "")).lower() == "approve" else "reject"
        else:
            text = str(answer)
            decision = "approve" if APPROVE.search(text) else "reject"
        return {"approval": {"decision": decision, "feedback": text},
                "messages": [{"role": "user", "content": text or decision}],
                "trace": _step(state, f"human_approval[{decision}]")}

    def submit_order(self, state: RestaurantState, config: RunnableConfig) -> dict:
        customer_id, thread_id = _ids(config)
        # Re-check stock: a dish may have sold out while the customer was deciding.
        sold_out = [self.menu.get_item(l["item_id"]).name for l in state["proposed_order"]
                    if not self.menu.get_item(l["item_id"]).available]
        if sold_out:
            return _reply(state, "submit_order[blocked]",
                          f"Sorry, {', '.join(sold_out)} sold out while you were deciding, so I did NOT "
                          "place the order. Would you like something else?", order_status="cancelled")

        bill = state["bill"]
        order = self.orders.submit(customer_id, thread_id, bill)
        self._memory(config).record_order(order["order_id"], [l["name"] for l in bill["lines"]], thread_id)
        self.feedback.register_order(order["order_id"], customer_id, [l["item_id"] for l in bill["lines"]])
        lines = "\n".join(f"  {l['quantity']} x {l['name']}  ${l['line_total']:.2f}" for l in bill["lines"])
        text = (f"Order {order['order_id']} placed and sent to: {', '.join(sorted(order['station_tickets']))}.\n"
                f"{lines}\n  Subtotal ${bill['subtotal']:.2f} + tax ${bill['tax']:.2f} = ${bill['total']:.2f}\n"
                "Starters and drinks come first, then mains, then desserts. Enjoy your meal!")
        return _reply(state, "submit_order", text, order_status="submitted", order_id=order["order_id"])

    def handle_rejection(self, state: RestaurantState, config: RunnableConfig) -> dict:
        rejected = [l["item_id"] for l in state["proposed_order"]]
        excluded = list(dict.fromkeys(state.get("excluded_items", []) + rejected))
        others = self._search(state.get("effective_filters", {}), set(excluded))[:3]
        offer = (" Other options: " + ", ".join(o["name"] for o in others) + ".") if others else ""
        # One "no" is weak evidence, so it is NOT saved as a long-term dislike.
        return _reply(state, "handle_rejection",
                      f"No problem, I have NOT placed the order.{offer} "
                      "Tell me what you'd like instead.",
                      order_status="rejected", excluded_items=excluded)

    # ---------------------------------------------------------------- routing
    @staticmethod
    def route_after_understanding(state: RestaurantState) -> str:
        return "forget_memory" if state["intent"] == "forget" else "update_memory"

    @staticmethod
    def route_after_memory(state: RestaurantState) -> str:
        if state["intent"] == "update_preferences":
            return "confirm_preferences"
        if state["intent"] in ("recommend", "order"):
            return "menu_lookup"
        return "general_reply"

    @staticmethod
    def route_after_validation(state: RestaurantState) -> str:
        return "recommend" if state["validation"]["valid"] else "find_alternatives"

    @staticmethod
    def route_after_alternatives(state: RestaurantState) -> str:
        return "recommend" if state["candidates"] else "ask_clarification"

    @staticmethod
    def route_after_approval(state: RestaurantState) -> str:
        return "submit_order" if state["approval"]["decision"] == "approve" else "handle_rejection"


def describe_memory_report(report: dict, changes_only: bool = False, warnings_only: bool = False) -> str:
    """Turn a MemoryManager report into a short sentence for the customer."""
    if not report:
        return ""
    parts = []
    if not warnings_only:
        parts += [f"I'll remember your {LABEL[s['field']]}: {s['value']}." for s in report.get("saved", [])]
        parts += [f"Updated your {LABEL[c['field']]} from {c['old']} to {c['new']}."
                  for c in report.get("corrected", [])]
        if not changes_only:
            parts += [f"I already have your {LABEL[u['field']]} as {u['value']}."
                      for u in report.get("unchanged", [])]
    if report.get("skipped_no_consent"):
        parts.append("I'll use that for this visit only, since memory is off for you.")
    if report.get("sensitive_discarded"):
        found = ", ".join(report["sensitive_discarded"])
        parts.append(f"For your privacy I did not store the personal details you shared ({found}).")
    return " ".join(parts)
