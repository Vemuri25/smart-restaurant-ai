"""Thread-specific state: everything about ONE conversation (one table session).

The LangGraph checkpointer saves this per thread_id. It is never shared between
threads; facts about the customer that should last live in app/memory.py instead.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class RestaurantState(TypedDict, total=False):
    # conversation history for this thread (each turn appends)
    messages: Annotated[list[dict], operator.add]
    turn: int

    # this turn's input and what the LLM understood
    user_input: str
    forced_intent: str | None        # set by buttons (Browse menu, Bill) to skip the LLM
    intent: str                      # recommend | order | browse_menu | request_bill | update_preferences | forget | other | unclear
    request_filters: dict[str, Any]
    preference_updates: dict[str, Any]
    requested_items: list[dict]      # [{"item_id", "name", "quantity"}]

    # long-term memory, copied in at the start of each turn
    memory_consent: bool
    memory_prefs: dict[str, str]
    memory_report: dict[str, Any]

    # menu tool results and the recommendation
    effective_filters: dict[str, Any]
    candidates: list[dict]
    notes: list[str]
    validation: dict[str, Any]       # {"valid": bool, "issues": [...]}
    alternatives_for: dict[str, list[str]]   # sold-out dish id -> similar dish ids
    replacement_offers: list[dict]   # replacements still waiting for a y/n
    recommendation: dict[str, Any]
    proposed_order: list[dict]       # [{"item_id", "quantity", "spice"}]
    spice_options: list[dict]        # adjustable dishes the guest can set to l / m / h
    bill: dict[str, Any]

    # approval and outcome
    approval: dict[str, Any]         # {"decision": "approve" | "reject", "feedback": str}
    order_status: str                # none | pending_approval | submitted | rejected | cancelled
    order_id: str | None
    excluded_items: list[str]        # dishes rejected earlier in THIS thread
    thread_orders: Annotated[list[str], operator.add]   # orders placed in this session

    # end of the meal: feedback, bill and payment
    feedback_result: dict[str, Any]
    bill_due: float                  # amount to pay for this session's unpaid orders
    payment_prompt: str              # what the payment screen shows
    payment_status: str              # none | invalid | cash | online

    # output of the turn
    response: str
    trace: list[str]                 # nodes visited this turn (evidence for the demo)
