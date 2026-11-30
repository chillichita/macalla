"""The ask button under a search, where it is absent, and /ask in the menu, /help and /start."""

import pytest
from bot_support import ALLOWED

from unit.test_bot_ask_base import ASK, CANCEL, PROMPT, harness
from unit.test_bot_ux_a_base import OTHER, video
from unit.test_bot_ux_b_base import NEXT, numbered

NOTHING = "Ничего не найдено. Попробуйте другое слово или пришлите ссылку."
EMPTY = "Пока пусто. Сначала пришлите ссылку на TikTok."
BACK = "◀ К результатам"
HELP_LINE = (
    "/ask вопрос — отвечу на вопрос по вашим резюме и заметкам и назову номера видео (поиск только находит видео)"
)
START_BEFORE = "Чтобы найти видео, просто напишите слово (или /search)."
START_LINE = "/ask — задать вопрос по архиву"


@pytest.fixture
def h(monkeypatch):
    with harness(monkeypatch, *numbered(7)) as running:
        yield running


def last(h, text: str) -> int:
    """Send a text or command and return the id of the message it produced."""
    return h.say(text)[-1].id


@pytest.mark.parametrize("text", ["видео", "/search видео", "что приготовить на ужин"])
def test_search_results_have_the_ask_button(h, text):
    m = last(h, text)

    assert h.labels(m).count(ASK) == 1 and "#1" in h.labels(m)


def test_search_empty_text_search_has_the_ask_button(h):
    h.api.hits["уха"] = []

    m = last(h, "уха")

    assert h.lines(m) == [NOTHING] and h.labels(m) == [ASK]


def test_search_word_button_results_have_the_ask_button(h):
    m = last(h, "привет")

    h.tap(m, "Искать «привет»")

    assert ASK in h.labels(m)


def test_search_next_page_keeps_the_ask_button(h):
    m = last(h, "видео")

    h.tap(m, NEXT)

    assert ASK in h.labels(m)


def test_search_back_from_a_card_keeps_the_ask_button(h):
    m = last(h, "видео")
    h.tap(m, "#1")

    h.tap(m, BACK)

    assert ASK in h.labels(m)


@pytest.mark.parametrize("hits", [None, []], ids=["with_results", "empty"])
@pytest.mark.parametrize("text", ["#суп", "/search #суп"])
def test_search_by_hashtag_has_no_ask_button(h, text, hits):
    h.api.hits["#суп"] = hits

    m = last(h, text)

    assert ASK not in h.labels(m)


@pytest.mark.parametrize("text", ["45", "#45", "/search 45", "/search #45"])
def test_search_by_number_with_word_matches_has_no_ask_button(monkeypatch, text):
    with harness(monkeypatch, video(45), video(7, title="рецепт #45")) as h:
        m = last(h, text)

        assert "Открыть видео #45" in h.labels(m) and ASK not in h.labels(m)


@pytest.mark.parametrize("text", ["45", "#45"])
def test_search_by_number_that_shows_the_card_has_no_ask_button(monkeypatch, text):
    with harness(monkeypatch, video(45)) as h:
        m = last(h, text)

        assert "Удалить" in h.labels(m) and ASK not in h.labels(m)


@pytest.mark.parametrize("text", ["уха", "/search уха"])
def test_search_in_an_empty_archive_has_no_ask_button(monkeypatch, text):
    with harness(monkeypatch) as h:
        m = last(h, text)

        assert h.lines(m) == [EMPTY] and h.labels(m) == []


@pytest.mark.parametrize("text", ["/archive", "Архив", "/errors", "/tags"])
def test_lists_that_are_not_a_search_have_no_ask_button(h, text):
    m = last(h, text)

    assert ASK not in h.labels(m)


@pytest.mark.parametrize("label", ["В обработке", "Ошибки"])
def test_archive_filters_have_no_ask_button(h, label):
    m = last(h, "/archive")

    h.tap(m, label)

    assert ASK not in h.labels(m)


def test_tag_list_opened_from_a_search_has_no_ask_button_and_the_way_back_restores_it(h):
    h.api.extra["tags"] = [{"name": "суп", "count": 7}]
    m = last(h, "видео")

    h.tap(m, "Только с тегом «суп» (7)")
    in_tag = h.labels(m)
    h.tap(m, "◀ К поиску")

    assert ASK not in in_tag and ASK in h.labels(m)


def test_tag_list_opened_from_the_tag_screen_has_no_ask_button(h):
    h.api.extra["tags"] = [{"name": "суп", "count": 7}]
    m = last(h, "/tags")

    h.tap(m, "#суп (7)")

    assert "◀ К тегам" in h.labels(m) and ASK not in h.labels(m)


@pytest.mark.parametrize("hits", [None, []], ids=["with_results", "empty"])
def test_search_ask_button_asks_the_query_at_once_in_a_new_message(h, hits):
    h.api.hits["что на ужин"] = hits
    m = last(h, "что на ужин")
    before = (h.tg.msgs[m].text, h.rows(m))

    result = h.tap(m, ASK)

    assert h.api.asked == [(ALLOWED, "что на ужин")]
    assert len(result.new) == 1 and result.new == h.waited()
    assert (h.tg.msgs[m].text, h.rows(m)) == before
    assert h.holding(PROMPT[0]) == []


def test_search_ask_button_of_an_older_search_asks_its_own_query(h):
    old = last(h, "первый запрос")
    h.say("второй запрос")

    h.tap(old, ASK)

    assert h.api.asked == [(ALLOWED, "первый запрос")]


def test_search_ask_button_on_a_later_page_asks_the_same_query(h):
    m = last(h, "видео")
    h.tap(m, NEXT)

    h.tap(m, ASK)

    assert h.api.asked == [(ALLOWED, "видео")]


def test_search_ask_button_after_lost_state_never_asks_another_question(h):
    m = last(h, "видео")
    h.clear_state()

    h.tap(m, ASK)

    assert h.api.asked in ([], [(ALLOWED, "видео")])


def test_search_ask_button_cancels_an_open_note_input(h):
    found = last(h, "видео")
    card = last(h, "видео")
    h.tap(card, "#1")
    (note,) = h.tap(card, "Заметка").new

    h.tap(found, ASK)

    assert h.lines(note.id) == ["Заметка не сохранена: отменено."] and CANCEL not in h.labels(note.id)
    assert h.api.asked == [(ALLOWED, "видео")] and h.api.names("patch_note") == []


def test_search_ask_button_asks_as_the_current_user(monkeypatch):
    with harness(monkeypatch, *numbered(2), uid=OTHER) as h:
        m = last(h, "видео")

        h.tap(m, ASK)

        assert h.api.asked == [(OTHER, "видео")]
        assert {c[1] for c in h.api.calls} == {OTHER}


def test_menu_has_the_ask_command_once(h):
    commands = [name for name, _ in h.tg.menu]

    assert ("ask", "Спросить архив") in h.tg.menu
    assert len(commands) == len(set(commands))


def test_menu_keeps_all_the_older_commands(h):
    commands = {name for name, _ in h.tg.menu}

    assert commands == {"start", "search", "ask", "archive", "tags", "errors", "note", "tag", "delete", "retry", "help",
                        "language"}


def test_help_explains_the_ask_command(h):
    m = last(h, "/help")

    assert h.lines(m).count(HELP_LINE) == 1


def test_start_names_the_ask_command_right_after_the_search_line(h):
    m = last(h, "/start")

    shown = h.lines(m)
    assert shown[shown.index(START_BEFORE) + 1] == START_LINE
