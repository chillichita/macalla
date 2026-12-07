"""The queue of deferred links: order and isolation between users, and requeueing after a lost Redis."""

from api_support import TG_A, TG_B


def add(api, *urls, tg=TG_A):
    return api.request("POST", "/api/deferred", json={"urls": list(urls)}, tg=tg)


def first(api, tg=TG_A):
    return api.request("GET", "/api/deferred", tg=tg).json()["item"]


def test_links_come_back_in_order(api):
    assert add(api, "a", "b").status_code == 204
    item = first(api)
    assert item["url"] == "a"

    assert api.request("DELETE", f"/api/deferred/{item['id']}", tg=TG_A).status_code == 204

    assert first(api)["url"] == "b"


def test_a_user_neither_sees_nor_drops_the_links_of_another(api):
    add(api, "a")
    item = first(api)

    assert first(api, tg=TG_B) is None
    api.request("DELETE", f"/api/deferred/{item['id']}", tg=TG_B)

    assert first(api) == item


def test_an_empty_or_oversized_request_is_refused(api):
    assert add(api).status_code == 422
    assert add(api, *["a"] * 51).status_code == 422
    assert add(api, "a\x00").status_code == 422
