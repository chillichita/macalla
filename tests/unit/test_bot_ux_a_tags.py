"""Tag screen, the removal subscreen, returning the last removed tag and adding tags."""

import pytest
from bot_support import ALLOWED

from unit.test_bot_ux_a_base import (
    CARD,
    VID,
    World,
    buttons,
    lines,
    patch_settings,
    video,
)

SCREEN_ROWS = [["+ Добавить", "− Удалить"], ["◀ Готово"]]
EMPTY_ROWS = [["+ Добавить"], ["◀ Готово"]]


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def screen(ai=("a",), user=("b", "c")) -> World:
    w = World(video(ai_tags=list(ai), user_tags=list(user)))
    w.press("tg")
    return w


def removal(ai=("a",), user=("b", "c")) -> World:
    w = screen(ai, user)
    w.tap(CARD, "− Удалить")
    return w


def all_labels(w: World) -> list[str]:
    return [x for row in w.rows() for x in row]


def test_tag_screen_shows_header_hashtags_and_limit():
    w = screen(ai=["борщ"], user=["суп"])

    assert lines(w.chat.msgs[CARD].text) == ["Теги #4", "#борщ #суп", "На видео не больше 10 тегов."]
    assert w.rows() == SCREEN_ROWS


def test_tag_screen_without_tags_says_so_and_has_no_remove_button():
    w = screen(ai=[], user=[])

    assert lines(w.chat.msgs[CARD].text) == ["Теги #4", "Тегов пока нет.", "На видео не больше 10 тегов."]
    assert w.rows() == EMPTY_ROWS


def test_tag_screen_escapes_tag_names():
    w = screen(ai=["<script>"], user=["a&b"])

    text = w.chat.msgs[CARD].text
    assert "&lt;script&gt;" in text and "a&amp;b" in text and "<script>" not in text


def test_tag_screen_done_returns_the_card():
    w = screen()

    w.tap(CARD, "◀ Готово")

    assert "Борщ" in w.text() and "Теги (3)" in all_labels(w)


def test_removal_subscreen_lists_tags_two_per_row_with_back():
    w = removal()

    assert lines(w.chat.msgs[CARD].text) == ["Теги #4", "Нажмите тег, чтобы убрать его."]
    assert w.rows() == [["✕ a", "✕ b"], ["✕ c"], ["◀ Назад"]]


def test_removal_subscreen_back_returns_to_the_tag_screen():
    w = removal()

    w.tap(CARD, "◀ Назад")

    assert "#a #b #c" in lines(w.chat.msgs[CARD].text) and w.rows() == SCREEN_ROWS


def test_removal_subscreen_labels_of_long_tags_are_at_most_20_characters():
    w = removal(ai=["x" * 32], user=["y" * 32])

    labels = all_labels(w)
    assert all(len(x) <= 20 for x in labels)
    assert sum(x.startswith("✕ ") for x in labels) == 2


def test_restore_button_of_a_long_tag_is_at_most_20_characters():
    w = removal(ai=["x" * 32], user=[])
    cb = [b for b in buttons(w.chat.msgs[CARD].markup) if b.text.startswith("✕ ")][0]

    w.tap(CARD, cb.text)

    labels = all_labels(w)
    assert any(x.startswith("Вернуть «") for x in labels) and all(len(x) <= 20 for x in labels)


def test_removal_callback_data_carries_no_tag_names():
    w = removal(ai=["secretalpha"], user=["secretbeta"])

    data = [b.callback_data for b in buttons(w.chat.msgs[CARD].markup)]

    assert data and not any("secret" in d for d in data)


def test_tag_removal_calls_the_api_for_that_tag_only():
    w = removal()

    w.tap(CARD, "✕ b")

    assert w.api.names("patch_tags") == [("patch_tags", ALLOWED, VID, [], ["b"])]


def test_tag_removal_toasts_and_stays_on_the_subscreen_with_a_restore_button():
    w = removal()

    result = w.tap(CARD, "✕ b")

    assert result.toast == "🗑 Тег «b» убран"
    assert "Нажмите тег, чтобы убрать его." in w.text()
    labels = all_labels(w)
    assert "✕ b" not in labels and {"✕ a", "✕ c", "Вернуть «b»", "◀ Назад"} <= set(labels)


def test_restore_button_is_offered_only_for_the_last_removed_tag():
    w = removal()
    w.tap(CARD, "✕ a")

    w.tap(CARD, "✕ b")

    assert [x for x in all_labels(w) if x.startswith("Вернуть")] == ["Вернуть «b»"]


def test_tag_restore_adds_the_tag_back_with_a_toast():
    w = removal()
    w.tap(CARD, "✕ b")

    result = w.tap(CARD, "Вернуть «b»")

    assert result.toast == "✅ Тег «b» возвращён"
    assert w.api.names("patch_tags")[-1] == ("patch_tags", ALLOWED, VID, ["b"], [])
    labels = all_labels(w)
    assert "✕ b" in labels and not any(x.startswith("Вернуть") for x in labels)


def test_removing_the_only_tag_keeps_the_subscreen_with_restore_and_back():
    w = removal(ai=["a"], user=[])

    w.tap(CARD, "✕ a")

    assert sorted(all_labels(w)) == sorted(["Вернуть «a»", "◀ Назад"])


def test_removal_by_a_button_of_an_older_keyboard_removes_the_tag_it_named():
    w = removal()
    old = w.data(CARD, "✕ c")
    w.tap(CARD, "✕ a")

    w.press(old.a, old.v, old.i)

    assert w.api.names("patch_tags")[-1] == ("patch_tags", ALLOWED, VID, [], ["c"])


@pytest.mark.parametrize("code", ["tx", "tr"])
def test_tag_button_after_state_loss_reopens_the_tag_screen_without_changes(code):
    w = World(video())

    w.press(code, i=0)

    assert lines(w.chat.msgs[CARD].text)[0] == "Теги #4" and w.rows() == SCREEN_ROWS
    assert w.api.names("patch_tags") == []


def test_remove_button_of_a_video_whose_list_was_replaced_changes_nothing():
    w = World(video(ai_tags=["a"], user_tags=[]), video(5, ai_tags=["z"], user_tags=[]))
    w.press("tg", v=4)
    w.press("tm", v=4)
    w.press("tg", v=5, on=60)
    w.press("tm", v=5, on=60)

    w.press("tx", v=4, i=0)

    assert w.api.names("patch_tags") == []
    assert lines(w.chat.msgs[CARD].text)[0] == "Теги #4"


def test_add_button_sends_a_prompt_with_wait_time_and_cancel():
    w = screen()

    result = w.tap(CARD, "+ Добавить")

    (prompt,) = result.new
    text = w.text(prompt.id)
    assert "Напишите новый тег для #4. Несколько тегов через запятую." in text and "Жду 5 минут" in text
    assert w.rows(prompt.id) == [["Отмена"]]
    assert w.mode()["kind"] == "tag" and w.mode()["vid"] == VID


def test_add_prompt_wait_time_follows_the_setting(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_tag_timeout", 600)
    w = screen()

    (prompt,) = w.tap(CARD, "+ Добавить").new

    assert "Жду 10 минут" in w.text(prompt.id)


def test_added_comma_separated_tags_reach_the_api_for_this_user():
    from app.shared.tags import normalize_tags

    w = screen()
    w.tap(CARD, "+ Добавить")

    w.say("новый, второй тег")

    ((_, tg, vid, add, remove),) = w.api.names("patch_tags")
    assert (tg, vid, remove) == (ALLOWED, VID, [])
    assert normalize_tags(add) == ["новый", "второй тег"]


def test_old_toggle_button_opens_the_tag_screen_without_changes():
    w = World(video(ai_tags=["a"], user_tags=["b"]))

    w.press("tt", i=0)

    assert lines(w.chat.msgs[CARD].text)[0] == "Теги #4" and w.rows() == SCREEN_ROWS
    assert w.api.names("patch_tags") == []
