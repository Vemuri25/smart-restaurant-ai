"""Tests for the LLM layer, using a fake chat model (no API calls, no cost)."""

import json

import pytest
from langchain_core.messages import AIMessage

from app.agents.llm import LLMError, RestaurantLLM, Understanding, _extract_json
from app.tools.menu_tool import MenuTool


class FakeChat:
    """Stands in for ChatDeepSeek: returns prepared replies and records prompts."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.bound = {}

    def bind(self, **kwargs):
        self.bound = kwargs
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.replies.pop(0))


GOOD_UNDERSTANDING = json.dumps({
    "intent": "recommend",
    "preference_updates": {"cuisine": "Indian", "spice_level": "Medium", "dietary": None},
    "request_filters": {"cuisine": "Indian", "spice_level": None, "dietary": None,
                        "categories": [], "max_price": None},
    "requested_items": [],
})


@pytest.fixture
def menu():
    return MenuTool()


def test_understand_parses_valid_json(menu):
    fake = FakeChat(GOOD_UNDERSTANDING)
    result = RestaurantLLM(fake).understand("I love medium spicy Indian food, recommend dinner", menu, {})
    assert isinstance(result, Understanding)
    assert result.intent == "recommend"
    assert result.preference_updates.spice_level == "medium"      # "Medium" was normalised
    assert fake.bound == {"response_format": {"type": "json_object"}}


def test_prompt_contains_menu_and_saved_preferences(menu):
    fake = FakeChat(GOOD_UNDERSTANDING)
    RestaurantLLM(fake).understand("hi", menu, {"spice_level": "mild"})
    system_prompt = fake.calls[0][0][1]
    assert "Chicken Biryani" in system_prompt and "Italian" in system_prompt
    assert '"spice_level": "mild"' in system_prompt


def test_invalid_answer_is_retried_once(menu):
    fake = FakeChat('{"intent": "dance"}', GOOD_UNDERSTANDING)
    result = RestaurantLLM(fake).understand("recommend something", menu, {})
    assert result.intent == "recommend"
    assert len(fake.calls) == 2
    assert "not valid" in fake.calls[1][-1][1]                     # error was sent back


def test_two_bad_answers_raise_llm_error(menu):
    fake = FakeChat("not json at all", "still not json")
    with pytest.raises(LLMError):
        RestaurantLLM(fake).understand("recommend something", menu, {})


def test_recommend_parses_and_sends_only_candidates(menu):
    candidates = [i.to_dict() for i in menu.search(cuisine="Indian", max_spice="medium")[:4]]
    reply = json.dumps({"recommended_ids": ["M001"], "proposed_order": [{"item_id": "M001", "quantity": 1}],
                        "message": "Try the Chicken Biryani."})
    fake = FakeChat(reply)
    result = RestaurantLLM(fake).recommend("recommend", menu, candidates, {"cuisine": "Indian"}, [], [])
    assert result.recommended_ids == ["M001"]
    user_prompt = fake.calls[0][1][1]
    assert "Chicken Biryani" in user_prompt and "Kung Pao" not in user_prompt
    assert "price" not in user_prompt                               # prices are never sent to the LLM


def test_extract_json_handles_code_fences():
    assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        _extract_json("[1, 2]")
