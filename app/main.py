"""Interactive terminal version of the table QR experience.

    python -m app.main --customer CUST_001 --table 12          # memory saved in data/restaurant.db
    python -m app.main --customer CUST_001 --memory-only       # nothing saved after you exit

Buttons (they change with the moment):
  before ordering:  1 Menu · 2 Call waiter · 3 My previous orders (returning guests)
  after ordering:   1 Order more · 2 Call waiter · 3 My previous orders · 4 I'm done, bill please · 5 That's all for now
  placing an order: type y or n, then l / m / h for the spice of each adjustable dish
  paying the bill:  type online or cash
Commands:  /new (new visit, memory kept)  /memory  /consent on|off  /soldout ID  /restock ID  /trace
           /peek GUEST_ID  (try to read another guest's orders: shows the access check)
Leave with: exit, quit or /quit
"""

from __future__ import annotations

import argparse
import json
import uuid

from app.access import AccessDenied, Principal
from app.agent import RestaurantAgent, TurnResult
from app.presenters import ALL_SET, format_previous_orders, shortcuts
from app.tools.menu_tool import SPICE_KEYS, SPICE_WORD, parse_spice
from app.workflows.nodes import APPROVE
from app.storage import DEFAULT_DB_PATH


def new_thread() -> str:
    return "visit-" + uuid.uuid4().hex[:6]


def ask_stars(prompt: str) -> int | None:
    while True:
        raw = input(prompt).strip()
        if raw == "":
            return None
        if raw.isdigit() and 1 <= int(raw) <= 5:
            return int(raw)
        print("   Please type a number from 1 to 5, or press Enter to skip.")


def feedback_form(agent: RestaurantAgent, customer: str, thread: str, pending: dict) -> TurnResult:
    """Stars for each dish, then one comment and an optional photo at the end."""
    print(f"\n⭐ {pending['message']}")
    if input("Rate your meal now? (y/n) ").strip().lower().startswith("n"):
        return agent.skip_feedback(customer, thread)
    dishes = {}
    for dish in pending["dishes"]:
        stars = ask_stars(f"  {dish['name']}: stars 1-5 (Enter to skip): ")
        if stars is not None:
            dishes[dish["id"]] = {"stars": stars}
    overall_stars = ask_stars("  Overall experience: stars 1-5 (Enter to skip): ")
    comment = input("  Any comments about your meal? (optional): ").strip()
    loved = [d for d, r in dishes.items() if r["stars"] >= 4]
    if loved:
        photo = input("  Took a photo of a dish you loved? Type the file name (Enter to skip): ").strip()
        if photo:
            best = max(loved, key=lambda d: dishes[d]["stars"])
            dishes[best]["photo"] = photo
    overall = {"stars": overall_stars, "comment": comment} if overall_stars else None
    if not dishes and not overall:
        return agent.skip_feedback(customer, thread)
    return agent.submit_feedback(customer, thread, dishes, overall)


def spice_form(options: list[dict]) -> dict[str, str]:
    """After a "y": ask l / m / h for each dish the kitchen can adjust. Enter keeps the default."""
    print("\n🌶️  How spicy would you like it?  l = low   m = medium   h = hot   (Enter = keep)")
    choices = {}
    for o in options:
        key = next(k for k, v in SPICE_KEYS.items() if v == o["default"])
        while True:
            raw = input(f"  {o['name']}: l/m/h (Enter = {key}, {SPICE_WORD[o['default']]}, {o['why']}): ").strip()
            if raw == "" or parse_spice(raw):
                break
            print("   Please type l, m or h, or press Enter.")
        if raw:
            choices[o["item_id"]] = raw
    return choices


def show_history(agent: RestaurantAgent, customer: str) -> None:
    """[3] My previous orders: newest first, five at a time."""
    offset = 0
    while True:
        page, total = agent.previous_orders(customer, offset=offset)
        print("\n" + format_previous_orders(page, total, offset))
        if offset + len(page) >= total or input("> ").strip().lower() != "m":
            return
        offset += len(page)


def show(result: TurnResult) -> None:
    print(f"\nAssistant: {result.response}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smart Restaurant AI ordering assistant")
    parser.add_argument("--customer", default="CUST_001", help="guest profile id")
    parser.add_argument("--table", default="1")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite file for memory and orders")
    parser.add_argument("--memory-only", action="store_true", help="keep nothing after exit")
    args = parser.parse_args()

    agent = RestaurantAgent(db_path=None if args.memory_only else args.db)
    print("[memory: this session only]" if args.memory_only else f"[memory saved in {args.db}]")
    customer, thread, last = Principal.guest(args.customer).user_id, new_thread(), None

    if not agent.memory(customer).has_consent():
        consent = input("Save your orders and preferences for your next visit? (y/n) ")
        agent.set_memory_consent(customer, consent.strip().lower().startswith("y"))
    print("\n" + agent.welcome(customer, args.table))

    while True:
        try:
            has_orders = agent.has_unpaid_orders(customer, thread)
            waiting = agent.pending(customer, thread)
            waiting_for = waiting["type"] if waiting else None
            has_history = agent.previous_orders(customer, limit=1)[1] > 0
            text = input(f"\n{shortcuts(has_orders, waiting_for, has_history)}\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        command, _, arg = text.partition(" ")

        if command.lower() in ("/quit", "quit", "exit"):
            break
        elif command == "/new":
            thread = new_thread()
            print("\n[new visit started; long-term memory is kept]\n")
            print(agent.welcome(customer, args.table))
        elif command == "/memory":
            mm = agent.memory(customer)
            print(json.dumps({"consent": mm.has_consent(), "preferences": mm.get_preferences(),
                              "recent_orders": mm.get_recent_orders()}, indent=2))
        elif command == "/consent":
            agent.set_memory_consent(customer, arg.strip() == "on")
            print(f"[memory {'on' if arg.strip() == 'on' else 'off'}]")
        elif command in ("/soldout", "/restock"):
            agent.menu.set_available(arg.strip().upper(), command == "/restock")
            print(f"[{arg.strip().upper()} is now {'available' if command == '/restock' else 'sold out'}]")
        elif command == "/peek":
            try:
                page, total = agent.previous_orders(arg.strip(), requester=customer)
                print(format_previous_orders(page, total, 0))
            except (AccessDenied, ValueError) as exc:
                print(f"\n⛔ Access denied: {exc}")
        elif command == "/trace":
            print(" -> ".join(last.trace) if last else "[nothing yet]")
        elif waiting_for == "order_approval" and APPROVE.search(text) and waiting.get("spice_options"):
            # "y": ask the spice for each adjustable dish, then place the order
            choices = spice_form(waiting["spice_options"])
            last = agent.answer_approval(customer, thread,
                                         {"decision": "approve", "feedback": text, "spice": choices})
            show(last)
        elif waiting_for in ("order_approval", "replacement", "payment"):
            # a y/n or online/cash question is open: the answer goes straight to it
            last = agent.chat(customer, thread, text)
            show(last)
            if last.trace and last.trace[-1] in ("payment[cash]", "payment[online]"):
                print("\n[Visit complete. Type /new to start a new visit, or exit to leave.]")
        elif text == "1":
            last = agent.chat(customer, thread, "Browse menu", intent="browse_menu")
            show(last)
        elif text == "2":
            print("\n🛎  A waiter has been notified and is on the way to your table.")
        elif text == "3":
            if has_history:
                show_history(agent, customer)
            else:
                print("\nNo saved orders yet. Your orders appear here on your next visit.")
        elif text == "5" and has_orders:
            print("\n" + ALL_SET)
        else:
            if text == "4" and not has_orders:
                settled = bool(agent.session_orders(customer, thread))
                print("\nYour bill is already settled. Type /new for a new visit." if settled
                      else "\nYou haven't ordered anything yet. Press 1 to browse the menu.")
                continue
            if text == "4":
                last = agent.chat(customer, thread, "I'm done, bill please", intent="request_bill")
            else:
                last = agent.chat(customer, thread, text)
            if last.waiting_for == "feedback":
                last = feedback_form(agent, customer, thread, last.pending)
            show(last)
    agent.close()
    print("\nThank you for dining with us!")


if __name__ == "__main__":
    main()
