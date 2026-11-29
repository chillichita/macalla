"""The tags screen after a restarted input, a refused double retry, a card from a number search and a resumed prompt."""

import pytest
from bot_support import api_error

from unit.test_bot_ux_a_base import CARD, VID, patch_settings, run, video, with_label
from unit.test_bot_ux_b_base import BACK, B, failed
from unit.test_bot_ux_c_base import AGAIN, to_video


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def expired_tag_prompt(w: B):
    """Open the tags screen in the card message, ask for a tag and let the Cancel button find the time gone."""
    w.press("tg")
    (prompt,) = w.press("ta").new
    w.set_deadline(0)
    w.tap(prompt.id, "Отмена")
    return prompt


@pytest.mark.parametrize("other_screen_opened", [False, True], ids=["same_screen", "after_another_videos_tags"])
def test_tag_written_again_redraws_the_tags_screen(other_screen_opened):
    w = B(video(), video(5, title="Суп"))
    prompt = expired_tag_prompt(w)
    if other_screen_opened:
        w.press("tg", v=5, on=60)

    w.tap(prompt.id, AGAIN)
    w.say("новый")

    assert "#новый" in w.text(CARD)


def test_tag_written_again_leaves_a_screen_that_became_the_card_alone():
    w = B(video())
    prompt = expired_tag_prompt(w)
    w.tap(CARD, "◀ Готово")
    card = w.text(CARD)

    w.tap(prompt.id, AGAIN)
    w.say("новый")

    assert w.text(CARD) == card


def test_refused_second_retry_keeps_the_way_to_the_video():
    w = B(failed())
    w.api.errors["retry_video"] = api_error("not_retryable", 409)

    new = w.command("retry", str(VID))

    assert w.rows(new[-1].id) == [[to_video()]]


def test_card_of_a_number_search_never_gains_the_back_row_in_an_old_results_message():
    w = B(video(VID, title="Борщ"), video(7, title=f"номер {VID}"))
    m = w.show("search", str(VID))
    w.tap(m.id, "#7")
    w.tap(m.id, "Удалить")
    w.tap(m.id, "Удалить")
    w.tap(m.id, BACK[0])
    w.tap(m.id, "Теги (2)")

    w.tap(m.id, "◀ Готово")

    assert BACK[0] not in w.labels(m.id) and "Борщ" in w.text(m.id)


def test_prompt_resumed_after_a_failed_append_still_offers_to_append():
    w = B(video(user_note="старая"))
    w.press("nt")
    (prompt,) = w.press("na").new
    w.api.errors["patch_note"] = api_error("api_unavailable", 0)
    w.say("ещё")

    run(w.state.clear())
    w.tap(prompt.id, "Отмена")

    (again,) = w.tap(prompt.id, AGAIN).new
    assert "дописать" in w.text(again.id)
    assert with_label([w.chat.msgs[again.id]], "Отмена")
