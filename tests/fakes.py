"""A scripted stand-in for RestaurantLLM, so workflow tests are free and repeatable."""

from app.agents.llm import LLMError, Recommendation, Understanding


def understanding(intent, prefs=None, filters=None, items=None):
    return {"intent": intent, "preference_updates": prefs or {},
            "request_filters": filters or {}, "requested_items": items or []}


class FakeLLM:
    """understand() looks the message up in a script; recommend() picks the top candidates."""

    def __init__(self, script: dict, recommend_ids=None, fail=False):
        self.script = script
        self.recommend_ids = recommend_ids      # force specific ids (e.g. invented ones)
        self.fail = fail                        # simulate DeepSeek being down
        self.recommend_calls = []

    def understand(self, message, menu, saved_preferences):
        if self.fail:
            raise LLMError("simulated outage")
        return Understanding.model_validate(self.script[message])

    def recommend(self, message, menu, candidates, preferences, notes, rejected, max_dishes=3):
        if self.fail:
            raise LLMError("simulated outage")
        self.recommend_calls.append({"preferences": preferences, "notes": notes, "rejected": rejected})
        ids = self.recommend_ids or [c["id"] for c in candidates[:max_dishes]]
        return Recommendation(recommended_ids=ids,
                              proposed_order=[{"item_id": i, "quantity": 1} for i in ids],
                              message="Here are my picks for you.")
