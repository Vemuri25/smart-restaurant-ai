"""Project 1 demonstration: runs every required scenario with the real DeepSeek model,
checks the expected behaviour, and writes an evidence log to docs/demo_output.md.

    python scripts/run_demo.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import RestaurantAgent, TurnResult  # noqa: E402

CUSTOMER = "CUST_001"
log: list[str] = []
checks: list[tuple[str, str, bool]] = []      # (requirement, check, passed)


def out(text: str = "") -> None:
    print(text)
    log.append(text)


def check(requirement: str, description: str, passed: bool) -> None:
    checks.append((requirement, description, passed))
    out(f"- {'✅' if passed else '❌'} {description}")


def say(agent: RestaurantAgent, thread: str, text: str, customer: str = CUSTOMER) -> TurnResult:
    out(f"\n**[{thread}] Customer:** {text}\n")
    r = agent.chat(customer, thread, text)
    out("```text\n" + r.response.strip() + "\n```")
    out(f"Path: `{' -> '.join(r.trace)}`  ")
    out(f"Waiting for: `{r.waiting_for}` · order status: `{r.state.get('order_status')}`\n")
    return r


def memory_snapshot(agent: RestaurantAgent, title: str, customer: str = CUSTOMER) -> dict:
    prefs = agent.memory(customer).get_preferences()
    slim = {k: {"value": v["value"], "set_in_thread": v["source_thread"],
                "previous_values": [h["value"] for h in v.get("history", [])],
                "why_kept": v["why_kept"]} for k, v in prefs.items()}
    out(f"\n*Long-term memory ({title}):*\n```json\n{json.dumps(slim, indent=2)}\n```")
    return prefs


def heading(text: str) -> None:
    out(f"\n## {text}\n")


def main() -> None:
    agent = RestaurantAgent()
    out("# Project 1 demonstration: Smart Restaurant AI assistant\n")
    out(f"Run on {datetime.now():%Y-%m-%d %H:%M} with model `{os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')}`. "
        "Every thread is a separate conversation (its own thread state); long-term memory is "
        "shared across threads through the LangGraph store.")
    agent.set_memory_consent(CUSTOMER, True)
    out(f"\nCustomer `{CUSTOMER}` agreed to preference memory.")

    # ------------------------------------------------------------------ 1
    heading("Scenario 1 · Normal request, approved (thread_001)")
    r = say(agent, "thread_001", "I love Indian food and prefer medium spicy dishes. Can you recommend a dinner?")
    check("Tool", "Menu tool returned candidate dishes", any(t.startswith("menu_lookup") for t in r.trace))
    check("Tool", "Every candidate is Indian and at most medium spice",
          bool(r.state["candidates"]) and all(c["cuisine"] == "Indian" and c["spice_level"] in ("mild", "medium")
                                              for c in r.state["candidates"]))
    check("Approval", "Workflow paused for approval before ordering",
          r.waiting_for == "order_approval" and not agent.order_board.orders)
    r = say(agent, "thread_001", "y")
    check("Approval", "Approved order was submitted", r.state.get("order_status") == "submitted")
    prefs = memory_snapshot(agent, "after thread_001")
    check("Memory", "Two memory records stored (cuisine, spice level)",
          {k: v["value"] for k, v in prefs.items()} == {"cuisine": "Indian", "spice_level": "medium"})

    # ------------------------------------------------------------------ 2
    heading("Scenario 2 · Later request in a NEW thread uses memory (thread_002)")
    out("The customer gives no preferences in this message: they must come from memory.")
    r = say(agent, "thread_002", "What do you recommend today?")
    check("Memory", "New thread loaded the earlier records",
          r.state.get("memory_prefs") == {"cuisine": "Indian", "spice_level": "medium"})
    check("Memory", "Recommendations follow the remembered preferences",
          bool(r.state["candidates"]) and all(c["cuisine"] == "Indian" for c in r.state["candidates"]))
    t1 = agent.graph.get_state(agent._config(CUSTOMER, "thread_001")).values["messages"]
    t2 = agent.graph.get_state(agent._config(CUSTOMER, "thread_002")).values["messages"]
    out(f"\nThread state is separate: thread_001 holds {len(t1)} messages, thread_002 holds {len(t2)}.")
    check("State", "thread_002 does not contain thread_001's conversation",
          all("medium spicy" not in m["content"] for m in t2))

    # ------------------------------------------------------------------ 3a
    heading("Scenario 3a · Rejected approval (thread_002 continued)")
    before = len(agent.order_board.orders)
    r = say(agent, "thread_002", "n")
    check("Approval", "Rejected order was NOT submitted",
          r.state.get("order_status") == "rejected" and len(agent.order_board.orders) == before)
    out(f"Orders on the kitchen board before: {before}, after: {len(agent.order_board.orders)}.")

    # ------------------------------------------------------------------ correction
    heading("Memory correction (thread_003) and its use in a new thread (thread_004)")
    say(agent, "thread_003", "I actually prefer mild food now.")
    prefs = memory_snapshot(agent, "after correction")
    spice = prefs.get("spice_level", {})
    check("Memory", "Spice level corrected from medium to mild, old value kept in history",
          spice.get("value") == "mild" and [h["value"] for h in spice.get("history", [])] == ["medium"])
    r = say(agent, "thread_004", "Suggest something for dinner please")
    check("Memory", "New thread uses the corrected value (all candidates mild)",
          bool(r.state["candidates"]) and {c["spice_level"] for c in r.state["candidates"]} == {"mild"})
    say(agent, "thread_004", "n")

    # ------------------------------------------------------------------ 3b
    heading("Scenario 3b · Changed condition: requested dish is sold out (thread_005)")
    r = say(agent, "thread_005", "I'd like Butter Chicken and 2 Mango Lassi")
    check("Routing", "Availability check routed to the alternative path",
          "check_availability[invalid]" in r.trace and any(t.startswith("find_alternatives") for t in r.trace))
    check("Approval", "Guest is asked before a replacement is added", r.waiting_for == "replacement")
    r = say(agent, "thread_005", "y")
    check("Routing", "Sold-out dish never reaches the order",
          "M002" not in [l["item_id"] for l in r.state.get("proposed_order", [])])
    say(agent, "thread_005", "y")

    heading("Changed condition during approval: dish sells out while the guest decides (thread_006)")
    say(agent, "thread_006", "I'll have the Gulab Jamun")
    agent.menu.set_available("D001", False)
    out("_The kitchen marks Gulab Jamun as sold out before the guest answers._")
    before = len(agent.order_board.orders)
    r = say(agent, "thread_006", "y")
    check("Routing", "Stock re-checked at submission; order blocked",
          r.state.get("order_status") == "cancelled" and len(agent.order_board.orders) == before)
    agent.menu.set_available("D001", True)

    # ------------------------------------------------------------------ privacy
    heading("Privacy · Risky information is never stored (thread_007)")
    say(agent, "thread_007", "I usually like Italian food. My card number is 4111 1111 1111 1111 "
                             "and my phone is 312-555-0199.")
    memory_snapshot(agent, "after thread_007")
    stored = json.dumps([i.value for i in agent.store.search(("customers",), limit=1000)])
    check("Memory", "No card number or phone number anywhere in long-term memory",
          "4111" not in stored and "555-0199" not in stored)

    heading("No consent · Preferences used for this visit only (CUST_002, thread_008)")
    agent.set_memory_consent("CUST_002", False)
    say(agent, "thread_008", "I prefer vegan food", customer="CUST_002")
    check("Memory", "Nothing stored for a customer without consent",
          agent.memory("CUST_002").get_preferences() == {})

    heading("Right to be forgotten (thread_009)")
    say(agent, "thread_009", "Please forget everything about me")
    check("Memory", "All preference records deleted and memory switched off",
          agent.memory(CUSTOMER).get_preferences() == {} and not agent.memory(CUSTOMER).has_consent())

    # ------------------------------------------------------------------ summary
    heading("Summary of checks")
    out("| Requirement | Check | Result |\n|---|---|---|")
    for req, desc, ok in checks:
        out(f"| {req} | {desc} | {'✅ pass' if ok else '❌ fail'} |")
    passed = sum(ok for _, _, ok in checks)
    out(f"\n**{passed} of {len(checks)} checks passed.**")

    path = ROOT / "docs" / "demo_output.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(log) + "\n", encoding="utf-8")
    print(f"\nEvidence log saved to {path.relative_to(ROOT)}")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
