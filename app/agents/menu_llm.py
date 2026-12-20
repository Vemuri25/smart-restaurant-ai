"""LLM layer of the Menu agent: turns the manager's free-text note into draft specials.

The model only structures what the manager wrote. Missing prices, portions and diet
stay empty (null); code then validates the draft and asks the manager for anything
missing. Nothing is published without the manager's approval.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.agents.llm import Category, RestaurantLLM, Spice, _Lenient
from app.agents.prompts import MENU_AGENT_SYSTEM, fill
from app.tools.menu_tool import MenuTool

Window = Literal["today", "tonight", "lunch", "weekend", "until_withdrawn"]


class SpecialDraft(_Lenient):
    name: str
    price: Optional[float] = None
    portions: Optional[int] = Field(default=None, ge=1, le=1000)
    unlimited_portions: bool = False
    vegetarian: Optional[bool] = None
    vegan: Optional[bool] = None
    spice_level: Optional[Spice] = None
    spice_adjustable: Optional[bool] = None
    category: Category = "main_course"
    cuisine: Optional[str] = None
    description: Optional[str] = None


class ManagerRequest(BaseModel):
    action: Literal["add", "correct", "withdraw", "other"]
    window: Optional[Window] = None
    target: Optional[str] = None
    specials: list[SpecialDraft] = Field(default_factory=list)


class MenuAgentLLM(RestaurantLLM):
    """Same DeepSeek model, different role and prompt: the restaurant's Menu agent."""

    def read_note(self, note: str, menu: MenuTool, current_specials: list[str]) -> ManagerRequest:
        regular = [i.name for i in menu.all_items() if not i.special]
        system = fill(MENU_AGENT_SYSTEM, restaurant=menu.restaurant,
                      current_specials=", ".join(current_specials) or "none",
                      dish_names=", ".join(regular))
        return self._ask(system, note, ManagerRequest)
