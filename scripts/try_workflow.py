"""Runs the full workflow with the real DeepSeek model. Run: python scripts/try_workflow.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent import RestaurantAgent  # noqa: E402

agent = RestaurantAgent()
CUSTOMER = "CUST_001"
agent.set_memory_consent(CUSTOMER, True)


def say(thread, text):
    print(f"\n[{thread}] Customer: {text}")
    r = agent.chat(CUSTOMER, thread, text)
    print(f"Assistant: {r.response}")
    print(f"  path: {' -> '.join(r.trace)}")
    return r


print("=== Scenario 1: normal request, approved ===")
say("thread_001", "I love Indian food and prefer medium spicy dishes. Can you recommend a dinner?")
say("thread_001", "yes, place it")
print("  memory now:", agent.memory(CUSTOMER).get_preference_values())

print("\n=== Scenario 2: new thread uses memory ===")
say("thread_002", "What do you recommend today?")

print("\n=== Scenario 3: rejection ===")
before = len(agent.order_board.orders)
say("thread_002", "No, I don't want that")
print(f"  orders before: {before}, after: {len(agent.order_board.orders)}")
