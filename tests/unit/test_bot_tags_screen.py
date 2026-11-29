"""The tag screen (/tags), the video list of a tag opened from it and the way back to the tags."""

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from bot_support import ALLOWED, STRANGER, api_error

from unit.test_bot_search_results import S, SApi
from unit.test_bot_ux_a_base import (
    CARD,
    OTHER,
    buttons,
    lines,
    patch_settings,
    plain,
    run,
    video,
)
from unit.test_bot_ux_b_base import BACK, NEXT, PREV, UNAVAILABLE, numbered

SEARCHING = "⏳ Ищу…"
HINT = "Нажмите тег, чтобы увидеть видео."
NO_TAGS = "Тегов пока нет. Они появляются после обработки видео: пришлите ссылку на TikTok."
TO_TAGS = "◀ К тегам"
TO_SEARCH = "◀ К поиску"


class TApi(SApi):
    """Also answer the tag list, in the order the tags were given; they belong to the owner of the videos."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        self.tags_owner = owner
        self.tags: list[dict] = []
        # Each entry is (telegram_id, limit, offset).
        self.tags_listed: list[tuple] = []

    async def list_tags(self, telegram_id, limit=10, offset=0):
        self.tags_listed.append((telegram_id, limit, offset))
        await self._call("list_tags", telegram_id)
        found = self.tags if telegram_id == self.tags_owner else []
        return {"items": [dict(t) for t in found[offset : offset + limit]], "total": len(found)}


class T(S):
    def __init__(self, *videos, tags=(), uid=ALLOWED):
        super().__init__(*videos, uid=uid)
        self.api = TApi(*videos, owner=uid)
        self.api.tags = [{"name": n, "count": c} for n, c in tags]

    async def acommand(self, name, args=None):
        if name != "tags":
            return await super().acommand(name, args)
        from app.bot import commands, modes

        message, start = self.message("/tags"), len(self.chat.new)
        if await self.state.get_state() is not None:
            try:
                await modes.on_command_in_mode(message, self.bot, self.state)
            except SkipHandler:
                pass
        await commands.on_tags(message, self.api, self.bot, self.state)
        return self.chat.new[start:]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def many(n: int) -> list[tuple[str, int]]:
    return [(f"t{i:02}", 100 - i) for i in range(1, n + 1)]


def labels_of(pairs) -> list[str]:
    return [f"#{name} ({count})" for name, count in pairs]


def paired(items: list) -> list[list]:
    return [items[i : i + 2] for i in range(0, len(items), 2)]


def screen_text(total: int, first: int, last: int) -> str:
    return f"<b>Теги: {total}</b>\n{HINT}\n\nПоказано {first}–{last} из {total}"


def opened(*videos, tags=(("суп", 4),), uid=ALLOWED) -> tuple[T, int]:
    """Show the tag screen and return the world and the message that holds it."""
    w = T(*videos, tags=tags, uid=uid)
    return w, w.show("tags").id


def header(w: T, on: int) -> str:
    return lines(w.chat.msgs[on].text)[0]


def snapshot(w: T, on: int):
    return w.chat.msgs[on].text, w.rows(on)


def asked_tags(w: T) -> list[str]:
    return [c[1] for c in w.api.tag_listed]


def soups(n: int) -> list[dict]:
    return numbered(n, user_tags=["суп"], ai_tags=[])


# The tag screen


def test_tags_command_sends_the_searching_message_and_edits_it_into_the_screen():
    w = T(tags=many(23))

    new = w.command("tags")

    (m,) = new
    assert m.sent == SEARCHING
    assert m.text == screen_text(23, 1, 10)


def test_tag_screen_asks_for_the_first_ten_tags():
    w, _ = opened(tags=many(23))

    assert w.api.tags_listed == [(ALLOWED, 10, 0)]


def test_tag_screen_shows_ten_tags_two_per_row_in_the_api_order():
    pairs = many(23)

    w, m = opened(tags=pairs)

    assert w.rows(m) == [*paired(labels_of(pairs[:10])), [NEXT]]


def test_tag_screen_with_an_odd_number_of_tags_puts_the_last_one_alone():
    w, m = opened(tags=[("суп", 4), ("борщ", 2), ("паста", 1)])

    assert w.rows(m) == [["#суп (4)", "#борщ (2)"], ["#паста (1)"]]
    assert lines(w.chat.msgs[m].text)[:2] == ["Теги: 3", HINT]


def test_tag_screen_of_exactly_ten_tags_has_no_paging_row():
    pairs = many(10)

    w, m = opened(tags=pairs)

    assert w.rows(m) == paired(labels_of(pairs))


def test_tag_screen_of_eleven_tags_has_a_next_page_with_one_tag():
    pairs = many(11)
    w, m = opened(tags=pairs)

    w.tap(m, NEXT)

    assert w.rows(m) == [labels_of(pairs[10:]), [PREV]]


def test_tag_buttons_carry_the_open_code_and_their_number_on_the_page():
    pairs = many(12)
    w, m = opened(tags=pairs)

    sent = [(w.data(m, x).a, w.data(m, x).i) for x in labels_of(pairs[:10])]

    assert sent == [("to", i) for i in range(10)]


def test_tag_paging_buttons_carry_the_page_code_and_the_offset():
    w, m = opened(tags=many(23))
    first = w.data(m, NEXT)
    w.tap(m, NEXT)

    second = [(w.data(m, x).a, w.data(m, x).i) for x in (PREV, NEXT)]

    assert (first.a, first.i) == ("tl", 10)
    assert second == [("tl", 0), ("tl", 20)]


def test_next_tag_page_redraws_the_same_message():
    pairs = many(23)
    w, m = opened(tags=pairs)

    result = w.tap(m, NEXT)

    assert result.new == [] and w.chat.msgs[m].text == screen_text(23, 11, 20)
    assert w.rows(m) == [*paired(labels_of(pairs[10:20])), [PREV, NEXT]]
    assert w.api.tags_listed[-1] == (ALLOWED, 10, 10)


def test_last_tag_page_has_only_the_previous_button():
    pairs = many(23)
    w, m = opened(tags=pairs)
    w.tap(m, NEXT)

    w.tap(m, NEXT)

    assert w.chat.msgs[m].text == screen_text(23, 21, 23)
    assert w.rows(m) == [*paired(labels_of(pairs[20:])), [PREV]]


def test_previous_tag_page_returns_to_the_first_one():
    w, m = opened(tags=many(23))
    w.tap(m, NEXT)

    w.tap(m, PREV)

    assert w.chat.msgs[m].text == screen_text(23, 1, 10)


def test_tag_page_button_works_without_stored_state():
    w, m = opened(tags=many(23))
    run(w.state.clear())

    w.tap(m, NEXT)

    assert w.chat.msgs[m].text == screen_text(23, 11, 20)


def test_tag_button_label_of_exactly_20_characters_is_not_cut():
    name = "я" * 15

    w, m = opened(tags=[(name, 4)])

    assert len(f"#{name} (4)") == 20 and w.rows(m) == [[f"#{name} (4)"]]


@pytest.mark.parametrize("name,count", [("я" * 16, 4), ("я" * 32, 4), ("я" * 32, 12345)])
def test_tag_button_label_of_a_long_tag_cuts_the_name_and_keeps_the_count(name, count):
    w, m = opened(tags=[(name, count)])

    ((label,),) = w.rows(m)

    assert len(label) <= 20
    assert label.startswith("#я") and label.endswith(f" ({count})")


def test_tag_button_label_is_plain_text_without_html_escaping():
    w, m = opened(tags=[("a<b&c", 1)])

    assert w.rows(m) == [["#a<b&c (1)"]]


def test_tag_buttons_do_not_carry_tag_names_in_callback_data():
    names = ["zzsecret", "я" * 32]

    w, m = opened(tags=[(n, 1) for n in names])

    sent = [b.callback_data for b in buttons(w.chat.msgs[m].markup)]
    assert len(sent) == 2
    assert all(len(d.encode()) <= 64 and "zzsecret" not in d and "я" not in d for d in sent)


def test_tag_screen_without_tags_explains_what_to_do():
    w, m = opened(tags=[])

    assert plain(w.chat.msgs[m].text) == NO_TAGS and w.rows(m) == []


def test_tags_command_asks_only_for_the_current_users_tags():
    w, _ = opened(tags=many(3), uid=OTHER)

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


@pytest.mark.parametrize("who", [{"uid": STRANGER}, {"chat_type": "group"}], ids=["stranger", "group"])
def test_tags_command_from_a_foreign_user_or_group_is_silent(who):
    from app.bot import commands

    w = T(tags=many(3))
    message = w.message("/tags")
    message.from_user.id = message.chat.id = who.get("uid", ALLOWED)
    message.chat.type = who.get("chat_type", "private")

    run(commands.on_tags(message, w.api, w.bot, w.state))

    assert w.chat.new == [] and w.api.calls == []


@pytest.mark.parametrize("err", [api_error("api_unavailable", 0), api_error("internal_error", 500)], ids=["down", "500"])
def test_tags_command_during_a_server_failure_says_the_service_is_unavailable(err):
    w = T(tags=many(3))
    w.api.errors["list_tags"] = err

    new = w.command("tags")

    assert UNAVAILABLE in [plain(m.text) for m in new]


def test_tag_page_press_during_a_server_failure_toasts_and_keeps_the_screen():
    w, m = opened(tags=many(23))
    before = snapshot(w, m)
    w.api.errors["list_tags"] = api_error("api_unavailable", 0)

    result = w.tap(m, NEXT)

    assert result.toast == UNAVAILABLE and snapshot(w, m) == before


# The videos of a tag


def test_tag_button_opens_the_videos_of_the_tag_in_the_same_message():
    w, m = opened(*soups(4))

    result = w.tap(m, "#суп (4)")

    assert result.new == [] and header(w, m) == "По тегу #суп: 4"
    assert w.rows(m) == [["#1", "#2", "#3", "#4"], [TO_TAGS]]
    assert w.data(m, TO_TAGS).a == "tb"
    assert w.api.tag_listed == [(ALLOWED, "суп", 0, 5)]


def test_second_tag_button_opens_the_second_tag():
    w, m = opened(video(user_tags=["борщ"]), tags=[("суп", 4), ("борщ", 1)])

    w.tap(m, "#борщ (1)")

    assert header(w, m) == "По тегу #борщ: 1" and asked_tags(w) == ["борщ"]


def test_first_button_of_the_second_tag_page_opens_the_eleventh_tag():
    w, m = opened(video(user_tags=["t11"]), tags=many(23))
    w.tap(m, NEXT)

    w.tap(m, "#t11 (89)")

    assert header(w, m) == "По тегу #t11: 1" and asked_tags(w) == ["t11"]


def test_tag_button_opens_the_tag_it_shows_after_the_server_order_changed():
    w, m = opened(*soups(1), tags=[("суп", 4), ("борщ", 2)])
    w.api.tags.reverse()

    w.tap(m, "#суп (4)")

    assert asked_tags(w) == ["суп"]


def test_cut_tag_button_opens_the_full_tag_and_names_it_in_the_header():
    name = "я" * 32
    w, m = opened(video(user_tags=[name]), tags=[(name, 1)])
    ((label,),) = w.rows(m)

    w.tap(m, label)

    assert asked_tags(w) == [name] and header(w, m) == f"По тегу #{name}: 1"


def test_video_list_of_a_tag_escapes_the_tag_in_its_header():
    w, m = opened(video(user_tags=["a<b"]), tags=[("a<b", 1)])

    w.tap(m, "#a<b (1)")

    assert "a&lt;b" in w.chat.msgs[m].text and header(w, m) == "По тегу #a<b: 1"


def test_video_list_of_a_tag_is_paged_within_the_tag():
    w, m = opened(*soups(12), tags=[("суп", 12)])
    w.tap(m, "#суп (12)")
    first = w.rows(m)
    pressed = w.data(m, NEXT)

    w.tap(m, NEXT)

    assert first == [[f"#{i}" for i in range(1, 6)], [NEXT], [TO_TAGS]]
    assert (pressed.a, pressed.v, pressed.i) == ("pg", 2, 5)
    assert w.rows(m) == [[f"#{i}" for i in range(6, 11)], [PREV, NEXT], [TO_TAGS]]
    assert w.api.tag_listed[-1] == (ALLOWED, "суп", 5, 5)


def second_page_tag() -> tuple[T, int]:
    """Open the second video page of the eleventh tag, which is on the second tag page."""
    w, m = opened(*numbered(12, user_tags=["t11"], ai_tags=[]), tags=many(23))
    w.tap(m, NEXT)
    w.tap(m, "#t11 (89)")
    w.tap(m, NEXT)
    return w, m


def test_back_to_tags_returns_to_the_same_tag_page():
    w, m = second_page_tag()

    result = w.tap(m, TO_TAGS)

    assert result.new == [] and w.chat.msgs[m].text == screen_text(23, 11, 20)
    assert w.api.tags_listed[-1] == (ALLOWED, 10, 10)


def test_tag_button_works_again_after_going_back_to_the_tags():
    w, m = second_page_tag()
    w.tap(m, TO_TAGS)

    w.tap(m, "#t12 (88)")

    assert asked_tags(w)[-1] == "t12"


def test_way_back_from_a_card_returns_to_the_same_page_of_the_tag_videos():
    w, m = second_page_tag()
    w.tap(m, "#7")

    w.tap(m, BACK[0])

    assert header(w, m) == "По тегу #t11: 12" and w.rows(m)[-1] == [TO_TAGS]
    assert w.api.tag_listed[-1] == (ALLOWED, "t11", 5, 5)


def test_back_to_tags_after_a_card_still_returns_to_the_same_tag_page():
    w, m = second_page_tag()
    w.tap(m, "#7")
    w.tap(m, BACK[0])

    w.tap(m, TO_TAGS)

    assert w.chat.msgs[m].text == screen_text(23, 11, 20)


def test_tag_without_videos_says_so_and_leads_back_to_the_tags():
    w, m = opened(tags=[("суп", 4)])

    w.tap(m, "#суп (4)")

    assert lines(w.chat.msgs[m].text) == ["По тегу #суп видео нет."] and w.rows(m) == [[TO_TAGS]]


def test_back_to_tags_when_no_tags_are_left_shows_the_empty_screen():
    w, m = opened(*soups(1))
    w.tap(m, "#суп (4)")
    w.api.tags = []

    w.tap(m, TO_TAGS)

    assert plain(w.chat.msgs[m].text) == NO_TAGS and w.rows(m) == []


def test_videos_of_a_tag_opened_from_the_tags_after_a_search_lead_back_to_the_tags():
    w = T(*soups(2), tags=[("суп", 2)])
    w.say("видео")
    m = w.show("tags").id

    w.tap(m, "#суп (2)")

    assert w.rows(m)[-1] == [TO_TAGS]


def test_videos_of_a_tag_opened_from_a_search_after_the_tags_lead_back_to_the_search():
    w, m = opened(*soups(2), tags=[("суп", 2)])
    w.tap(m, "#суп (2)")
    w.api.extra["tags"] = [{"name": "суп", "count": 2}]
    (found,) = w.say("видео")

    w.tap(found.id, "Только с тегом «суп» (2)")

    assert w.rows(found.id)[-1] == [TO_SEARCH]


def test_tag_button_during_a_server_failure_toasts_and_keeps_the_tag_screen():
    w, m = opened(*soups(4))
    before = snapshot(w, m)
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    result = w.tap(m, "#суп (4)")

    assert result.toast == UNAVAILABLE and snapshot(w, m) == before


def test_back_to_tags_during_a_server_failure_toasts_and_keeps_the_videos():
    w, m = opened(*soups(4))
    w.tap(m, "#суп (4)")
    before = snapshot(w, m)
    w.api.errors["list_tags"] = api_error("api_unavailable", 0)

    result = w.tap(m, TO_TAGS)

    assert result.toast == UNAVAILABLE and snapshot(w, m) == before


def test_tag_flow_asks_only_for_the_current_users_data():
    w, m = opened(*soups(7), tags=[("суп", 7)], uid=OTHER)
    w.tap(m, "#суп (7)")
    w.tap(m, NEXT)
    w.tap(m, "#6")
    w.tap(m, BACK[0])

    w.tap(m, TO_TAGS)

    assert w.api.tag_listed and {c[1] for c in w.api.calls} == {OTHER}


# Lost state


def test_tag_button_after_the_state_was_lost_reopens_the_first_tag_page():
    w, m = opened(tags=many(23))
    w.tap(m, NEXT)
    run(w.state.clear())

    result = w.tap(m, "#t11 (89)")

    assert result.new == [] and w.chat.msgs[m].text == screen_text(23, 1, 10)
    assert w.api.tag_listed == []


def test_tag_button_of_a_message_from_before_a_restart_opens_the_tag_screen():
    w = T(tags=many(23))

    w.press("to", v=0, i=0)

    assert w.chat.msgs[CARD].text == screen_text(23, 1, 10) and w.api.tag_listed == []


def test_back_to_tags_after_the_state_was_lost_opens_the_first_tag_page():
    w, m = second_page_tag()
    run(w.state.clear())

    w.tap(m, TO_TAGS)

    assert w.chat.msgs[m].text == screen_text(23, 1, 10)


def test_tag_button_with_an_unknown_number_opens_no_tag():
    w, m = opened(*soups(1))

    w.press("to", v=0, i=9, on=m)

    assert w.api.tag_listed == [] and header(w, m) == "Теги: 1"


def test_tag_button_of_an_older_screen_never_opens_a_tag_of_the_newer_one():
    w, old = opened(video(1, user_tags=["суп", "борщ"]), tags=[("суп", 1)])
    w.api.tags = [{"name": "борщ", "count": 1}]
    w.show("tags")

    w.tap(old, "#суп (1)")

    reopened = asked_tags(w) == [] and header(w, old) == "Теги: 1"
    assert asked_tags(w) == ["суп"] or reopened
