"""Text screens shown to the customer: welcome, full menu and bill.

These are plain formatting functions (no LLM), shared by the workflow, the
terminal chat and later the web interface.
"""

from __future__ import annotations

from app.tools.feedback_tool import FeedbackTool
from app.tools.menu_tool import CATEGORIES, MenuTool

TITLES = {"appetizers": "APPETIZERS", "main_course": "MAIN COURSE",
          "beverages": "BEVERAGES", "desserts": "DESSERTS"}
CHILLI = {"mild": "🌶️", "medium": "🌶️🌶️", "hot": "🌶️🌶️🌶️"}

SHORTCUTS = "[1] Browse menu   [2] Top dishes   [3] Call waiter"
AFTER_ORDER_SHORTCUTS = ("[1] Order more   [2] Top dishes   [3] Call waiter\n"
                         "[4] I'm done, bill please   [5] That's all for now")
ALL_SET = ("👍 Enjoy your meal! Your food is on its way.\n"
           "Press [1] if you want to add something, [3] if you need help, "
           "or [4] when you are ready for the bill.")
PAYMENT_SHORTCUTS = "Type: online   or   cash"
APPROVAL_SHORTCUTS = "Type: y (place the order)   or   n (change it)"
REPLACEMENT_SHORTCUTS = "Type: y (yes, add it)   or   n (no thanks)"


def shortcuts(has_orders: bool, waiting_for: str | None = None) -> str:
    """Buttons depend on the moment: a question is waiting, before ordering, or after ordering."""
    if waiting_for == "order_approval":
        return APPROVAL_SHORTCUTS
    if waiting_for == "payment":
        return PAYMENT_SHORTCUTS
    if waiting_for == "replacement":
        return REPLACEMENT_SHORTCUTS
    return AFTER_ORDER_SHORTCUTS if has_orders else SHORTCUTS


def format_menu(menu: MenuTool, categories: list[str] | None = None, vegetarian_only: bool = False) -> str:
    lines = [f"📖 {menu.restaurant}: {'Menu' if categories else 'Full Menu'}"]
    for category in categories or CATEGORIES:
        items = [i for i in menu.all_items() if i.category == category
                 and (i.vegetarian or not vegetarian_only)]
        if not items:
            continue
        lines.append(f"\n{TITLES.get(category, category.upper())}")
        for i in items:
            diet = "vegan" if i.vegan else "veg" if i.vegetarian else ""
            right = f"⭐{i.rating:<4} ${i.price:>6.2f}" if i.available else "SOLD OUT"
            lines.append(f"  {i.name:<24} {CHILLI[i.spice_level]:<8} {diet:<6} {right}")
    lines.append("\nType a dish name to order, or ask me for a recommendation.")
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
    lines.append(format_top_dishes(feedback))
    lines += ["", SHORTCUTS, "Or just tell me what you feel like eating."]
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
