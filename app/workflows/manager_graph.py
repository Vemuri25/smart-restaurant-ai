"""The Menu agent's workflow (management side).

    read_note (LLM) -> check_drafts -> ask_manager (pause, loops until nothing is missing)
                    -> preview -> manager_approval (pause: y/n) -> publish | discard

The LLM only structures the manager's note. Code checks every field, asks for what is
missing (it never guesses a price, portions or diet) and publishes to the shared
specials board only after the signed-in manager or team head approves. Drafts live in
the private management namespace until then, so guests never see an unapproved special.
"""

from __future__ import annotations

import logging
import re
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from app.agents.llm import LLMError
from app.tools.menu_tool import SPICE_WORD, MenuTool, parse_spice
from app.tools.specials_board import WINDOWS, SpecialsBoard

log = logging.getLogger("restaurant")

NS_DRAFTS = ("manager", "drafts")
MAX_PRICE = 200.0
YES = re.compile(r"^\s*(y|yes|yeah|ok|okay|approve[d]?|publish|confirm|sure)\b", re.I)
NO = re.compile(r"^\s*(n|no|nope)\b", re.I)
QUESTIONS = {
    "name": "'{name}' is already a regular dish. What should the special be called?",
    "price": "What is the price of {name}? (e.g. 18.99)",
    "portions": "How many portions of {name} can the kitchen make? (a number, or 'unlimited')",
    "vegetarian": "Is {name} vegetarian? (y/n)",
    "spice_level": "How spicy is {name}? (l = mild, m = medium, h = hot)",
    "window": "When should these specials be on the menu? (today / tonight / lunch / weekend / until_withdrawn)",
}
REQUIRED_NEW = ["name", "price", "portions", "vegetarian", "spice_level"]


class ManagerState(TypedDict, total=False):
    note: str
    action: str                      # add | correct | withdraw | other
    window: str | None
    target: str | None
    drafts: list[dict]               # [{"mode": "new" | "update", "special_id", "fields": {...}}]
    question: dict | None            # what the Menu agent is asking the manager
    error: str
    preview: str
    approval: str                    # approve | reject
    published: list[dict]
    response: str
    trace: list[str]


def _step(state: ManagerState, name: str) -> list[str]:
    return list(state.get("trace", [])) + [name]


def describe(fields: dict, window: str | None = None) -> str:
    """'Mutton Keema · $18.99 · non-veg · medium (l/m/h) · 20 portions · weekend'"""
    parts = [fields.get("name", "?")]
    if fields.get("price") is not None:
        parts.append(f"${fields['price']:.2f}")
    if fields.get("vegetarian") is not None:
        parts.append("vegan" if fields.get("vegan") else "veg" if fields["vegetarian"] else "non-veg")
    if fields.get("spice_level"):
        parts.append(SPICE_WORD[fields["spice_level"]] + (" (l/m/h)" if fields.get("spice_adjustable") else ""))
    if "portions" in fields:
        parts.append("unlimited portions" if fields["portions"] is None else f"{fields['portions']} portions")
    if window:
        parts.append(window.replace("_", " "))
    return " · ".join(parts)


class ManagerNodes:
    def __init__(self, llm, menu: MenuTool, board: SpecialsBoard, store, approver: str = "MANAGER"):
        self.llm = llm
        self.menu = menu
        self.board = board
        self.store = store          # ScopedStore for management (private drafts live here)
        self.approver = approver    # the signed-in manager or team head, e.g. "charan (team_head)"

    def _regular_names(self) -> set[str]:
        return {i.name.lower() for i in self.menu.all_items() if not i.special}

    # ------------------------------------------------------ 1. read (LLM call)
    def read_note(self, state: ManagerState, config: RunnableConfig) -> dict:
        current = [r["name"] for r in self.board.all() if self.board.status(r) in ("active", "sold_out", "upcoming")]
        reset = {"drafts": [], "question": None, "error": "", "preview": "", "approval": "",
                 "published": [], "response": "", "window": None, "target": None}
        try:
            req = self.llm.read_note(state["note"], self.menu, current)
        except LLMError as exc:
            log.warning("menu agent failed: %s", exc)
            return {**reset, "action": "other", "trace": ["read_note[llm_error]"],
                    "error": "Sorry, I couldn't read that note. Please try again in a moment."}

        drafts = []
        for s in req.specials:
            fields = s.model_dump()
            unlimited = fields.pop("unlimited_portions")
            existing = self.board.find_current(req.target or s.name) if req.action == "correct" \
                else self.board.find_current(s.name)
            if existing:            # same name as a current special: this is a correction
                changes = {k: v for k, v in fields.items() if v is not None and k != "category"}
                if unlimited:
                    changes["portions"] = None
                changes["name"] = changes.get("name") or existing["name"]
                drafts.append({"mode": "update", "special_id": existing["special_id"], "fields": changes})
            elif req.action == "add":
                fields["vegan"] = bool(fields["vegan"]) if fields["vegetarian"] else False
                fields["spice_adjustable"] = bool(fields["spice_adjustable"])
                if unlimited:
                    fields["portions"] = None
                elif fields["portions"] is None:
                    fields["portions"] = "?"           # unknown: must be asked
                drafts.append({"mode": "new", "special_id": None, "fields": fields})
        action = req.action
        if action == "correct" and not drafts:
            action = "other"
            reset["error"] = f"There is no current special called '{req.target or 'that'}'."
        # the draft is private to management until it is approved
        self.store.put(NS_DRAFTS, config["configurable"]["thread_id"], {"note": state["note"], "drafts": drafts})
        return {**reset, "action": action, "window": req.window, "target": req.target, "drafts": drafts,
                "error": reset["error"], "trace": [f"read_note[{action}: {len(drafts)} special(s)]"]}

    # ------------------------------------------------- 2. check (deterministic)
    def _missing(self, draft: dict) -> str | None:
        f = draft["fields"]
        if draft["mode"] == "update":
            if f.get("name", "").lower() in self._regular_names():
                return "name"
            return None
        for field in REQUIRED_NEW:
            value = f.get(field)
            if field == "name" and value.lower() in self._regular_names():
                return "name"
            if field == "portions" and value == "?":
                return "portions"
            if field != "portions" and value is None:
                return field
        return None

    def check_drafts(self, state: ManagerState, config: RunnableConfig) -> dict:
        drafts = [dict(d, fields=dict(d["fields"])) for d in state["drafts"]]
        for d in drafts:                                 # a price that makes no sense is asked again
            p = d["fields"].get("price")
            if p is not None and not (0 < p <= MAX_PRICE):
                if d["mode"] == "new":
                    d["fields"]["price"] = None
                else:
                    d["fields"].pop("price")
        for index, d in enumerate(drafts):
            field = self._missing(d)
            if field:
                name = d["fields"].get("name") or "this special"
                return {"drafts": drafts, "question": {"index": index, "field": field,
                                                       "message": QUESTIONS[field].format(name=name)},
                        "trace": _step(state, f"check_drafts[ask {field}]")}
        if any(d["mode"] == "new" for d in drafts) and state.get("window") not in WINDOWS:
            return {"drafts": drafts, "question": {"index": None, "field": "window", "message": QUESTIONS["window"]},
                    "trace": _step(state, "check_drafts[ask window]")}
        return {"drafts": drafts, "question": None, "trace": _step(state, "check_drafts[complete]")}

    def ask_manager(self, state: ManagerState, config: RunnableConfig) -> dict:
        q = state["question"]
        message = (state.get("error") + "\n" if state.get("error") else "") + q["message"]
        answer = str(interrupt({"type": "missing_info", "field": q["field"], "message": message})).strip()
        value, error = self._parse(q["field"], answer)
        if error:
            return {"error": error, "trace": _step(state, f"ask_manager[{q['field']}: invalid]")}
        if q["field"] == "window":
            return {"window": value, "error": "", "trace": _step(state, "ask_manager[window]")}
        drafts = [dict(d, fields=dict(d["fields"])) for d in state["drafts"]]
        fields = drafts[q["index"]]["fields"]
        fields[q["field"]] = value
        if q["field"] == "vegetarian":
            fields["vegan"] = bool(fields.get("vegan")) and value
        return {"drafts": drafts, "error": "", "trace": _step(state, f"ask_manager[{q['field']}]")}

    def _parse(self, field: str, answer: str) -> tuple[Any, str]:
        """Turn the manager's answer into a value, or explain what is wrong."""
        if field == "price":
            m = re.search(r"\d+(?:\.\d{1,2})?", answer)
            price = float(m.group()) if m else 0
            return (price, "") if 0 < price <= MAX_PRICE else (None, f"Please type a price between 0 and {MAX_PRICE:.0f}.")
        if field == "portions":
            if re.search(r"unlimited|no limit", answer, re.I):
                return None, ""
            m = re.search(r"\d+", answer)
            n = int(m.group()) if m else 0
            return (n, "") if 1 <= n <= 1000 else (None, "Please type a number of portions, or 'unlimited'.")
        if field == "vegetarian":
            if YES.search(answer) or re.search(r"\bveg(etarian)?\b", answer, re.I) and "non" not in answer.lower():
                return True, ""
            if NO.search(answer) or "non" in answer.lower():
                return False, ""
            return None, "Please answer y or n."
        if field == "spice_level":
            level = parse_spice(answer)
            return (level, "") if level else (None, "Please type l, m or h.")
        if field == "window":
            w = answer.lower().replace(" ", "_")
            w = {"until_further_notice": "until_withdrawn"}.get(w, w)
            return (w, "") if w in WINDOWS else (None, f"Please type one of: {', '.join(WINDOWS)}.")
        if field == "name":
            name = answer.strip()
            if not name or name.lower() in self._regular_names():
                return None, "Please type a name that is not already on the regular menu."
            return name, ""
        return None, "Unknown question."

    # -------------------------------------------------- withdrawal (no LLM fields)
    def prepare_withdrawal(self, state: ManagerState, config: RunnableConfig) -> dict:
        names = [state.get("target")] + [s["fields"].get("name") for s in state.get("drafts", [])]
        record = next((self.board.find_current(n) for n in names if n and self.board.find_current(n)), None)
        if not record:
            return {"error": f"There is no current special called '{state.get('target')}'.", "drafts": [],
                    "trace": _step(state, "prepare_withdrawal[not found]")}
        draft = {"mode": "withdraw", "special_id": record["special_id"], "fields": {"name": record["name"]}}
        return {"drafts": [draft], "trace": _step(state, "prepare_withdrawal")}

    # ------------------------------------------------- 3. preview and approval
    def preview(self, state: ManagerState, config: RunnableConfig) -> dict:
        lines = ["📝 Draft from the Menu agent (not visible to guests yet):"]
        for d in state["drafts"]:
            if d["mode"] == "new":
                lines.append(f"  NEW      {describe(d['fields'], state.get('window'))}")
            elif d["mode"] == "update":
                old = self.board.get(d["special_id"])
                changes = [f"{k} {old[k]} → {v}" for k, v in d["fields"].items() if k in old and old[k] != v]
                lines.append(f"  UPDATE   {old['name']} ({d['special_id']} v{old['version']} → v{old['version'] + 1}): "
                             + (", ".join(changes) or "no change"))
            else:
                lines.append(f"  WITHDRAW {d['fields']['name']} ({d['special_id']}): guests will no longer see it")
        lines.append("Publish this to the guest menu? (y/n)")
        return {"preview": "\n".join(lines), "trace": _step(state, "preview")}

    def manager_approval(self, state: ManagerState, config: RunnableConfig) -> dict:
        # Pause: nothing reaches the shared board until the manager or team head says yes.
        answer = str(interrupt({"type": "manager_approval", "message": state["preview"]}))
        decision = "approve" if YES.search(answer) else "reject"
        return {"approval": decision, "trace": _step(state, f"manager_approval[{decision}]")}

    def publish(self, state: ManagerState, config: RunnableConfig) -> dict:
        published, lines = [], [f"✅ Published to the shared specials board (approved by {self.approver}):"]
        for d in state["drafts"]:
            if d["mode"] == "new":
                r = self.board.publish(d["fields"], state["window"], self.approver, state.get("note", ""))
            elif d["mode"] == "update":
                r = self.board.correct(d["special_id"], d["fields"], self.approver)
            else:
                r = self.board.withdraw(d["special_id"], self.approver, state.get("note", ""))
            published.append(r)
            when = self.board.status(r)
            lines.append(f"  {r['special_id']} v{r['version']}  {r['name']}  [{when}]")
        lines.append("The Waiter agent reads this board, so guests see the change on their next screen.")
        self.store.delete(NS_DRAFTS, config["configurable"]["thread_id"])
        return {"published": published, "response": "\n".join(lines), "trace": _step(state, "publish")}

    def discard(self, state: ManagerState, config: RunnableConfig) -> dict:
        self.store.delete(NS_DRAFTS, config["configurable"]["thread_id"])
        return {"response": "Okay, nothing was published. The draft was discarded.",
                "trace": _step(state, "discard")}

    def reply(self, state: ManagerState, config: RunnableConfig) -> dict:
        text = state.get("error") or ("I can add specials, correct them or withdraw them. Try: "
                                      "'Weekend specials: Mutton Keema 18.99 medium, 20 portions'.")
        return {"response": text, "trace": _step(state, "reply")}

    # ---------------------------------------------------------------- routing
    @staticmethod
    def route_after_reading(state: ManagerState) -> str:
        if state["action"] == "withdraw":
            return "prepare_withdrawal"
        if state["action"] in ("add", "correct") and state["drafts"]:
            return "check_drafts"
        return "reply"

    @staticmethod
    def route_after_check(state: ManagerState) -> str:
        return "ask_manager" if state.get("question") else "preview"

    @staticmethod
    def route_after_withdrawal(state: ManagerState) -> str:
        return "preview" if state.get("drafts") else "reply"

    @staticmethod
    def route_after_approval(state: ManagerState) -> str:
        return "publish" if state["approval"] == "approve" else "discard"


def build_manager_graph(nodes: ManagerNodes, checkpointer: BaseCheckpointSaver, store: BaseStore):
    g = StateGraph(ManagerState)
    for name in ("read_note", "check_drafts", "ask_manager", "prepare_withdrawal", "preview",
                 "manager_approval", "publish", "discard", "reply"):
        g.add_node(name, getattr(nodes, name))
    g.add_edge(START, "read_note")
    g.add_conditional_edges("read_note", nodes.route_after_reading, ["check_drafts", "prepare_withdrawal", "reply"])
    g.add_conditional_edges("check_drafts", nodes.route_after_check, ["ask_manager", "preview"])
    g.add_edge("ask_manager", "check_drafts")
    g.add_conditional_edges("prepare_withdrawal", nodes.route_after_withdrawal, ["preview", "reply"])
    g.add_edge("preview", "manager_approval")
    g.add_conditional_edges("manager_approval", nodes.route_after_approval, ["publish", "discard"])
    for name in ("publish", "discard", "reply"):
        g.add_edge(name, END)
    return g.compile(checkpointer=checkpointer, store=store)
