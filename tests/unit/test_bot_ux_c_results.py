"""Number buttons under the results, the lines of failed videos and searching by a video number."""

import pytest
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import OTHER, lines, patch_settings, plain, video
from unit.test_bot_ux_b_base import (
    ALL,
    BACK,
    ERRORS,
    NEXT,
    PREV,
    UNAVAILABLE,
    B,
    failed,
    numbered,
)

OPEN = "Открыть видео #45"
NOTHING_FOUND = "Ничего не найдено. Попробуйте другое слово или пришлите ссылку."
WAYS = ["command", "mode"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def numbers(*ids) -> list[str]:
    return [f"#{i}" for i in ids]


def search(w: B, way: str, query: str):
    """Search with the command or through the Find screen and return the messages sent for the query."""
    if way == "command":
        return w.command("search", query)
    w.command("search")
    return w.say(query)


def target(**over) -> dict:
    return video(45, **{"title": "Борщ", **over})


def mention(i=7, title="рецепт #45") -> dict:
    return video(i, title=title)


def mentions(n) -> list[dict]:
    return [mention(i, f"рецепт #45 номер {i}") for i in range(1, n + 1)]


@pytest.mark.parametrize(
    "name,args,head,tail",
    [("archive", None, [ALL], []), ("errors", None, [ERRORS], []), ("search", "видео", [], [["Спросить архив"]])],
)
def test_results_buttons_are_one_row_of_numbers(name, args, head, tail):
    w = B(*numbered(3, status="error", error_reason="llm_error"))

    m = w.show(name, args)

    assert w.rows(m.id) == [*head, numbers(1, 2, 3), *tail]


def test_results_of_a_full_page_fit_five_numbers_in_one_row():
    w = B(*numbered(5))

    m = w.show("archive")

    assert w.rows(m.id) == [ALL, numbers(1, 2, 3, 4, 5)]


def test_results_pages_keep_filter_numbers_and_paging_rows_in_order():
    w = B(*numbered(12))
    m = w.show("archive")
    seen = [w.rows(m.id)]

    w.tap(m.id, NEXT)
    seen.append(w.rows(m.id))
    w.tap(m.id, NEXT)
    seen.append(w.rows(m.id))

    assert seen == [
        [ALL, numbers(1, 2, 3, 4, 5), [NEXT]],
        [ALL, numbers(6, 7, 8, 9, 10), [PREV, NEXT]],
        [ALL, numbers(11, 12), [PREV]],
    ]


@pytest.mark.parametrize("status", ["pending", "processing", "error", "done"])
def test_results_button_of_an_untitled_video_is_only_its_number(status):
    w = B(video(123456789, title=None, status=status, error_reason="llm_error" if status == "error" else None))

    m = w.show("archive")

    assert w.rows(m.id) == [ALL, ["#123456789"]]


def test_results_number_button_opens_that_video_in_the_same_message_with_the_way_back():
    w = B(*numbered(3))
    m = w.show("archive")
    pressed = w.data(m.id, "#2")

    result = w.tap(m.id, "#2")

    assert (pressed.a, pressed.v) == ("op", 2)
    assert result.new == [] and "видео 2" in w.text(m.id) and w.rows(m.id)[-1] == BACK
    assert w.api.names("get_video") == [("get_video", ALLOWED, 2)]


@pytest.mark.parametrize(
    "code,reason",
    [
        ("download_failed", "не удалось скачать видео"),
        ("too_long", "видео слишком длинное"),
        ("too_large", "файл видео слишком большой"),
        ("audio_failed", "не удалось извлечь звук"),
        ("transcribe_failed", "не удалось распознать речь"),
        ("transcribe_timeout", "распознавание речи заняло слишком много времени"),
        ("llm_error", "не удалось составить резюме"),
        ("queue_unavailable", "сервис обработки временно недоступен"),
        ("timeout", "обработка заняла слишком много времени"),
        ("internal_error", "внутренняя ошибка"),
        ("something_new", "неизвестная ошибка"),
    ],
)
def test_results_line_of_an_untitled_failed_video_is_number_and_short_reason(code, reason):
    w = B(video(41, title=None, author=None, status="error", error_reason=code))

    m = w.show("errors")

    assert f"#41 ❗ {reason}" in lines(w.chat.msgs[m.id].text)


@pytest.mark.parametrize("name,args", [("archive", None), ("errors", None), ("search", "борщ")])
def test_results_line_of_a_titled_failed_video_adds_the_title_after_the_reason(name, args):
    w = B(failed(41, error_reason="too_long"))

    m = w.show(name, args)

    assert "#41 ❗ видео слишком длинное · Борщ" in lines(w.chat.msgs[m.id].text)


def test_results_line_of_a_failed_video_escapes_its_title():
    w = B(failed(41, title="<b>& co"))

    m = w.show("errors")

    text = w.chat.msgs[m.id].text
    assert "&lt;b&gt;&amp; co" in text
    assert "#41 ❗ не удалось составить резюме · <b>& co" in lines(text)


@pytest.mark.parametrize("query", ["45", "#45"])
@pytest.mark.parametrize("way", WAYS)
def test_number_search_with_the_video_and_word_matches_puts_the_open_button_first(way, query):
    w = B(target(), mention())

    m = search(w, way, query)[-1]

    assert w.rows(m.id) == [[OPEN], ["#7"]]
    assert (w.data(m.id, OPEN).a, w.data(m.id, OPEN).v) == ("op", 45)


def test_number_search_keeps_the_open_button_on_every_page():
    w = B(target(), *mentions(12))
    m = w.show("search", "45")
    seen = [w.rows(m.id)]

    for label in (NEXT, NEXT, PREV):
        w.tap(m.id, label)
        seen.append(w.rows(m.id))

    middle = [[OPEN], numbers(6, 7, 8, 9, 10), [PREV, NEXT]]
    assert seen == [[[OPEN], numbers(1, 2, 3, 4, 5), [NEXT]], middle, [[OPEN], numbers(11, 12), [PREV]], middle]


def test_number_search_open_button_shows_the_card_in_the_same_message_with_the_way_back():
    w = B(target(), mention())
    m = w.show("search", "45")

    result = w.tap(m.id, OPEN)

    assert result.new == [] and "Борщ" in w.text(m.id)
    assert "Удалить" in w.labels(m.id) and w.rows(m.id)[-1] == BACK


def test_number_search_way_back_restores_the_page_with_the_open_button():
    w = B(target(), *mentions(12))
    m = w.show("search", "45")
    w.tap(m.id, NEXT)
    w.tap(m.id, OPEN)

    w.tap(m.id, BACK[0])

    assert w.rows(m.id) == [[OPEN], numbers(6, 7, 8, 9, 10), [PREV, NEXT]]


def test_number_search_drops_the_open_button_after_the_video_is_deleted():
    w = B(target(), mention())
    m = w.show("search", "45")
    w.tap(m.id, OPEN)
    w.tap(m.id, "Удалить")
    w.tap(m.id, "Удалить")

    w.tap(m.id, BACK[0])

    assert w.rows(m.id) == [["#7"]]


@pytest.mark.parametrize("query", ["45", "#45"])
@pytest.mark.parametrize("way", WAYS)
def test_number_search_with_only_the_video_shows_its_card_at_once(way, query):
    w = B(target())

    new = search(w, way, query)

    (m,) = new
    assert m.sent.startswith("⏳ Ищу…")
    assert "Борщ" in w.text(m.id) and "Удалить" in w.labels(m.id)
    assert BACK[0] not in w.labels(m.id) and OPEN not in w.labels(m.id)
    assert w.mode() is None


def test_number_search_accepts_a_number_of_nine_digits():
    w = B(video(123456789, title="Борщ"))

    m = w.show("search", "123456789")

    assert "Борщ" in w.text(m.id) and "Удалить" in w.labels(m.id)


def test_number_search_with_only_a_failed_video_shows_its_error_card():
    w = B(target(status="error", error_reason="llm_error"))

    m = w.show("search", "45")

    assert "Повторить" in w.labels(m.id) and BACK[0] not in w.labels(m.id)


def test_number_search_card_stays_without_the_way_back_after_the_tags_screen():
    w = B(target())
    m = w.show("search", "45")

    w.tap(m.id, "Теги (2)")
    w.tap(m.id, "◀ Готово")

    assert "Борщ" in w.text(m.id) and BACK[0] not in w.labels(m.id)


@pytest.mark.parametrize("way", WAYS)
def test_number_search_with_only_word_matches_shows_the_ordinary_list(way):
    w = B(mention(title="рецепт 45"))

    m = search(w, way, "45")[-1]

    assert lines(w.chat.msgs[m.id].text)[0] == "По запросу «45»: 1" and w.rows(m.id) == [["#7"]]


@pytest.mark.parametrize("query", ["45", "#45"])
@pytest.mark.parametrize("way", WAYS)
def test_number_search_without_any_match_says_nothing_found(way, query):
    w = B(video(5, title="Суп"))

    m = search(w, way, query)[-1]

    assert w.text(m.id) == NOTHING_FOUND and w.rows(m.id) == []
    assert w.api.names("get_video") == [("get_video", ALLOWED, 45)]


@pytest.mark.parametrize("way", WAYS)
def test_number_search_treats_another_users_video_as_missing(way):
    w = B(target(title="Чужое видео"), video(5, title="Суп"))
    w.api.owner[45] = OTHER

    m = search(w, way, "45")[-1]

    assert w.text(m.id) == NOTHING_FOUND and w.rows(m.id) == []
    assert all("Чужое видео" not in plain(x.text) for x in w.chat.msgs.values())
    assert {c[1] for c in w.api.calls} == {ALLOWED}


def test_number_search_gives_no_open_button_for_another_users_video():
    w = B(target(), mention())
    w.api.owner[45] = OTHER

    m = w.show("search", "45")

    assert w.rows(m.id) == [["#7"]]
    assert w.api.names("get_video") and {c[1] for c in w.api.calls} == {ALLOWED}


@pytest.mark.parametrize("way", WAYS)
def test_number_search_asks_only_for_the_current_users_videos(way):
    w = B(target(), mention(), uid=OTHER)
    m = search(w, way, "45")[-1]

    w.tap(m.id, OPEN)
    w.tap(m.id, BACK[0])

    assert w.api.names("get_video") and {c[1] for c in w.api.calls} == {OTHER}


@pytest.mark.parametrize("query", ["45a", "45 46", "# 45", "##45", "-45", "4.5", "1234567890", "٤٥"])
def test_search_that_is_not_one_number_is_an_ordinary_word_search(query):
    w = B(target(), video(1234567890, title="Суп"))

    m = w.show("search", query)

    assert w.api.names("get_video") == [] and w.api.searched == [(ALLOWED, query, 0)]
    assert w.text(m.id) == NOTHING_FOUND


@pytest.mark.parametrize("err", [api_error("api_unavailable", 0), api_error("internal_error", 500)], ids=["down", "500"])
@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("method", ["get_video", "search"])
def test_number_search_during_a_server_failure_says_the_service_is_unavailable(method, way, err):
    w = B(target())
    w.api.errors[method] = err

    new = search(w, way, "45")

    shown = [plain(m.text) for m in new]
    assert UNAVAILABLE in shown and NOTHING_FOUND not in shown
