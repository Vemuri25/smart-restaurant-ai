"""Management console: a manager or team head talks to the Menu agent (guests never see it).

    python -m app.manager                    # restaurant.db + staff.db, shared with the guest screen
    python -m app.manager --memory-only      # specials not saved (staff logins still are)

Sign in with your staff account first (see app/staff.py). Signing in starts your shift;
leaving asks whether to log out (end the shift). Only a manager or team head may change
the menu; anyone else is told so, and the attempt is recorded.

Type a note in plain words, for example:
    Weekend specials: Mutton Keema 18.99 medium, 20 portions; Goan Fish Curry 21.50 hot
    Mutton Keema is 17.99 now
    Take the Goan Fish Curry off
The Menu agent drafts the specials, asks for anything missing (price, portions, veg or
not, spice), shows a preview and publishes only after you answer y.

Commands:  /specials   /history NAME_OR_ID   /board (what guests see)
           /clock 2026-12-26 19:00   /clock now   /peek GUEST_ID
           /pay today | week | YYYY-MM-DD YYYY-MM-DD   (manager only)
           exit
"""

from __future__ import annotations

import argparse

from app.access import AccessDenied, Principal, ScopedStore
from app.clock import FORMAT
from app.manager_agent import ManagerAgent
from app.memory import MemoryManager
from app.presenters import format_specials
from app.staff import (DEFAULT_STAFF_DB, MAX_FAILED, LoginError, NotAllowed, StaffDB,
                       format_pay, period, sign_in)
from app.storage import DEFAULT_DB_PATH


def end_of_visit(staff_db: StaffDB, session) -> None:
    """Leaving the console: log out (end the shift) or stay on shift."""
    if input("End your shift and log out? (y/n) ").strip().lower().startswith("y"):
        worked = staff_db.logout(session)
        minutes = int(worked.total_seconds() // 60)
        print(f"👋 Logged out. Shift: {minutes // 60}h {minutes % 60:02d}m.")
    else:
        print("You are still on shift. Log out later with: python -m app.staff logout " + session.username)


def main() -> None:
    parser = argparse.ArgumentParser(description="Smart Restaurant AI: management console")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite file shared with the guest screen")
    parser.add_argument("--staff-db", default=str(DEFAULT_STAFF_DB), help="separate staff database")
    parser.add_argument("--memory-only", action="store_true", help="keep no specials after exit")
    args = parser.parse_args()

    staff_db = StaffDB(args.staff_db)
    if staff_db.count() == 0:
        print("No staff accounts yet. Create the first manager with:\n"
              "  python -m app.staff add USERNAME --role manager --name \"Full Name\" --rate 20")
        return
    print("🔐 Management sign-in")
    session = None
    for _ in range(MAX_FAILED):
        try:
            session = sign_in(staff_db)
            break
        except LoginError as exc:
            print(f"⛔ {exc}")
            if "locked" in str(exc) or "disabled" in str(exc):
                break
    if session is None:
        staff_db.close()
        return
    print(f"✅ Signed in as {session.full_name} ({session.role}). Your shift has started.")

    try:
        staff_db.require_menu_role(session)
    except NotAllowed as exc:
        print(f"⛔ {exc}")
        end_of_visit(staff_db, session)
        staff_db.close()
        return

    agent = ManagerAgent(session, db_path=None if args.memory_only else args.db)
    print("[memory: this session only]" if args.memory_only else f"[memory saved in {args.db}]")
    print("🧑‍🍳 Management console · Menu agent\n"
          "Type today's specials in plain words, or /specials, /history NAME, /board, /clock, /pay, exit.")
    thread = agent.new_session()

    while True:
        waiting = agent.pending(thread)
        hint = {"missing_info": "Answer: ", "manager_approval": "Type: y (publish)   or   n (discard)\nManager: "}
        try:
            text = input(f"\n{hint.get(waiting['type'], 'Manager: ') if waiting else 'Manager: '}").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        command, _, arg = text.partition(" ")

        if command.lower() in ("exit", "quit", "/quit", "/logout"):
            break
        elif command == "/specials":
            print(agent.specials_text())
        elif command == "/history":
            print(agent.history_text(arg))
        elif command == "/board":
            lines = format_specials(agent.menu)
            print("Guests see:" + ("".join("\n" + l for l in lines) if lines else " no specials right now."))
        elif command == "/clock":
            try:
                agent.clock.set(None if arg.strip() in ("", "now") else arg)
                print(f"[clock: {agent.clock.now():%a %Y-%m-%d %H:%M}"
                      f"{' (simulated)' if agent.clock.simulated else ''}]")
            except ValueError:
                print(f"Use the format {FORMAT.replace('%Y', 'YYYY').replace('%m', 'MM').replace('%d', 'DD').replace('%H', 'HH').replace('%M', 'MM')}, or 'now'.")
        elif command == "/pay":
            try:
                start, end = period(arg)
                print(format_pay(staff_db.pay_report(start, end, session), start, end))
            except (NotAllowed, ValueError) as exc:
                print(f"⛔ {exc}")
        elif command == "/peek":
            # Management can see the shared board, but not a guest's private memory.
            try:
                MemoryManager(ScopedStore(agent.store, Principal.manager()),
                              Principal.guest(arg).user_id, agent.menu.cuisines()).get_order_history()
            except (AccessDenied, ValueError) as exc:
                print(f"⛔ Access denied: {exc}")
        else:
            result = agent.send(thread, text)
            print(f"\nMenu agent: {result.response}")
    agent.close()
    end_of_visit(staff_db, session)
    staff_db.close()
    print("Management console closed.")


if __name__ == "__main__":
    main()
