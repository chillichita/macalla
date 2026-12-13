"""Photo-post links in URL parsing and bot replies, and the search hint that names the title."""

import pytest
from bot_support import ALLOWED, api_error
from conftest import FakeStore

from app.api import urls
from app.api.errors import ApiError
from unit import test_api_urls as url_fakes
from unit.test_bot_handlers import (
    TT,
    link_result,
    make_api,
    make_message,
    run_text,
    sent,
)
from unit.test_bot_ux import Bot, run_batch, video

PHOTO_ID = "7300000000000000002"
PHOTO = f"https://www.tiktok.com/@alice/photo/{PHOTO_ID}"
SHORT = url_fakes.SHORT

ERR_PHOTO = "❗ Посты с фото пока не поддерживаются"
BATCH_PHOTO = "Посты с фото, пока не поддерживаются: {}"

opener = url_fakes.opener


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "allowed_user_ids", [ALLOWED])
    # Single-link tests must not be routed to a batch; batch tests call batch.run directly.
    monkeypatch.setattr(settings, "bot_batch_threshold", 100)
    monkeypatch.setattr(settings, "bot_edit_interval", 0)


def api_err(call, *a, **kw) -> ApiError:
    with pytest.raises(ApiError) as e:
        call(*a, **kw)
    return e.value


def no_network(url):
    raise AssertionError(f"resolver must not be called for {url}")


# URL parsing


@pytest.mark.parametrize("url", [
    PHOTO,
    PHOTO + "/",
    PHOTO + "?_r=1&utm_source=x",
    PHOTO + "#frag",
    f"https://m.tiktok.com/@bob.x_y/photo/{PHOTO_ID}",
    f"https://tiktok.com/@alice/photo/{PHOTO_ID}",
    f"https://www.tiktok.com/@/photo/{PHOTO_ID}",
])
def test_parse_video_photo_path_is_422_photo_unsupported(url):
    e = api_err(urls.parse_video, url)

    assert (e.status, e.code) == (422, "photo_unsupported")


@pytest.mark.parametrize("url", [
    "https://www.tiktok.com/@alice/photo",
    "https://www.tiktok.com/@alice/photo/",
    "https://www.tiktok.com/@alice/photo/abc",
    f"https://www.tiktok.com/@alice/photo/{PHOTO_ID}abc",
    f"https://www.tiktok.com/@alice/photo/{PHOTO_ID}/extra",
    f"https://www.tiktok.com/@alice/photos/{PHOTO_ID}",
    f"https://www.tiktok.com/photo/{PHOTO_ID}",
    f"https://www.tiktok.com/alice/photo/{PHOTO_ID}",
])
def test_parse_video_photo_lookalike_path_stays_invalid_url(url):
    e = api_err(urls.parse_video, url)

    assert (e.status, e.code) == (422, "invalid_url")


def test_validate_and_hash_direct_photo_link_is_photo_unsupported_without_network():
    e = api_err(urls.validate_and_hash, PHOTO, resolve=no_network)

    assert (e.status, e.code) == (422, "photo_unsupported")


@pytest.mark.parametrize("final", [
    PHOTO,
    f"https://www.tiktok.com/@/photo/{PHOTO_ID}?_r=1&utm_source=short_fallback",
])
def test_validate_and_hash_short_link_resolving_to_photo_is_photo_unsupported(final):
    e = api_err(urls.validate_and_hash, SHORT, resolve=lambda u: final)

    assert (e.status, e.code) == (422, "photo_unsupported")


@pytest.mark.parametrize("url", [
    f"https://evil.example/@alice/photo/{PHOTO_ID}",
    f"https://tiktok.com.evil.com/@alice/photo/{PHOTO_ID}",
])
def test_validate_and_hash_photo_path_on_foreign_host_is_invalid_url(url):
    e = api_err(urls.validate_and_hash, url, resolve=no_network)

    assert (e.status, e.code) == (422, "invalid_url")


@pytest.mark.parametrize("target", [
    PHOTO,
    f"https://www.tiktok.com/@/photo/{PHOTO_ID}?_r=1",
])
def test_resolve_short_link_redirect_to_photo_is_photo_unsupported(opener, target):
    opener({SHORT: url_fakes.redirect(target)})

    e = api_err(urls.resolve_short_link, SHORT)

    assert (e.status, e.code) == (422, "photo_unsupported")


def test_resolve_short_link_photo_behind_intermediate_hop_is_photo_unsupported(opener):
    mid = "https://vt.tiktok.com/ZT9/"
    opener({SHORT: url_fakes.redirect(mid), mid: url_fakes.redirect(PHOTO)})

    e = api_err(urls.resolve_short_link, SHORT)

    assert (e.status, e.code) == (422, "photo_unsupported")


def test_resolve_short_link_photo_found_by_get_after_head_405_is_photo_unsupported(
    opener,
):
    opener({SHORT: {"HEAD": ("status", 405), "GET": url_fakes.redirect(PHOTO)}})

    e = api_err(urls.resolve_short_link, SHORT)

    assert (e.status, e.code) == (422, "photo_unsupported")


def test_validate_and_hash_real_resolver_short_link_to_photo_is_photo_unsupported(
    opener,
):
    o = opener({SHORT: url_fakes.redirect(PHOTO)})

    e = api_err(urls.validate_and_hash, SHORT, resolve=urls.resolve_short_link)

    assert (e.status, e.code) == (422, "photo_unsupported")
    assert o.hosts() <= urls.ALLOWED_HOSTS


def test_validate_and_hash_photo_error_message_does_not_echo_the_link():
    e = api_err(urls.validate_and_hash, PHOTO, resolve=no_network)

    assert e.code == "photo_unsupported" and e.message
    assert all(s not in e.message for s in ("alice", PHOTO_ID, "tiktok.com"))


# Bot texts


def test_messages_err_photo_has_the_agreed_text():
    from app.bot.messages import t

    assert t("ru", "err_photo") == ERR_PHOTO


def test_messages_batch_photo_has_the_agreed_text_with_count():
    from app.bot.messages import t

    assert t("ru", "batch_photo", n=3) == BATCH_PHOTO.format(3)


def test_messages_find_meta_names_the_title():
    from app.bot.messages import t

    expected = "<i>Ищу по названию, автору, резюме, тексту видео, тегам и заметкам</i>"
    assert t("ru", "find_meta") == expected


# Bot, single link


@pytest.mark.parametrize("url", [PHOTO, TT + "ZMphoto/"], ids=["direct", "short"])
def test_on_text_photo_link_replies_that_photo_posts_are_unsupported(url):
    msg, api = make_message(url), make_api([api_error("photo_unsupported")])

    run_text(msg, api)

    assert [c.args[1] for c in api.post_link.await_args_list] == [url]
    assert sent(msg) == [ERR_PHOTO]


def test_on_text_photo_link_between_videos_does_not_stop_the_others():
    msg = make_message(f"{TT}a {TT}p {TT}c")
    api = make_api([link_result(51), api_error("photo_unsupported"), link_result(53)])

    run_text(msg, api)

    out = sent(msg)
    assert api.post_link.await_count == 3 and len(out) == 3
    assert "51" in out[0] and out[1] == ERR_PHOTO and "53" in out[2]


# Bot, batch


class BatchApi:
    """Replay a url -> link result or error mapping over a fixed set of videos."""

    def __init__(self, results, videos=()):
        self.results = results
        self.videos = {v["id"]: v for v in videos}
        self.marked = []

    async def post_link(self, tg, url):
        r = self.results[url]
        if isinstance(r, Exception):
            raise r
        return r

    async def get_video(self, tg, vid):
        return dict(self.videos[vid])

    async def mark_notified(self, tg, vid):
        self.marked.append(vid)


def batch_summary(api, links):
    store, bot = FakeStore(), Bot()
    run_batch(api, store, bot, links)
    assert store.batch == set()
    return bot.edits[-1]["text"]


def two_videos_and_two_photos():
    photo_short = TT + "ZMphoto/"
    links = [TT + "a", PHOTO, photo_short, TT + "b"]
    api = BatchApi(
        {
            TT + "a": link_result(11),
            PHOTO: api_error("photo_unsupported"),
            photo_short: api_error("photo_unsupported"),
            TT + "b": link_result(12),
        },
        [video(11, title="Борщ"), video(12, title="Суп")],
    )
    return api, links


def test_batch_photo_links_are_counted_on_their_own_line():
    api, links = two_videos_and_two_photos()

    final = batch_summary(api, links)

    assert BATCH_PHOTO.format(2) in final.splitlines()


def test_batch_photo_links_are_not_reported_as_not_tiktok_or_errors():
    api, links = two_videos_and_two_photos()

    final = batch_summary(api, links)

    assert BATCH_PHOTO.format(2) in final
    assert "Не ссылки на видео" not in final and "Ошибок" not in final


def test_batch_photo_link_does_not_stop_the_videos_after_it():
    api, links = two_videos_and_two_photos()

    final = batch_summary(api, links)

    assert BATCH_PHOTO.format(2) in final
    assert "#11 Борщ" in final and "#12 Суп" in final
    assert sorted(api.marked) == [11, 12]


def test_batch_photo_not_tiktok_and_failed_video_are_counted_separately():
    bad = "https://example.com/bad"
    api = BatchApi(
        {
            TT + "a": link_result(11),
            TT + "e": link_result(12),
            PHOTO: api_error("photo_unsupported"),
            bad: api_error("host_not_allowed"),
        },
        [
            video(11, title="Борщ"),
            video(12, status="error", error_reason="download_failed"),
        ],
    )

    final = batch_summary(api, [TT + "a", TT + "e", PHOTO, bad])

    lines = final.splitlines()
    assert BATCH_PHOTO.format(1) in lines
    assert "Не ссылки на видео: 1" in lines and "❗ Ошибок: 1" in lines


def test_batch_of_only_photo_links_reports_all_of_them_and_marks_nothing():
    links = [f"https://www.tiktok.com/@alice/photo/{i}" for i in range(1, 5)]
    api = BatchApi({u: api_error("photo_unsupported") for u in links})

    final = batch_summary(api, links)

    assert BATCH_PHOTO.format(4) in final
    assert "Не ссылки на видео" not in final and "Ошибок" not in final
    assert api.marked == []


def test_batch_without_photo_links_has_no_photo_line():
    links = [TT + c for c in "abcd"]
    api = BatchApi(
        {u: link_result(i) for i, u in enumerate(links, 1)},
        [video(i, title="t") for i in range(1, 5)],
    )

    final = batch_summary(api, links)

    assert "Посты с фото" not in final
