"""Button labels shared by the test_bot_ux_c_* files."""

from unit.test_bot_ux_a_base import VID

AGAIN = "Написать заново"


def to_video(vid: int = VID) -> str:
    return f"◀ К видео #{vid}"
