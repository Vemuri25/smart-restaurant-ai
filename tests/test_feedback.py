"""Tests for the feedback tool."""

import json

import pytest
from langgraph.store.memory import InMemoryStore

from app.tools.feedback_tool import FeedbackError, FeedbackTool, PRIOR_WEIGHT
from app.tools.menu_tool import MenuTool


@pytest.fixture
def menu():
    return MenuTool()


@pytest.fixture
def fb(menu):
    tool = FeedbackTool(InMemoryStore(), menu)
    tool.register_order("ORD-1", "CUST_001", ["M001", "A001", "B001"])
    return tool


def test_only_ordered_dishes_are_rateable(fb):
    assert [d["id"] for d in fb.rateable_dishes("ORD-1")] == ["A001", "B001", "M001"]
    with pytest.raises(FeedbackError, match="not part of order"):
        fb.submit("ORD-1", {"M004": {"stars": 5}})


def test_unknown_order_is_rejected(fb):
    with pytest.raises(FeedbackError, match="Unknown order"):
        fb.submit("ORD-404", {"M001": {"stars": 5}})


@pytest.mark.parametrize("stars", [0, 6, 4.5, "5", None, True])
def test_stars_must_be_whole_number_1_to_5(fb, stars):
    with pytest.raises(FeedbackError, match="stars"):
        fb.submit("ORD-1", {"M001": {"stars": stars}})


def test_one_feedback_per_order(fb):
    fb.submit("ORD-1", {"M001": {"stars": 5}})
    with pytest.raises(FeedbackError, match="already submitted"):
        fb.submit("ORD-1", {"M001": {"stars": 1}})


def test_low_ratings_are_accepted_too(fb):
    result = fb.submit("ORD-1", {"M001": {"stars": 1, "comment": "Too salty"}})
    assert result["dishes_rated"] == 1
    assert fb.dish_reviews("M001")[0]["comment"] == "Too salty"


def test_one_review_moves_score_only_a_little(fb, menu):
    base = menu.get_item("A001").rating                                # 4.7
    fb.submit("ORD-1", {"A001": {"stars": 1}})
    expected = round((PRIOR_WEIGHT * base + 1) / (PRIOR_WEIGHT + 1), 2)
    assert fb.dish_score("A001")["score"] == expected
    assert menu.get_item("A001").rating == expected                    # live rating updated
    assert menu.get_item("A001").review_count == 213


def test_feedback_changes_the_top_dishes(menu):
    fb = FeedbackTool(InMemoryStore(), menu)
    assert fb.top_dishes(1)[0]["name"] != "Vegetable Hakka Noodles"     # rated 4.2 in menu.json
    for n in range(30):
        fb.register_order(f"ORD-{n}", "C", ["M010"])
        fb.submit(f"ORD-{n}", {"M010": {"stars": 5}})
    assert fb.top_dishes(1)[0]["name"] == "Vegetable Hakka Noodles"
    assert menu.search(categories=["main_course"])[0].id == "M010"      # recommendations follow


def test_top_dishes_hide_sold_out_and_filter_by_category(fb, menu):
    names = [d["name"] for d in fb.top_dishes(10)]
    assert "Butter Chicken" not in names
    assert all(d["category"] == "desserts" for d in fb.top_dishes(3, category="desserts"))


def test_overall_rating_and_photo_are_stored(fb):
    fb.submit("ORD-1", {"M001": {"stars": 5, "photo": "biryani.jpg"}}, overall={"stars": 4, "comment": "Lovely"})
    assert fb.dish_score("M001")["photos"] == 1
    assert fb.experience_summary()["overall_average"] == 4.0


def test_personal_details_in_comments_are_redacted(fb):
    fb.submit("ORD-1", {"M001": {"stars": 5, "comment": "Call me on 312-555-0199 or a@b.com"}})
    stored = json.dumps(fb.dish_reviews("M001"))
    assert "555-0199" not in stored and "a@b.com" not in stored and "[removed]" in stored


def test_skip_is_allowed_and_counted(fb):
    fb.register_order("ORD-2", "CUST_002", ["D001"])
    fb.skip("ORD-1")
    fb.submit("ORD-2", {"D001": {"stars": 4}})
    summary = fb.experience_summary()
    assert summary["feedback_skipped"] == 1 and summary["feedback_submitted"] == 1
    assert summary["response_rate"] == 0.5
    with pytest.raises(FeedbackError, match="already skipped"):
        fb.submit("ORD-1", {"M001": {"stars": 5}})


def test_dishes_with_bad_recent_reviews_are_flagged(menu):
    fb = FeedbackTool(InMemoryStore(), menu)
    for n in range(3):
        fb.register_order(f"ORD-{n}", "C", ["M001"])
        fb.submit(f"ORD-{n}", {"M001": {"stars": 2, "comment": "Too salty"}})
    flagged = fb.dishes_needing_attention()
    assert [f["dish_id"] for f in flagged] == ["M001"]
    assert flagged[0]["recent_comments"][-1] == "Too salty"
