"""Simulates an evening of customer feedback. Run: python scripts/try_feedback.py"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langgraph.store.memory import InMemoryStore  # noqa: E402

from app.tools.feedback_tool import FeedbackTool  # noqa: E402
from app.tools.menu_tool import MenuTool  # noqa: E402

random.seed(7)
menu = MenuTool()
fb = FeedbackTool(InMemoryStore(), menu)


def show_top(title):
    print(f"\n{title}")
    for i, d in enumerate(fb.top_dishes(5), 1):
        print(f"  {i}. {d['name']:<24} {d['rating']:.2f} stars  ({d['reviews']} reviews)")


show_top("Welcome screen BEFORE tonight's feedback:")

# 25 tables tonight: Hakka Noodles delights people, Chicken Biryani comes out too salty.
for n in range(25):
    order_id = f"ORD-{n:03d}"
    fb.register_order(order_id, f"CUST_{n:03d}", ["M010", "M001"])
    if n % 5 == 4:
        fb.skip(order_id)                     # some guests skip feedback
        continue
    fb.submit(order_id,
              {"M010": {"stars": 4 if n % 10 == 0 else 5, "photo": "noodles.jpg" if n % 3 == 0 else None},
               "M001": {"stars": random.choice([2, 2, 3, 1]), "comment": "Too salty tonight"}},
              overall={"stars": random.choice([4, 4, 5, 3])})

show_top("Welcome screen AFTER tonight's feedback:")

print("\nKitchen alert: dishes needing attention")
for d in fb.dishes_needing_attention():
    print(f"  {d['name']}: new average {d['new_average']} from {d['new_reviews']} reviews; "
          f"comments: {d['recent_comments'][:1]}")

print("\nManager summary:", fb.experience_summary())
