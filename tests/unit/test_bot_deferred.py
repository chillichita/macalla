"""The queue of links that a rate limit refused."""

import asyncio

import pytest
from bot_support import ALLOWED, api_error
from conftest import FakeQueue, FakeStore

TT = "https://www.tiktok.com/@u/video/"


class Api(FakeQueue):
    def __init__(self, *results):
        self.results, self.posted = list(results), []

    async def post_link(self, tg, url):
        self.posted.append(url)
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def get_settings(self, tg):
        return {"language": "ru"}


class Bot:
    def __init__(self):
        self.texts = []

    async def send_message(self, chat_id, text, **kw):
        self.texts.append(text)


def result(vid=1, status="pending", duplicate=False, requeued=False):
    return {"id": vid, "status": status, "duplicate": duplicate, "requeued": requeued}


def post(api, *urls):
    from app.bot import deferred

    store, bot = FakeStore(), Bot()
    asyncio.run(api.defer_links(ALLOWED, list(urls)))
    wait = asyncio.run(deferred.post_next(bot, api, store, ALLOWED))
    return wait, api.deferred[ALLOWED], bot.texts


def test_the_oldest_link_is_posted_and_leaves_the_queue():
    api = Api(result())

    wait, left, texts = post(api, TT + "1", TT + "2")

    assert api.posted == [TT + "1"] and wait is None and left == [TT + "2"] and texts == []


@pytest.mark.parametrize(
    "error,wait",
    [(api_error("rate_limited", 429, retry_after=23), 23), (api_error("api_unavailable", 0), 60),
     (api_error("queue_unavailable", 503), 60)],
    ids=["rate_limit", "api_down", "queue_down"],
)
def test_a_link_that_can_succeed_later_stays_first(error, wait):
    waited, left, texts = post(Api(error), TT + "1", TT + "2")

    assert waited == wait and left == [TT + "1", TT + "2"] and texts == []


def test_a_bad_link_is_dropped_and_named_to_the_user():
    wait, left, texts = post(Api(api_error("photo_unsupported")), TT + "1")

    assert wait is None and left == []
    (text,) = texts
    assert "фото" in text and text.endswith(TT + "1")


def test_a_link_of_a_finished_video_is_answered_because_no_card_will_follow():
    _, left, texts = post(Api(result(5, "done", duplicate=True)), TT + "1")

    assert left == [] and "#5" in texts[0]


def test_voice_files_stay_off_the_disk(compose):
    assert compose["services"]["fast-worker"]["tmpfs"] == ["/tmp"]


def test_the_client_asks_the_api_for_the_queue():
    from app.bot.api_client import ApiClient

    sent = []

    class Client(ApiClient):
        async def request(self, method, path, telegram_id, **kw):
            sent.append((method, path, kw.get("json")))
            return {"item": None}

    async def go():
        client = Client("http://api", "key")
        await client.defer_links(1, ["a"])
        await client.first_link(1)
        await client.drop_link(1, 7)

    asyncio.run(go())

    assert sent == [("POST", "/api/deferred", {"urls": ["a"]}), ("GET", "/api/deferred", None),
                    ("DELETE", "/api/deferred/7", None)]


def test_links_the_api_could_not_queue_are_not_promised():
    from app.bot import batch

    class Down:
        async def post_link(self, tg, url):
            raise api_error("rate_limited", 429, retry_after=5)

        async def defer_links(self, tg, urls):
            raise api_error("api_unavailable", 0)

    r = asyncio.run(batch._accept(Down(), FakeStore(), ALLOWED, [TT + "1", TT + "2"]))

    assert r["rest"] == [] and r["failed"] == 2


@pytest.mark.parametrize("code", ["resolve_failed", "internal_error"])
def test_a_link_that_keeps_failing_stops_holding_back_the_queue(code):
    from app.bot import deferred

    store, bot = FakeStore(), Bot()
    api = Api(*[api_error(code, 500)] * deferred.MAX_TRIES)

    async def go():
        await api.defer_links(ALLOWED, [TT + "bad-" + code])
        return [await deferred.post_next(bot, api, store, ALLOWED) for _ in range(deferred.MAX_TRIES)]

    waits = asyncio.run(go())

    assert waits == [60] * (deferred.MAX_TRIES - 1) + [None]
    assert api.deferred[ALLOWED] == []
    assert bot.texts[0].endswith(TT + "bad-" + code)


def test_a_requeued_video_forgets_the_message_of_its_earlier_attempt():
    from app.bot import deferred

    store, bot = FakeStore(), Bot()
    api = Api(result(5, duplicate=True, requeued=True))

    async def go():
        await store.set_msg(5, ALLOWED, 2)
        await api.defer_links(ALLOWED, [TT + "1"])
        await deferred.post_next(bot, api, store, ALLOWED)
        return await store.get_msg(ALLOWED, 5)

    assert asyncio.run(go()) is None


def test_drain_leaves_a_limited_user_alone_and_survives_a_crash(monkeypatch):
    from app.bot import deferred
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    calls, now = [], [0.0]

    async def post_next(bot, api, store, tg):
        calls.append(now[0])
        if len(calls) == 1:
            raise RuntimeError("redis down")
        return 100.0

    class Stop(Exception):
        pass

    async def sleep(_):
        now[0] += 50
        if now[0] > 200:
            raise Stop

    monkeypatch.setattr(deferred, "post_next", post_next)
    with pytest.raises(Stop):
        asyncio.run(deferred.drain(None, None, None, sleep=sleep, clock=lambda: now[0]))

    # A crash waits 60 s, a limit as long as it says.
    assert calls == [0, 100, 200]


def test_a_failing_link_waits_behind_the_others():
    _, left, texts = post(Api(api_error("resolve_failed", 502)), TT + "1", TT + "2")

    assert left == [TT + "2", TT + "1"] and texts == []


@pytest.mark.parametrize(
    "outcome", [api_error("photo_unsupported"), result(5, "error", duplicate=True)], ids=["refused", "known_video"])
def test_a_link_stays_until_its_owner_has_been_told(outcome):
    from app.bot import deferred

    class Silent(Bot):
        async def send_message(self, chat_id, text, **kw):
            raise OSError("telegram down")

    api = Api(outcome)

    async def go():
        await api.defer_links(ALLOWED, [TT + "1"])
        return await deferred.post_next(Silent(), api, FakeStore(), ALLOWED)

    assert asyncio.run(go()) == 60 and api.deferred[ALLOWED] == [TT + "1"]


def test_a_known_failed_video_is_named_as_failed():
    _, left, texts = post(Api(result(5, "error", duplicate=True)), TT + "1")

    assert left == [] and "#5" in texts[0]


def test_links_over_the_minute_limit_are_stored_before_any_is_posted():
    from app.bot import batch

    stored_at_first_post = []

    class Many(FakeQueue):
        async def post_link(self, tg, url):
            stored_at_first_post.append(len(self.deferred.get(tg, [])))
            return result(int(url.rsplit("/", 1)[1]))

    api = Many()
    r = asyncio.run(batch._accept(api, FakeStore(), ALLOWED, [TT + str(i) for i in range(25)]))

    assert stored_at_first_post == [15] * 10 and r["rest"] == [TT + str(i) for i in range(10, 25)]
