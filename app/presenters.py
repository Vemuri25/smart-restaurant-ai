"""Text screens shown to the customer: welcome, full menu and bill.

These are plain formatting functions (no LLM), shared by the workflow, the
terminal chat and later the web interface.
"""

from __future__ import annotations

from app.tools.feedback_tool import FeedbackTool
from app.tools.menu_tool import SPICE_WORD, MenuTool
from app.tools.specials_board import LOW_STOCK, WINDOW_TITLES

# Menu sections in the order guests read them: (title, category, vegetarian filter)
SECTIONS = [("APPETIZERS", "appetizers", None),
            ("VEG MAINS", "main_course", True),
            ("NON-VEG MAINS", "main_course", False),
            ("BREADS & NAANS", "breads", None),
            ("DRINKS & BEVERAGES", "beverages", None),
            ("DESSERTS & ICE CREAMS", "desserts", None)]
CHILLI = {"mild": "🌶️", "medium": "🌶️🌶️", "hot": "🌶️🌶️🌶️"}

SHORTCUTS = "[1] Menu   [2] Call waiter"
HISTORY_SHORTCUT = "   [3] My previous orders"
AFTER_ORDER_SHORTCUTS = ("[1] Order more   [2] Call waiter{history}\n"
                         "[4] I'm done, bill please   [5] That's all for now")
ALL_SET = ("👍 Enjoy your meal! Your food is on its way.\n"
           "Press [1] if you want to add something, [2] if you need help, "
           "or [4] when you are ready for the bill.")
PAYMENT_SHORTCUTS = "Type: online   or   cash"
APPROVAL_SHORTCUTS = "Type: y (place the order)   or   n (change it)"
REPLACEMENT_SHORTCUTS = "Type: y (yes, add it)   or   n (no thanks)"


def shortcuts(has_orders: bool, waiting_for: str | None = None, has_history: bool = False) -> str:
    """Buttons depend on the moment: a question is waiting, before ordering, or after ordering.
    [3] My previous orders only appears for returning guests who have saved orders."""
    if waiting_for == "order_approval":
        return APPROVAL_SHORTCUTS
    if waiting_for == "payment":
        return PAYMENT_SHORTCUTS
    if waiting_for == "replacement":
        return REPLACEMENT_SHORTCUTS
    history = HISTORY_SHORTCUT if has_history else ""
    return AFTER_ORDER_SHORTCUTS.format(history=history) if has_orders else SHORTCUTS + history


def format_specials(menu: MenuTool, vegetarian_only: bool = False) -> list[str]:
    """Specials the manager approved for now, grouped by window (weekend, tonight...). Empty if none."""
    board = menu.specials
    if board is None:
        return []
    lines: list[str] = []
    for window, title in WINDOW_TITLES.items():
        records = [r for r in board.on_menu() if r["window"] == window
                   and (r["vegetarian"] or not vegetarian_only)]
        if not records:
            continue
        lines.append(f"\n⭐ {title}")
        for r in records:
            item = menu.get_item(r["special_id"])
            left = board.portions_left(r)
            diet = "vegan" if item.vegan else "veg" if item.vegetarian else ""
            adjust = "l/m/h" if item.spice_adjustable else ""
            if not item.available:
                right = "SOLD OUT"
            else:
                right = f"${item.price:>6.2f}" + (f"  only {left} left" if left is not None and left <= LOW_STOCK else "")
            lines.append(f"  {item.name:<24} {CHILLI[item.spice_level]:<8} {diet:<6} {adjust:<6} {right}")
    return lines


def format_menu(menu: MenuTool, categories: list[str] | None = None, vegetarian_only: bool = False) -> str:
    lines = [f"📖 {menu.restaurant}: {'Menu' if categories else 'Full Menu'}"]
    if not categories:
        lines += format_specials(menu, vegetarian_only)      # specials always come first
    for title, category, veg in SECTIONS:
        if categories and category not in categories:
            continue
        items = [i for i in menu.all_items() if i.category == category and not i.special
                 and (veg is None or i.vegetarian == veg) and (i.vegetarian or not vegetarian_only)]
        if not items:
            continue
        lines.append(f"\n{title}")
        for i in items:
            diet = "vegan" if i.vegan else "veg" if i.vegetarian else ""
            adjust = "l/m/h" if i.spice_adjustable else ""
            stars = f"⭐{i.rating:<4}" if i.review_count else "NEW  "
            right = f"{stars} ${i.price:>6.2f}" if i.available else "SOLD OUT"
            chilli = CHILLI[i.spice_level] if category in ("appetizers", "main_course") else ""
            lines.append(f"  {i.name:<24} {chilli:<8} {diet:<6} {adjust:<6} {right}")
    lines.append("\nl/m/h = choose your spice for that dish: low, medium or hot (same price).")
    lines.append("Type a dish name to order, or ask me for a recommendation.")
    return "\n".join(lines)


def format_top_dishes(feedback: FeedbackTool, n: int = 5) -> str:
    lines = ["🔥 Top dishes tonight (from guest ratings)"]
    for rank, d in enumerate(feedback.top_dishes(n), 1):
        lines.append(f"  {rank}. {d['name']:<24} ⭐{d['rating']:.1f}  ({d['reviews']} reviews)")
    return "\n".join(lines)


def format_welcome(menu: MenuTool, feedback: FeedbackTool, table: str,
                   preferences: dict[str, str] | None = None) -> str:
    lines = [f"🍽️  Welcome to {menu.restaurant} · Table {table}", ""]
    if preferences:
        dietary = preferences.get("dietary")
        picks = menu.search(cuisine=preferences.get("cuisine"), max_spice=preferences.get("spice_level"),
                            vegetarian=dietary in ("vegetarian", "vegan"), vegan=dietary == "vegan")[:2]
        if picks:
            described = ", ".join(v for v in (preferences.get("spice_level"),
                                              preferences.get("cuisine")) if v)
            lines.append(f"Welcome back! Picked for you ({described}):")
            lines += [f"  • {p.name:<24} ⭐{p.rating:.1f}" for p in picks]
            lines.append("")
    specials = format_specials(menu)
    if specials:
        lines += [s.lstrip("\n") for s in specials] + [""]
    lines.append(format_top_dishes(feedback))
    lines += ["", SHORTCUTS, "Or just tell me what you feel like eating."]
    return "\n".join(lines)


def format_previous_orders(orders: list[dict], total: int, offset: int) -> str:
    if not orders:
        return "📜 You have no saved orders yet."
    lines = ["📜 Your previous orders (newest first)"]
    for o in orders:
        dishes = ", ".join(f"{l['name']}" + (f" ×{l['quantity']}" if l.get("quantity", 1) > 1 else "")
                           + (f" ({SPICE_WORD[l['spice']]})" if l.get("spice") else "")
                           for l in o.get("lines", []))
        amount = f"${o['total']:.2f}" if o.get("total") is not None else ""
        lines.append(f"  {o['created_at'][:10]}  {dishes:<58} {amount}")
    shown_to = offset + len(orders)
    more = "   [m] more" if shown_to < total else ""
    lines.append(f"  showing {offset + 1}-{shown_to} of {total}{more}   [b] back")
    return "\n".join(lines)


def format_bill(orders: list[dict]) -> str:
    lines, subtotal, tax = ["🧾 Your bill"], 0.0, 0.0
    for order in orders:
        bill = order["bill"]
        lines += [f"  {l['quantity']} x {l['name']:<24} ${l['line_total']:>7.2f}" for l in bill["lines"]]
        subtotal += bill["subtotal"]
        tax += bill["tax"]
    total = round(subtotal + tax, 2)
    lines += [f"  {'Subtotal':<28} ${subtotal:>7.2f}", f"  {'Tax':<28} ${tax:>7.2f}",
              f"  {'TOTAL':<28} ${total:>7.2f}", "",
              "How would you like to pay?  Type 'online' (card / QR) or 'cash' (a waiter comes to your table)."]
    return "\n".join(lines)
