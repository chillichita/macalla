"""The archive filter of videos that are still being processed."""

import pytest
from aiohttp import web
from bot_support import ALLOWED, api_error

from unit.test_bot_api_client import _run as call_client
from unit.test_bot_ux_a_base import OTHER, lines, patch_settings, plain, video
from unit.test_bot_ux_b_base import (
    BACK,
    NEXT,
    PREV,
    UNAVAILABLE,
    B,
    BApi,
    failed,
    numbered,
)

ALL = ["• Все", "В обработке", "Ошибки"]
PROCESSING = ["Все", "• В обработке", "Ошибки"]
ERRORS = ["Все", "В обработке", "• Ошибки"]
LABEL = "В обработке"
IDLE = "Сейчас ничего не обрабатывается"
BOTH = ["pending", "processing"]


class PApi(BApi):
    """Take one status or a list of them; a list is recorded sorted, because its order is not part of the contract."""

    async def list_videos(self, tg, limit=10, offset=0, status=None):
        asked = status if status is None or isinstance(status, str) else sorted(status)
        self.listed.append((tg, offset, asked))
        await self._call("list_videos", tg)
        wanted = [asked] if isinstance(asked, str) else asked
        found = [v for v in self.videos.values() if wanted is None or v["status"] in wanted]
        return self._page(tg, found, limit, offset)


class P(B):
    def __init__(self, *videos, uid=ALLOWED):
        super().__init__(*videos, uid=uid)
        self.api = PApi(*videos, owner=uid)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    patch_settings(monkeypatch)


def waiting(n=12, start=1) -> list[dict]:
    return numbered(n, start=start, status="pending")


def processing(*videos, uid=ALLOWED) -> tuple[P, int]:
    """Open the archive, choose the processing filter and return the world and the message."""
    w = P(*videos, uid=uid)
    m = w.show("archive").id
    w.tap(m, LABEL)
    return w, m


def header(w: P, on: int) -> str:
    return lines(w.chat.msgs[on].text)[0]


def numbers(w: P, on: int) -> list[str]:
    return [label for row in w.rows(on)[1:] for label in row if label.startswith("#")]


def mixed() -> list[dict]:
    return [video(1), video(2, status="pending"), failed(3), video(4, status="processing")]


def test_archive_has_the_three_filters_with_their_codes():
    w = P(*mixed())

    m = w.show("archive").id

    assert w.rows(m)[0] == ALL
    assert [(w.data(m, x).a, w.data(m, x).i) for x in ALL] == [("fl", 0), ("fl", 2), ("fl", 1)]


def test_errors_list_marks_the_errors_filter_among_the_three():
    w = P(*mixed())

    m = w.show("errors").id

    assert w.rows(m)[0] == ERRORS


def test_processing_filter_lists_pending_and_processing_videos_in_the_same_message():
    w = P(*mixed())
    m = w.show("archive").id

    result = w.tap(m, LABEL)

    assert result.new == [] and header(w, m) == "В обработке: 2"
    assert w.rows(m)[0] == PROCESSING and numbers(w, m) == ["#2", "#4"]
    assert w.api.listed[-1] == (ALLOWED, 0, BOTH)


def test_processing_filter_remembers_the_list_in_the_state():
    w, _ = processing(*mixed())

    assert w.results_state() == {"q": None, "offset": 0, "errors": False, "processing": True}


@pytest.mark.parametrize(
    "index,status,row", [(0, None, ALL), (1, "error", ERRORS), (2, BOTH, PROCESSING)], ids=["all", "errors", "processing"]
)
def test_filter_code_index_chooses_the_list(index, status, row):
    w = P(*mixed())
    m = w.show("archive").id

    w.press("fl", v=0, i=index, on=m)

    assert w.api.listed[-1] == (ALLOWED, 0, status) and w.rows(m)[0] == row


def test_processing_filter_from_the_errors_list_drops_the_errors_flag():
    w = P(*mixed())
    m = w.show("errors").id

    w.tap(m, LABEL)

    assert header(w, m) == "В обработке: 2"
    assert w.results_state() == {"q": None, "offset": 0, "errors": False, "processing": True}


@pytest.mark.parametrize("label,status,head", [("Все", None, "Архив: 4"), ("Ошибки", "error", "Ошибки: 1")])
def test_leaving_the_processing_filter_opens_the_other_list(label, status, head):
    w, m = processing(*mixed())

    w.tap(m, label)

    assert header(w, m) == head and w.api.listed[-1] == (ALLOWED, 0, status)
    assert not w.results_state().get("processing")


def test_processing_list_is_paged_within_the_filter():
    w, m = processing(video(100), *waiting())
    pressed = w.data(m, NEXT)

    w.tap(m, NEXT)

    assert (pressed.a, pressed.v, pressed.i) == ("pg", 3, 5)
    assert w.api.listed[-1] == (ALLOWED, 5, BOTH)
    assert w.rows(m)[0] == PROCESSING and header(w, m) == "В обработке: 12"
    assert numbers(w, m) == [f"#{i}" for i in range(6, 11)]
    assert w.results_state() == {"q": None, "offset": 5, "errors": False, "processing": True}


def test_processing_list_previous_page_keeps_the_filter():
    w, m = processing(video(100), *waiting())
    w.tap(m, NEXT)

    w.tap(m, PREV)

    assert w.api.listed[-1] == (ALLOWED, 0, BOTH) and w.rows(m)[0] == PROCESSING


def test_choosing_the_processing_filter_again_opens_the_first_page():
    w, m = processing(*waiting())
    w.tap(m, NEXT)

    w.tap(m, "• В обработке")

    assert w.api.listed[-1] == (ALLOWED, 0, BOTH)


def test_way_back_from_a_card_restores_the_processing_filter_and_page():
    w, m = processing(video(100), *waiting())
    w.tap(m, NEXT)
    w.tap(m, "#7")

    w.tap(m, BACK[0])

    assert header(w, m) == "В обработке: 12" and w.rows(m)[0] == PROCESSING
    assert w.api.listed[-1] == (ALLOWED, 5, BOTH)
    assert w.results_state() == {"q": None, "offset": 5, "errors": False, "processing": True}


def test_paging_an_older_processing_list_stays_in_it_after_the_archive_was_opened():
    w, old = processing(video(100), *waiting())
    w.show("archive")

    w.tap(old, NEXT)

    assert header(w, old) == "В обработке: 12" and w.rows(old)[0] == PROCESSING


def test_paging_an_older_archive_stays_in_it_after_the_processing_filter_was_chosen():
    w = P(video(100), *waiting())
    old = w.show("archive").id
    newer = w.show("archive").id
    w.tap(newer, LABEL)

    w.tap(old, NEXT)

    assert header(w, old) == "Архив: 13" and w.rows(old)[0] == ALL
    assert w.api.listed[-1] == (ALLOWED, 5, None)


@pytest.mark.parametrize("videos", [[], [video(), failed(5)]], ids=["empty_archive", "nothing_in_progress"])
def test_processing_filter_without_such_videos_says_nothing_is_being_processed(videos):
    w = P(*videos)
    m = w.show("errors").id

    w.tap(m, LABEL)

    assert plain(w.chat.msgs[m].text) == IDLE and w.rows(m) == [PROCESSING]


def test_empty_processing_screen_leads_back_to_all_videos():
    w, m = processing(video())

    w.tap(m, "Все")

    assert w.rows(m) == [ALL, ["#4"]]


def test_way_back_after_the_processing_finished_says_nothing_is_being_processed():
    w, m = processing(video(status="processing"))
    w.tap(m, "#4")
    w.api.videos[4]["status"] = "done"

    w.tap(m, BACK[0])

    assert plain(w.chat.msgs[m].text) == IDLE and w.rows(m) == [PROCESSING]


def test_processing_filter_press_during_a_server_failure_toasts_and_keeps_the_screen():
    w = P(*mixed())
    m = w.show("archive").id
    before = (w.chat.msgs[m].text, w.rows(m))
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    result = w.tap(m, LABEL)

    assert result.toast == UNAVAILABLE and (w.chat.msgs[m].text, w.rows(m)) == before


def test_processing_page_press_during_a_server_failure_toasts_and_keeps_the_screen():
    w, m = processing(*waiting())
    before = (w.chat.msgs[m].text, w.rows(m))
    w.api.errors["list_videos"] = api_error("api_unavailable", 0)

    result = w.tap(m, NEXT)

    assert result.toast == UNAVAILABLE and (w.chat.msgs[m].text, w.rows(m)) == before


def test_processing_list_asks_only_for_the_current_users_videos():
    w, m = processing(*waiting(7), uid=OTHER)
    w.tap(m, NEXT)
    w.tap(m, "#6")

    w.tap(m, BACK[0])

    assert w.api.calls and {c[1] for c in w.api.calls} == {OTHER}


def statuses_sent(**kw) -> list[str]:
    seen = []

    async def handler(request):
        seen.extend(request.query.getall("status", []))
        return web.json_response({"items": [], "total": 0})

    call_client(handler, lambda c: c.list_videos(321, 5, **kw))
    return seen


@pytest.mark.parametrize(
    "kw,expected",
    [({"status": ["pending", "processing"]}, ["pending", "processing"]),
     ({"status": ["pending"]}, ["pending"]),
     ({"offset": 5, "status": ["pending", "processing"]}, ["pending", "processing"]),
     ({"status": "error"}, ["error"]),
     ({"status": None}, [])],
    ids=["two", "list_of_one", "with_offset", "string", "none"],
)
def test_api_client_list_videos_repeats_the_status_parameter(kw, expected):
    assert statuses_sent(**kw) == expected
