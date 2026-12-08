import asyncio

from aiogram.methods import AnswerCallbackQuery

from app.bot.store import Store
from unit.test_bot_wiring import _settings, button, feed, setup  # noqa: F401


class Strings:
    def __init__(self):
        self.data = {}

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def exists(self, key):
        return int(key in self.data)


def test_two_users_with_the_same_video_number_do_not_share_bot_keys():
    async def go():
        store = Store(Strings())
        await store.set_msg(1, 111, 5)
        await store.set_batch(111, 1)
        return await store.get_msg(222, 1), await store.in_batch(222, 1), await store.get_msg(111, 1)

    assert asyncio.run(go()) == (None, False, (111, 5))


def test_a_button_of_the_old_numbering_only_says_that_it_is_out_of_date():
    dp, bot, api, calls = setup()

    feed(dp, bot, button("m:dl:4:0"))

    (only,) = calls
    assert isinstance(only, AnswerCallbackQuery) and "устарела" in only.text and only.show_alert
    assert api.get_video.await_count == 0
