"""The retry command that cannot be used and a batch that adds no new video."""

import pytest
from bot_support import ALLOWED, api_error
from conftest import FakeStore

from unit.test_bot_ux import Bot as BatchBot
from unit.test_bot_ux import lr
from unit.test_bot_ux_a_base import TT, lines, patch_settings, plain, run, video
from unit.test_bot_ux_b_base import ERRORS, B, failed
from unit.test_bot_ux_b_nav import BatchApi, number_rows

HINT = "Откройте видео. Кнопка «Повторить» есть там, где повтор возможен."
REFUSED = "❗ #41 повторить нельзя"
ALL_KNOWN = "Все эти видео уже в архиве"
NOTHING_NEW = "Новых видео не добавлено"
DUPS = "Уже были в архиве:"


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


@pytest.mark.parametrize("args", [None, "abc", "0"])
def test_retry_command_without_a_number_hints_where_the_retry_button_is(args):
    w = B(failed(41))

    m = w.show("retry", args)

    assert lines(w.chat.msgs[m.id].text)[0] == HINT
    assert w.rows(m.id) == [ERRORS, ["#41"]] and w.api.names("retry_video") == []


@pytest.mark.parametrize(
    "reason,count,explanation",
    [
        ("too_long", 0, "Видео длиннее 30 минут"),
        ("too_large", 0, "Файл видео слишком большой"),
        ("too_long", 3, "Видео длиннее 30 минут"),
        ("llm_error", 3, "Попытки закончились"),
    ],
)
def test_retry_command_that_cannot_retry_starts_the_error_card_with_the_refusal(reason, count, explanation):
    w = B(failed(41, error_reason=reason, retry_count=count))

    new = w.command("retry", "41")

    (m,) = new
    shown = lines(w.chat.msgs[m.id].text)
    assert shown[0] == REFUSED
    assert any(explanation in line for line in shown[1:]) and any("Борщ" in line for line in shown[1:])
    assert w.rows(m.id) == [["В TikTok ↗"], ["Поделиться", "Удалить"]]
    assert w.api.videos[41]["status"] == "error"


def test_retry_command_with_one_attempt_left_retries_without_a_refusal():
    w = B(failed(41, retry_count=2))

    m = w.command("retry", "41")[-1]

    assert lines(w.chat.msgs[m.id].text)[0] == "Принято #41"
    assert REFUSED not in plain(w.chat.msgs[m.id].text)
    assert w.api.names("retry_video") == [("retry_video", ALLOWED, 41)]


def run_batch(results, links=None, videos=()) -> BatchBot:
    """Run a batch; results are the answers of post_link in the order of the supported links."""
    from app.bot import batch

    api, bot = BatchApi(results, *videos), BatchBot()

    async def no_sleep(_):
        pass

    links = links or [f"{TT}{i}" for i in range(len(results))]
    run(batch.run(bot, api, FakeStore(), ALLOWED, ALLOWED, links, sleep=no_sleep))
    return bot


def duplicate(i):
    return lr(i, "done", duplicate=True)


def known(*ids) -> list[dict]:
    return [video(i) for i in ids]


def final_lines(bot: BatchBot) -> list[str]:
    return lines(bot.edits[-1]["text"])


def assert_header(shown: list[str], expected: str):
    other = NOTHING_NEW if expected == ALL_KNOWN else ALL_KNOWN
    assert expected in shown[0], shown
    assert not any("Готово" in line or other in line for line in shown), shown


def test_batch_of_only_known_videos_says_they_are_all_in_the_archive():
    ids = [5, 6, 7, 8]

    bot = run_batch([duplicate(i) for i in ids], videos=known(*ids))

    shown = final_lines(bot)
    assert_header(shown, ALL_KNOWN)
    (listed,) = [line for line in shown if line.startswith(DUPS)]
    assert all(f"#{i}" in listed for i in ids)
    assert number_rows(bot.edits[-1]["reply_markup"]) == [["#5", "#6", "#7", "#8"]]


@pytest.mark.parametrize(
    "error,expected",
    [
        (api_error("host_not_allowed"), "Не ссылки на видео: 1"),
        (api_error("invalid_url"), None),
        (api_error("photo_unsupported"), "Посты с фото"),
        (api_error("resolve_failed", 502), None),
        (api_error("api_unavailable", 0), None),
        (api_error("rate_limited", 429, retry_after=17), "Остальные 1 в очереди"),
    ],
    ids=["host", "url", "photo", "resolve", "unavailable", "rate_limit"],
)
def test_batch_of_known_videos_and_a_refused_link_says_nothing_new_was_added(error, expected):
    bot = run_batch([duplicate(5), duplicate(6), duplicate(7), error], videos=known(5, 6, 7))

    shown = final_lines(bot)
    assert_header(shown, NOTHING_NEW)
    assert any(line.startswith(DUPS) for line in shown)
    assert expected is None or any(expected in line for line in shown)
    assert number_rows(bot.edits[-1]["reply_markup"]) == [["#5", "#6", "#7"]]


def test_batch_of_known_videos_and_another_platform_says_nothing_new_was_added():
    links = [TT + "a", TT + "b", TT + "c", "https://youtu.be/x"]

    bot = run_batch([duplicate(5), duplicate(6), duplicate(7)], links, known(5, 6, 7))

    shown = final_lines(bot)
    assert_header(shown, NOTHING_NEW)
    assert "Другие площадки, пока не поддерживаются: 1" in shown


@pytest.mark.parametrize(
    "error", [api_error("host_not_allowed")], ids=["host"]
)
def test_batch_with_nothing_accepted_says_nothing_new_was_added_and_has_no_buttons(error):
    bot = run_batch([error] * 4)

    assert_header(final_lines(bot), NOTHING_NEW)
    assert number_rows(bot.edits[-1].get("reply_markup")) == []


def test_batch_entirely_queued_says_so_without_calling_it_nothing_new():
    bot = run_batch([api_error("rate_limited", 429, retry_after=17)] * 4)

    shown = final_lines(bot)
    assert not any(NOTHING_NEW in line for line in shown) and any("в очереди" in line for line in shown)
    assert number_rows(bot.edits[-1].get("reply_markup")) == []


def test_batch_with_one_new_failed_video_keeps_the_saved_counter():
    results = [duplicate(5), duplicate(6), duplicate(7), lr(11)]

    bot = run_batch(results, videos=[*known(5, 6, 7), failed(11)])

    shown = final_lines(bot)
    assert "✅ Готово: сохранено 0 из 1" in shown
    assert not any(ALL_KNOWN in line or NOTHING_NEW in line for line in shown)
