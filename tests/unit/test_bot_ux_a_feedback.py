"""Feedback: link intake, saving a note or a tag, batch and list texts, help."""

import asyncio

import pytest
from aiogram.exceptions import TelegramBadRequest
from bot_support import ALLOWED, api_error

from unit.test_bot_ux_a_base import (
    CARD,
    TT,
    VID,
    World,
    lines,
    link,
    patch_settings,
    plain,
    run,
    video,
)

ACCEPTING = "⏳ Принимаю ссылку…"
ACCEPTED = ["Принято #13", "⏳ Обрабатываю…", "Скачиваю, распознаю речь, пишу резюме"]
HELP = "\n".join([
    "Пришлите ссылку на видео TikTok (можно несколько в одном сообщении), и я добавлю его в архив.",
    "Заметка, теги и удаление: кнопками под видео.",
    "",
    "/search слово: поиск",
    "/archive: архив",
    "/list: последние видео текстом",
    "/note 30, /tag 30, /delete 30, /retry 30: то же, что кнопки под видео #30",
])


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def intake(*results, videos=()) -> World:
    w = World(*videos)
    w.api.links = list(results)
    return w


def snapshot_on(w: World, method: str) -> list:
    """Record the chat texts at the moment the API method is called."""
    seen = []

    async def record():
        seen.append([plain(m.text) for m in w.chat.new])

    w.api.before[method] = record
    return seen


def test_link_intake_shows_accepting_before_the_api_is_called():
    w = intake(link(13))
    seen = snapshot_on(w, "post_link")

    w.say(TT + "a")

    assert seen == [[ACCEPTING]]


def test_link_intake_edits_the_accepting_message_into_accepted():
    w = intake(link(13))

    new = w.say(TT + "a")

    (m,) = new
    assert m.sent == ACCEPTING and lines(m.text) == ACCEPTED
    assert w.store.msgs[13] == (ALLOWED, m.id)
    assert w.api.names("post_link") == [("post_link", ALLOWED, TT + "a")]


def test_link_intake_three_links_get_a_message_each():
    w = intake(link(11), link(12), link(13))

    new = w.say(" ".join(TT + c for c in "abc"))

    assert [m.sent for m in new] == [ACCEPTING] * 3
    assert [lines(m.text)[0] for m in new] == ["Принято #11", "Принято #12", "Принято #13"]


@pytest.mark.parametrize(
    "result,expected",
    [
        (link(5, "processing", duplicate=True), "Уже в обработке"),
        (link(5, "done", duplicate=True, requeued=True), "повторную обработку"),
    ],
    ids=["in_progress", "requeued"],
)
def test_link_intake_duplicate_state_replaces_the_accepting_message(result, expected):
    w = intake(result, videos=[video(5, status=result["status"])])

    new = w.say(TT + "a")

    (m,) = new
    assert m.sent == ACCEPTING and expected.lower() in plain(m.text).lower() and "#5" in plain(m.text)


def test_link_intake_finished_duplicate_replaces_the_accepting_message_with_its_card():
    w = intake(link(5, "done", duplicate=True), videos=[video(5)])

    new = w.say(TT + "a")

    (m,) = new
    assert m.sent == ACCEPTING
    assert lines(m.text)[0] == "Уже сохранено #5" and "Борщ" in plain(m.text)
    assert "Удалить" in [b.text for row in m.markup.inline_keyboard for b in row]


def test_link_intake_failed_duplicate_is_labelled_as_a_processing_error():
    w = intake(link(5, "error", duplicate=True), videos=[video(5, status="error", error_reason="llm_error")])

    new = w.say(TT + "a")

    (m,) = new
    assert "Ошибка обработки #5" in lines(m.text)[0]
    assert "Уже сохранено" not in plain(m.text)


@pytest.mark.parametrize(
    "code,status,expected",
    [
        ("invalid_url", 422,
         "❗ Не похоже на ссылку на видео TikTok. В приложении: «Поделиться» → «Копировать ссылку», и пришлите её сюда"),
        ("photo_unsupported", 422, "❗ Посты с фото пока не поддерживаются"),
        ("resolve_failed", 502, "❗ Не удалось раскрыть ссылку. Пришлите её ещё раз через минуту"),
        ("api_unavailable", 0, "❗ Сервис временно недоступен. Пришлите ссылку ещё раз через пару минут"),
        ("unauthorized", 401,
         "❗ Что-то пошло не так. Попробуйте ещё раз, а если повторяется, сообщите администратору"),
    ],
)
def test_link_intake_error_replaces_the_accepting_message(code, status, expected):
    w = intake(api_error(code, status))

    new = w.say(TT + "a")

    (m,) = new
    assert m.sent == ACCEPTING and plain(m.text) == expected


def test_link_intake_rate_limit_replaces_the_accepting_message_and_stops():
    w = intake(link(31), api_error("rate_limited", 429, retry_after=23), link(33))

    new = w.say(" ".join(TT + c for c in "abc"))

    assert len(new) == 2 and len(w.api.names("post_link")) == 2
    assert plain(new[1].text) == "❗ Лимит запросов. Подождите 23 с и пришлите остальные ссылки (2 шт.)"


@pytest.mark.parametrize(
    "result,videos,expected",
    [
        (link(13), (), "Принято #13"),
        (link(5, "done", duplicate=True), (video(5),), "Уже сохранено #5"),
        (api_error("photo_unsupported"), (), "❗ Посты с фото пока не поддерживаются"),
    ],
    ids=["accepted", "duplicate", "error"],
)
def test_link_intake_sends_the_answer_anew_when_the_edit_fails(result, videos, expected):
    w = intake(result, videos=videos)
    w.bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    new = w.say(TT + "a")

    assert len(new) == 2 and lines(new[1].text)[0] == expected


def test_link_intake_resent_accepted_message_is_the_one_remembered_for_the_result():
    w = intake(link(13))
    w.bot.edit_error = TelegramBadRequest(method=None, message="message to edit not found")

    new = w.say(TT + "a")

    assert w.store.msgs[13] == (ALLOWED, new[-1].id)


@pytest.mark.parametrize("url", ["https://youtu.be/abc", "https://www.instagram.com/reel/abc/"])
def test_link_intake_unsupported_platform_is_answered_at_once(url):
    w = intake()

    new = w.say(url)

    (m,) = new
    assert ACCEPTING not in m.sent and plain(m.sent).startswith("❗")
    assert w.api.calls == []


def test_link_intake_batch_has_no_accepting_messages(monkeypatch):
    from app.bot import batch

    started = []
    monkeypatch.setattr(batch, "start", lambda *a: started.append(a))
    w = intake()

    new = w.say(" ".join(TT + c for c in "abcd"))

    assert len(started) == 1 and all(ACCEPTING not in m.sent for m in new)


def test_link_intake_dropped_links_notice_starts_with_the_error_icon(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "bot_batch_threshold", 100)
    w = intake(*[link(i) for i in range(1, 11)])

    new = w.say(" ".join(f"{TT}{i}" for i in range(12)))

    notice = [line for m in new for line in lines(m.text) if "отброшен" in line]
    assert len(notice) == 1 and notice[0].startswith("❗")


def run_batch(w: World, links: list[str]):
    from app.bot import batch

    async def no_sleep(_):
        pass

    run(batch.run(w.bot, w.api, w.store, ALLOWED, ALLOWED, links, sleep=no_sleep))


def finished_batch() -> World:
    w = intake(link(11), link(12), videos=[video(11), video(12, status="error", error_reason="download_failed")])
    run_batch(w, [TT + "a", TT + "b"])
    return w


def test_batch_progress_message_starts_with_the_work_icon():
    w = finished_batch()

    assert plain(w.chat.new[0].sent).startswith("⏳ Пачка:")


@pytest.mark.parametrize(
    "expected",
    ["✅ Готово: сохранено 1 из 2", "❗ Ошибок: 1", "❗ #12 не получилось: не удалось скачать видео"],
)
def test_batch_summary_lines_carry_their_icons(expected):
    w = finished_batch()

    assert expected in lines(w.chat.edits[-1][1])


def test_help_has_the_agreed_text():
    from app.bot.messages import t

    assert t("ru", "help") == HELP


def test_on_help_sends_the_agreed_text():
    from app.bot import handlers

    w = World()

    asyncio.run(handlers.on_help(w.message("/help")))

    assert [m.text for m in w.chat.new] == [HELP]


def test_list_marks_a_failed_video_with_the_error_icon():
    w = World(video(status="error", error_reason="llm_error"))

    new = w.command("list")

    text = plain(new[-1].text)
    assert "❗" in text and "❌" not in text and "✕" not in text


def test_search_results_mark_a_failed_video_with_icon_and_word():
    w = World(video(status="error", error_reason="llm_error"))

    new = w.command("search", "борщ")

    assert "❗ ошибка · Борщ" in plain(new[-1].text)


def test_search_command_shows_the_searching_message_first():
    w = World(video())

    new = w.command("search", "борщ")

    assert plain(new[0].sent).startswith("⏳ Ищу…")


def test_search_without_results_has_no_icon():
    w = World(video())

    new = w.command("search", "нет такого")

    assert plain(new[-1].text).startswith("Ничего не найдено")


def open_note_prompt(**over):
    w = World(video(**over))
    w.press("dn")
    (prompt,) = w.press("nt").new
    return w, prompt


def open_tag_prompt(**over):
    w = World(video(**over))
    w.press("tg")
    (prompt,) = w.press("ta").new
    return w, prompt


def test_note_save_shows_saving_before_the_api_is_called():
    w, _ = open_note_prompt()
    seen = snapshot_on(w, "patch_note")

    w.say("заметка")

    assert seen[0][-1] == "⏳ Сохраняю заметку…"


def test_note_save_edits_the_saving_message_into_saved():
    w, _ = open_note_prompt()

    new = w.say("заметка")

    (m,) = new
    assert m.sent == "⏳ Сохраняю заметку…" and plain(m.text) == "✅ Заметка сохранена для #4"
    assert w.api.names("patch_note") == [("patch_note", ALLOWED, VID, "заметка")]
    assert w.mode() is None


def test_note_save_strips_buttons_and_wait_line_from_the_prompt():
    w, prompt = open_note_prompt()

    w.say("заметка")

    assert "Напишите текст заметки для #4." in w.text(prompt.id)
    assert "Жду" not in w.text(prompt.id) and w.rows(prompt.id) == []


def test_note_save_started_from_the_card_refreshes_the_card():
    w, _ = open_note_prompt()

    w.say("купить <свёклу>")

    assert "купить <свёклу>" in w.text(CARD)
    assert "купить &lt;свёклу&gt;" in w.chat.msgs[CARD].text
    assert ["Теги (2)", "Заметка"] in w.rows(CARD)


def test_tag_save_shows_saving_before_the_api_is_called():
    w, _ = open_tag_prompt()
    seen = snapshot_on(w, "patch_tags")

    w.say("новый")

    assert seen[0][-1] == "⏳ Сохраняю тег…"


def test_tag_save_confirms_tags_in_their_stored_form():
    w, _ = open_tag_prompt()

    new = w.say("  Первый ,ДВА   слова, первый")

    (m,) = new
    assert m.sent == "⏳ Сохраняю тег…"
    assert plain(m.text) == "✅ Добавлено к #4: первый, два слова"


def test_tag_save_escapes_tag_names_in_the_confirmation():
    w, _ = open_tag_prompt()

    new = w.say("<i>x & y")

    assert "&lt;i&gt;x &amp; y" in new[0].text and "<i>x" not in new[0].text


def test_tag_save_strips_buttons_and_wait_line_from_the_prompt():
    w, prompt = open_tag_prompt()

    w.say("новый")

    assert "Напишите новый тег для #4. Несколько тегов через запятую." in w.text(prompt.id)
    assert "Жду" not in w.text(prompt.id) and w.rows(prompt.id) == []


def test_tag_save_refreshes_the_tag_screen():
    w, _ = open_tag_prompt()

    w.say("новый")

    assert "#борщ #суп #новый" in lines(w.chat.msgs[CARD].text)
