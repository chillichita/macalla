"""A tag button that lags behind the stored page, lost tag lists and an emptied tag page."""

import pytest

from unit.test_bot_tags_screen import (
    TO_TAGS,
    asked_tags,
    many,
    opened,
    screen_text,
    soups,
)
from unit.test_bot_ux_a_base import patch_settings, run
from unit.test_bot_ux_b_base import NEXT


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def stored_view(w, on: int) -> dict:
    async def read():
        return next(iter((await w.state.get_data())["lists"].values()))

    return run(read())


def test_tag_button_of_a_page_that_is_still_on_screen_reopens_that_page_instead_of_another_tag():
    w, m = opened(tags=many(23))
    old = w.data(m, "#t01 (99)")
    # The next page is stored before the message is edited, so a press can still carry the old keyboard.
    w.tap(m, NEXT)

    w.press(old.a, old.v, old.i, on=m)

    assert asked_tags(w) == [] and w.chat.msgs[m].text == screen_text(23, 1, 10)


def test_tag_button_carries_the_offset_of_its_page():
    w, m = opened(tags=many(23))
    w.tap(m, NEXT)

    assert w.data(m, "#t11 (89)").v == 10


def test_paging_a_tag_video_list_after_the_state_was_lost_reopens_the_tags():
    w, m = opened(*soups(7), tags=[("суп", 7)])
    w.tap(m, "#суп (7)")
    run(w.state.clear())

    result = w.tap(m, NEXT)

    assert result.toast is None and w.chat.msgs[m].text.startswith("<b>Теги: 1</b>")


def test_paging_a_tag_video_list_whose_stored_view_lost_the_tag_reopens_the_tags():
    w, m = opened(*soups(7), tags=[("суп", 7)])
    w.tap(m, "#суп (7)")

    async def forget_the_tag():
        data = await w.state.get_data()
        lists = {k: {x: y for x, y in view.items() if x != "tag"} for k, view in data["lists"].items()}
        await w.state.update_data(lists=lists)

    run(forget_the_tag())

    w.tap(m, NEXT)

    assert w.chat.msgs[m].text.startswith("<b>Теги: 1</b>")


def test_back_to_an_emptied_tag_page_shows_the_first_page():
    w, m = opened(*soups(1), tags=[*many(10), ("суп", 1)])
    w.tap(m, NEXT)
    w.tap(m, "#суп (1)")
    del w.api.tags[10:]

    w.tap(m, TO_TAGS)

    assert w.chat.msgs[m].text == screen_text(10, 1, 10)


def test_back_to_tags_of_a_message_no_longer_remembered_opens_the_first_page():
    w, m = opened(*soups(1), tags=[*many(10), ("суп", 1)])
    w.tap(m, NEXT)
    w.tap(m, "#суп (1)")

    async def forget_this_message():
        # The global last list still names the second tag page, as another message's list would.
        await w.state.update_data(lists={})

    run(forget_this_message())

    w.tap(m, TO_TAGS)

    assert w.chat.msgs[m].text == screen_text(11, 1, 10)
