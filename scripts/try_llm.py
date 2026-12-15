"""Calls the real DeepSeek model with sample messages. Run: python scripts/try_llm.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agents.llm import RestaurantLLM  # noqa: E402
from app.tools.menu_tool import MenuTool  # noqa: E402

menu = MenuTool()
llm = RestaurantLLM()

messages = [
    "I love Indian food and prefer medium spicy dishes. Can you recommend a dinner?",
    "What do you recommend today?",
    "I actually prefer mild food now.",
    "I'd like Butter Chicken and 2 Mango Lassi",
    "Please forget everything about me",
]

print("=== 1. Understanding customer messages ===")
for text in messages:
    u = llm.understand(text, menu, {})
    print(f"\n> {text}")
    print(f"  intent:      {u.intent}")
    print(f"  preferences: {u.preference_updates.model_dump(exclude_none=True)}")
    print(f"  filters:     {u.request_filters.model_dump(exclude_none=True, exclude_defaults=True)}")
    print(f"  dishes:      {[(i.name, i.quantity) for i in u.requested_items]}")

print("\n=== 2. Recommendation from menu-tool candidates ===")
candidates = [i.to_dict() for i in menu.search(cuisine="Indian", max_spice="medium")]
rec = llm.recommend(messages[0], menu, candidates, {"cuisine": "Indian", "spice_level": "medium"}, [], [])
valid_ids = {c["id"] for c in candidates}
print("recommended:", rec.recommended_ids, "| all from candidates:", set(rec.recommended_ids) <= valid_ids)
print("proposed:   ", [(l.item_id, l.quantity) for l in rec.proposed_order])
print("message:    ", rec.message)
