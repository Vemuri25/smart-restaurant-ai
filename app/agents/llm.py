"""The LLM layer: asks DeepSeek to understand messages and write recommendations.

Every answer from the model is parsed into a Pydantic schema. If the model
returns broken or invalid JSON, we ask once more with the error; if it fails
again, LLMError is raised and the workflow falls back to safe behaviour.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Literal, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.agents.prompts import RECOMMEND_SYSTEM, RECOMMEND_USER, UNDERSTAND_SYSTEM, fill
from app.tools.menu_tool import MenuTool

load_dotenv()

Spice = Literal["mild", "medium", "hot"]
Category = Literal["appetizers", "main_course", "breads", "beverages", "desserts"]


class LLMError(RuntimeError):
    """The model could not produce a valid answer."""


# --------------------------------------------------------------------- schemas
class _Lenient(BaseModel):
    """Lower-cases text values and turns "" into None before validation."""

    @field_validator("*", mode="before")
    @classmethod
    def _clean(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value.lower() if value.lower() in {
                "mild", "medium", "hot", "vegetarian", "vegan", "none"} else (value or None)
        return value


class PreferenceUpdates(_Lenient):
    cuisine: Optional[str] = None
    spice_level: Optional[Spice] = None
    dietary: Optional[Literal["vegetarian", "vegan", "none"]] = None


class RequestFilters(_Lenient):
    cuisine: Optional[str] = None
    spice_level: Optional[Spice] = None
    dietary: Optional[Literal["vegetarian", "vegan"]] = None
    categories: list[Category] = Field(default_factory=list)
    max_price: Optional[float] = None


class RequestedItem(BaseModel):
    name: str
    quantity: int = Field(default=1, ge=1, le=20)
    spice: Optional[Spice] = None        # only when the guest says how spicy THIS dish should be

    @field_validator("spice", mode="before")
    @classmethod
    def _spice_words(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().lower()
            return {"low": "mild", "": None, "none": None}.get(value, value)
        return value


class Understanding(BaseModel):
    intent: Literal["recommend", "order", "browse_menu", "request_bill",
                    "update_preferences", "forget", "other"]
    preference_updates: PreferenceUpdates = Field(default_factory=PreferenceUpdates)
    request_filters: RequestFilters = Field(default_factory=RequestFilters)
    requested_items: list[RequestedItem] = Field(default_factory=list)


class OrderLine(BaseModel):
    item_id: str
    quantity: int = Field(default=1, ge=1, le=20)


class Recommendation(BaseModel):
    recommended_ids: list[str]
    proposed_order: list[OrderLine] = Field(default_factory=list)
    message: str


# ------------------------------------------------------------------------ LLM
def default_chat_model():
    from langchain_deepseek import ChatDeepSeek

    if not os.getenv("DEEPSEEK_API_KEY"):
        raise LLMError("DEEPSEEK_API_KEY is not set. Add it to your .env file.")
    return ChatDeepSeek(model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
                        temperature=float(os.getenv("LLM_TEMPERATURE", "0.2")),
                        max_retries=2, timeout=60)


class RestaurantLLM:
    def __init__(self, chat_model=None):
        model = chat_model or default_chat_model()
        # JSON mode: DeepSeek must answer with a JSON object.
        self.chat = model.bind(response_format={"type": "json_object"})

    def _ask(self, system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        messages = [("system", system), ("human", user)]
        for attempt in (1, 2):
            reply = self.chat.invoke(messages)
            text = reply.content if isinstance(reply.content, str) else str(reply.content)
            try:
                return schema.model_validate(_extract_json(text))
            except (ValueError, ValidationError) as exc:
                if attempt == 2:
                    raise LLMError(f"Invalid {schema.__name__} from model: {exc}") from exc
                messages += [("ai", text),
                             ("human", f"That was not valid. Error: {exc}. Return only the corrected JSON object.")]
        raise LLMError("unreachable")

    def understand(self, message: str, menu: MenuTool, saved_preferences: dict) -> Understanding:
        system = fill(UNDERSTAND_SYSTEM,
                      cuisines=", ".join(menu.cuisines()),
                      dish_names=", ".join(i.name for i in menu.all_items()),
                      saved_preferences=json.dumps(saved_preferences) if saved_preferences else "none")
        return self._ask(system, message, Understanding)

    def recommend(self, message: str, menu: MenuTool, candidates: list[dict], preferences: dict,
                  notes: list[str], rejected: list[str], max_dishes: int = 3) -> Recommendation:
        slim = [{k: c[k] for k in ("id", "name", "category", "cuisine", "spice_level",
                                   "vegetarian", "rating", "description")} for c in candidates]
        system = fill(RECOMMEND_SYSTEM, restaurant=menu.restaurant, max_dishes=max_dishes)
        user = fill(RECOMMEND_USER, message=message,
                    preferences=json.dumps(preferences) if preferences else "none",
                    notes="; ".join(notes) or "none",
                    rejected=", ".join(rejected) or "none",
                    candidates=json.dumps(slim, indent=1))
        return self._ask(system, user, Recommendation)


def _extract_json(text: str) -> dict:
    """Parse a JSON object, tolerating ```json fences around it."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data
