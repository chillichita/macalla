"""Search results in the bot: where a video was found, notices, empty answers and the tag buttons."""

import pytest
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import CARD, OTHER, lines, patch_settings, run, video
from unit.test_bot_ux_b_base import BACK, NEXT, PREV, UNAVAILABLE, B, BApi, numbered
from unit.test_bot_ux_b_results import api_query

NOTHING = "Ничего не найдено. Попробуйте другое слово или пришлите ссылку."
EMPTY = "Пока пусто. Сначала пришлите ссылку на TikTok."
TRUNCATED = "Ищу по первым 10 словам запроса."
PARTIAL = "Все слова вместе не нашлись. Показываю видео, где есть часть из них."
STALE = "❗ Эти кнопки устарели. Напишите слово ещё раз."
TO_SEARCH = "◀ К поиску"
SUMMARY_START = "Начало резюме про свёклу"


class SApi(BApi):
    """Search answers with the match of each video and the extra fields; hits limits the videos found for a query."""

    def __init__(self, *videos, owner=ALLOWED):
        super().__init__(*videos, owner=owner)
        self.matches: dict[int, dict] = {}
        self.hits: dict[str, list[int]] = {}
        self.extra = {"partial": False, "truncated": False, "tags": []}
        # Each entry is (telegram_id, tag, offset, limit).
        self.tag_listed: list[tuple] = []

    async def search(self, tg, q, limit=10, offset=0):
        self.searched.append((tg, q, offset))
        await self._call("search", tg, q)
        ids = self.hits.get(q)
        page = self._page(tg, [v for i, v in self.videos.items() if ids is None or i in ids], limit, offset)
        for item in page["items"]:
            item["match"] = self.matches.get(item["id"], {"field": "title", "text": None})
        return {**page, **self.extra}

    async def list_videos(self, tg, limit=10, offset=0, status=None, tag=None):
        if tag is None:
            return await super().list_videos(tg, limit, offset, status)
        self.tag_listed.append((tg, tag, offset, limit))
        await self._call("list_videos", tg)
        found = [v for v in self.videos.values() if tag in v["ai_tags"] + v["user_tags"]]
        return self._page(tg, found, limit, offset)


class S(B):
    def __init__(self, *videos, uid=ALLOWED):
        super().__init__(*videos, uid=uid)
        self.api = SApi(*videos, owner=uid)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def only(name: str, count: int) -> str:
    return f"Только с тегом «{name}» ({count})"


def tags(*pairs) -> list[dict]:
    return [{"name": n, "count": c} for n, c in pairs]


def shown(w: S, on: int) -> list[str]:
    return lines(w.chat.msgs[on].text)


def first_line_of(ls: list[str], start: str) -> int:
    return next(i for i, line in enumerate(ls) if line.startswith(start))


def searched(w: S, q: str = "борщ") -> int:
    (m,) = w.say(q)
    return m.id


@pytest.mark.parametrize(
    "match,expected",
    [({"field": "title", "text": None}, "Найдено в названии"),
     ({"field": "author", "text": "Chef Anna"}, "Автор: Chef Anna"),
     ({"field": "tag", "text": "суп"}, "Тег: #суп"),
     ({"field": "summary", "text": "…варим борщ…"}, "В резюме: …варим борщ…"),
     ({"field": "note", "text": "купить свёклу"}, "В заметке: купить свёклу"),
     ({"field": "transcript", "text": "…режем лук…"}, "В тексте видео: …режем лук…")],
    ids=["title", "author", "tag", "summary", "note", "transcript"],
)
def test_search_results_say_where_each_video_was_found(match, expected):
    w = S(video())
    w.api.matches[4] = match

    m = searched(w)

    assert expected in shown(w, m)


def test_search_results_put_each_where_found_line_under_its_video():
    w = S(video(1), video(2))
    w.api.matches = {1: {"field": "tag", "text": "суп"}, 2: {"field": "note", "text": "дома"}}

    ls = shown(w, searched(w))

    order = [first_line_of(ls, x) for x in ("#1", "Тег: #суп", "#2", "В заметке: дома")]
    assert order == sorted(order)


@pytest.mark.parametrize("field", ["author", "summary", "note", "transcript"])
def test_search_results_escape_the_found_text(field):
    w = S(video())
    w.api.matches[4] = {"field": field, "text": "<b>& co"}

    m = searched(w)

    assert "&lt;b&gt;&amp; co" in w.chat.msgs[m].text


def test_search_command_results_say_where_the_video_was_found():
    w = S(video())
    w.api.matches[4] = {"field": "tag", "text": "суп"}

    m = w.show("search", "борщ")

    assert "Тег: #суп" in shown(w, m.id)


def test_search_results_replace_the_summary_start_with_the_where_found_line():
    w = S(video(ai_summary=SUMMARY_START))

    m = searched(w)

    assert "Найдено в названии" in shown(w, m) and SUMMARY_START not in w.text(m)


def test_archive_keeps_the_summary_start_and_has_no_where_found_line():
    w = S(video(ai_summary=SUMMARY_START))

    m = w.show("archive")

    assert SUMMARY_START in w.text(m.id) and "Найдено" not in w.text(m.id)


@pytest.mark.parametrize(
    "flags,present,absent",
    [({"truncated": True}, [TRUNCATED], [PARTIAL]),
     ({"partial": True}, [PARTIAL], [TRUNCATED]),
     ({"truncated": True, "partial": True}, [TRUNCATED, PARTIAL], []),
     ({}, [], [TRUNCATED, PARTIAL])],
    ids=["truncated", "partial", "both", "neither"],
)
def test_search_results_show_the_notices_above_the_list(flags, present, absent):
    w = S(video())
    w.api.extra.update(flags)

    ls = shown(w, searched(w))

    assert all(x in ls and ls.index(x) < first_line_of(ls, "#4") for x in present)
    assert not any(x in ls for x in absent)


def test_search_results_keep_the_notice_on_the_next_page():
    w = S(*numbered(7))
    w.api.extra["partial"] = True
    m = searched(w)

    w.tap(m, NEXT)

    assert PARTIAL in shown(w, m)


def test_search_results_of_an_api_without_the_new_fields_are_shown_without_extras():
    w = B(video())

    (m,) = w.say("борщ")

    assert w.rows(m.id) == [["#4"], ["Спросить архив"]]
    assert TRUNCATED not in w.text(m.id) and PARTIAL not in w.text(m.id)


def test_search_without_matches_in_a_filled_archive_suggests_a_word_or_a_link():
    w = S(video())
    w.api.hits["уха"] = []

    m = searched(w, "уха")

    assert w.text(m) == NOTHING and w.rows(m) == [["Спросить архив"]]


@pytest.mark.parametrize("way", ["text", "command"])
def test_search_in_an_empty_archive_says_it_is_empty(way):
    w = S()

    m = searched(w, "уха") if way == "text" else w.show("search", "уха").id

    assert w.text(m) == EMPTY and w.rows(m) == []


@pytest.mark.parametrize("way", ["text", "command"])
def test_tag_buttons_come_last_one_per_row(way):
    w = S(video(1), video(2))
    w.api.extra["tags"] = tags(("суп", 4), ("супчик", 2), ("суп дня", 1))

    m = searched(w, "суп") if way == "text" else w.show("search", "суп").id

    labels = [only("суп", 4), only("супчик", 2), only("суп дня", 1)]
    assert w.rows(m) == [["#1", "#2"], *[[x] for x in labels], ["Спросить архив"]]
    assert [(w.data(m, x).a, w.data(m, x).i) for x in labels] == [("st", 0), ("st", 1), ("st", 2)]


def test_tag_buttons_follow_the_open_button_numbers_and_paging():
    w = S(video(45), *numbered(6))
    w.api.hits["45"] = list(range(1, 7))
    w.api.extra["tags"] = tags(("суп", 7))

    m = searched(w, "45")

    assert w.rows(m) == [
        ["Открыть видео #45"], ["#1", "#2", "#3", "#4", "#5"], [NEXT], [only("суп", 7)],
    ]


def test_results_without_matching_tags_have_no_tag_buttons():
    w = S(video())

    m = searched(w)

    assert w.rows(m) == [["#4"], ["Спросить архив"]]


def test_tag_button_label_of_exactly_40_characters_is_not_cut():
    name = "я" * 19
    w = S(video())
    w.api.extra["tags"] = tags((name, 4))

    m = searched(w)

    assert len(only(name, 4)) == 40 and w.rows(m)[-2] == [only(name, 4)]


@pytest.mark.parametrize("name", ["я" * 20, "я" * 32])
def test_tag_button_label_of_a_long_tag_cuts_only_the_tag(name):
    w = S(video(user_tags=[name]))
    w.api.extra["tags"] = tags((name, 12345))

    m = searched(w)

    (label,) = w.rows(m)[-2]
    assert len(label) <= 40
    assert label.startswith("Только с тегом «я") and label.endswith("» (12345)")


def test_cut_tag_button_still_opens_the_list_of_the_full_tag():
    name = "я" * 32
    w = S(video(user_tags=[name]))
    w.api.extra["tags"] = tags((name, 1))
    m = searched(w)
    (label,) = w.rows(m)[-2]

    w.tap(m, label)

    assert w.api.tag_listed == [(ALLOWED, name, 0, 5)]
    assert shown(w, m)[0] == f"По тегу #{name}: 1"


def with_tag_buttons(n: int = 4, uid: int = ALLOWED) -> tuple[S, int]:
    w = S(*numbered(n), uid=uid)
    w.api.extra["tags"] = tags(("суп", n), ("борщ", n))
    return w, searched(w)


def test_tag_button_opens_the_tag_list_in_the_same_message():
    w, m = with_tag_buttons()

    result = w.tap(m, only("суп", 4))

    assert result.new == [] and shown(w, m)[0] == "По тегу #суп: 4"
    assert w.rows(m) == [["#1", "#2", "#3", "#4"], [TO_SEARCH]]
    assert w.data(m, TO_SEARCH).a == "sb"
    assert w.api.tag_listed == [(ALLOWED, "суп", 0, 5)]


def test_second_tag_button_opens_the_second_tag():
    w, m = with_tag_buttons()

    w.tap(m, only("борщ", 4))

    assert shown(w, m)[0] == "По тегу #борщ: 4" and w.api.tag_listed == [(ALLOWED, "борщ", 0, 5)]


def test_tag_list_escapes_the_tag_in_its_header():
    w = S(video(user_tags=["a<b"]))
    w.api.extra["tags"] = tags(("a<b", 1))
    m = searched(w)

    w.tap(m, only("a<b", 1))

    assert "a&lt;b" in w.chat.msgs[m].text and shown(w, m)[0] == "По тегу #a<b: 1"


def test_tag_list_is_paged_within_the_tag():
    w, m = with_tag_buttons(12)
    w.tap(m, only("суп", 12))
    first = w.rows(m)
    pressed = w.data(m, NEXT)

    w.tap(m, NEXT)

    assert first == [[f"#{i}" for i in range(1, 6)], [NEXT], [TO_SEARCH]]
    assert (pressed.a, pressed.v, pressed.i) == ("pg", 2, 5)
    assert w.rows(m) == [[f"#{i}" for i in range(6, 11)], [PREV, NEXT], [TO_SEARCH]]
    assert w.api.tag_listed[-1] == (ALLOWED, "суп", 5, 5)
    assert w.results_state() == {"q": "борщ", "offset": 0, "errors": False, "tag": "суп", "tag_offset": 5}


def test_back_to_search_restores_the_query_and_its_page():
    w, m = with_tag_buttons(12)
    w.tap(m, NEXT)
    w.tap(m, only("суп", 12))
    w.tap(m, NEXT)

    result = w.tap(m, TO_SEARCH)

    assert result.new == [] and shown(w, m)[0] == "По запросу «борщ»: 12"
    assert w.api.searched[-1] == (ALLOWED, "борщ", 5)
    assert w.rows(m)[-3:-1] == [[only("суп", 12)], [only("борщ", 12)]]
    assert w.results_state() == {"q": "борщ", "offset": 5, "errors": False}


def test_tag_button_works_again_after_going_back_to_search():
    w, m = with_tag_buttons()
    w.tap(m, only("суп", 4))
    w.tap(m, TO_SEARCH)

    w.tap(m, only("борщ", 4))

    assert shown(w, m)[0] == "По тегу #борщ: 4"


def test_way_back_from_a_card_returns_to_the_same_page_of_the_tag_list():
    w, m = with_tag_buttons(12)
    w.tap(m, only("суп", 12))
    w.tap(m, NEXT)
    w.tap(m, "#7")

    w.tap(m, BACK[0])

    assert shown(w, m)[0] == "По тегу #суп: 12" and w.rows(m)[-1] == [TO_SEARCH]
    assert w.api.tag_listed[-1] == (ALLOWED, "суп", 5, 5)


def test_way_back_from_a_card_returns_to_search_after_the_tag_list_was_left():
    w, m = with_tag_buttons()
    w.tap(m, only("суп", 4))
    w.tap(m, TO_SEARCH)
    w.tap(m, "#2")

    w.tap(m, BACK[0])

    assert shown(w, m)[0] == "По запросу «борщ»: 4"


def test_empty_tag_list_says_so_and_leads_back_to_search():
    w = S(video(user_tags=[], ai_tags=[]))
    w.api.extra["tags"] = tags(("суп", 4))
    m = searched(w)

    w.tap(m, only("суп", 4))

    assert shown(w, m) == ["По тегу #суп видео нет."] and w.rows(m) == [[TO_SEARCH]]


def test_tag_button_during_a_server_failure_toasts_and_keeps_the_results():
    w, m = with_tag_buttons()
    before = (w.chat.msgs[m].text, w.rows(m))
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    result = w.tap(m, only("суп", 4))

    assert result.toast == UNAVAILABLE and (w.chat.msgs[m].text, w.rows(m)) == before


def test_tag_button_with_lost_state_gives_only_a_toast():
    w = S(video())

    result = w.press("st", v=0, i=0)

    assert result.toast == STALE and result.new == []
    assert w.text(CARD) == "card" and w.api.calls == []


def test_tag_button_after_the_state_was_cleared_keeps_the_message():
    w, m = with_tag_buttons()
    before = (w.chat.msgs[m].text, w.rows(m))
    run(w.state.clear())

    result = w.tap(m, only("суп", 4))

    assert result.toast == STALE and w.api.tag_listed == []
    assert (w.chat.msgs[m].text, w.rows(m)) == before


def test_tag_button_with_an_unknown_number_gives_the_stale_toast():
    w, m = with_tag_buttons()

    result = w.press("st", v=0, i=9, on=m)

    assert result.toast == STALE and w.api.tag_listed == []


def test_tag_button_of_an_older_search_never_opens_a_tag_of_the_newer_one():
    w = S(video(1), video(2))
    w.api.extra["tags"] = tags(("суп", 2))
    old = searched(w, "суп")
    w.api.extra["tags"] = tags(("борщ", 2))
    searched(w, "борщ")

    result = w.tap(old, only("суп", 2))

    asked = [c[1] for c in w.api.tag_listed]
    assert asked == ["суп"] or (asked == [] and result.toast == STALE)


def test_tag_list_asks_only_for_the_current_users_videos():
    w, m = with_tag_buttons(7, uid=OTHER)
    w.tap(m, only("суп", 7))
    w.tap(m, NEXT)

    w.tap(m, TO_SEARCH)

    assert w.api.tag_listed and {c[1] for c in w.api.calls} == {OTHER}


@pytest.mark.parametrize(
    "kw,expected",
    [({"tag": "суп"}, {"limit": "5", "tag": "суп"}),
     ({"tag": "c# & co", "offset": 10}, {"limit": "5", "offset": "10", "tag": "c# & co"}),
     ({"tag": None}, {"limit": "5"})],
    ids=["tag", "tag_and_offset", "none"],
)
def test_api_client_list_videos_sends_the_tag_only_when_set(kw, expected):
    assert api_query(**kw) == {**expected, "_tg": "321"}
