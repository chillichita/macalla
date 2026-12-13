import html
import math
import re
import tomllib
from contextvars import ContextVar
from pathlib import Path

from app.shared.schemas import DEFAULT_LANGUAGE, LANGUAGES, MAX_RETRIES

# The language outside any update or event, and of a key missing elsewhere.
DEFAULT_LANG = "ru"

# A message made of one of these words is answered instead of searched; a button sends the position in both tuples.
THANKS = ("спасибо", "спс", "дякую", "thanks")
GREETINGS = ("привет", "здравствуйте", "привіт", "hello", "hi")
# A voice message that starts with one of these words is run at once.
VOICE_FIND = ("найди", "найти", "покажи", "знайди", "знайти", "find", "show")
VOICE_ASK = ("спроси", "подскажи", "спитай", "запитай", "підкажи", "ask")

_TEXTS = Path(__file__).parent / "texts"
# parse_mode is HTML: templates are trusted, and t() escapes every str value that is not Raw.
MESSAGES: dict[str, dict[str, str]] = {
    code: tomllib.loads((_TEXTS / f"{code}.toml").read_text(encoding="utf-8")) for code in LANGUAGES}
# Each update and event runs in its own context, so users do not see each other's language.
_current: ContextVar[str] = ContextVar("macalla_lang", default=DEFAULT_LANG)
# A card names these languages of speech, any other one as "other".
SPOKEN = ("ru", "uk", "en", "pl", "de", "fr", "es", "it", "pt", "tr")


def lang() -> str:
    """Return the language of the update or event being handled."""
    return _current.get()


def use_lang(code: str) -> None:
    _current.set(code if code in MESSAGES else DEFAULT_LANGUAGE)


class Raw(str):
    pass


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def t(lang: str | None, key: str, **kw) -> str:
    tpl = (MESSAGES.get(lang) or MESSAGES[DEFAULT_LANG]).get(key) or MESSAGES[DEFAULT_LANG][key]
    return tpl.format(**{k: esc(v) if isinstance(v, str) and not isinstance(v, Raw) else v for k, v in kw.items()})


# Telegram limits a message to 4096 UTF-16 units; the card counts them on the escaped text.
CARD_MAX = 4096
CARD_TAGS = 5
# Keep this in step with every code the worker and the API write to error_reason.
ERR_CODES = ("download_failed", "too_long", "too_large", "audio_failed", "transcribe_failed", "transcribe_timeout",
             "llm_error", "queue_unavailable", "internal_error", "timeout", "photo_unsupported")
# Retrying these would hit the same limit again.
NO_RETRY = ("too_long", "too_large", "photo_unsupported")


def tg_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def cut(text: str, n: int, *, collapse: bool = False, rstrip: bool = True) -> str:
    """Return text shortened to n characters with an ellipsis; collapse first joins all whitespace into spaces."""
    if collapse:
        text = " ".join(text.split())
    if len(text) <= n:
        return text
    head = text[: max(n - 1, 1)]
    return (head.rstrip() if rstrip else head) + "…"


def plural(n: int, forms: str) -> str:
    """Return the plural form for n from a 'one|few|many' string, by the rules of the current language."""
    one, few, many = forms.split("|")
    if lang() == "en":
        return one if n == 1 else many
    n10, n100 = n % 10, n % 100
    return one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many


def wait_text(lang: str | None, seconds: int) -> str:
    """Return how long to wait, rounded up to minutes."""
    hours, minutes = divmod(max(math.ceil(seconds / 60), 1), 60)
    parts = [t(lang, "wait_hours", n=hours)] if hours else []
    if minutes:
        parts.append(t(lang, "wait_minutes", n=minutes))
    return " ".join(parts)


def hashtag(name: str) -> str:
    # Telegram ends a hashtag at a hyphen, so "-" is shown as "_" like a space.
    return "#" + "_".join(p for p in re.split(r"[\s-]+", name) if p)


def tag_names(v: dict) -> list[str]:
    return list(dict.fromkeys((v.get("ai_tags") or []) + (v.get("user_tags") or [])))


def can_retry(v: dict) -> bool:
    return (v.get("retry_count") or 0) < MAX_RETRIES and v.get("error_reason") not in NO_RETRY


def error_line(lang: str | None, v: dict) -> str:
    code = v.get("error_reason") if v.get("error_reason") in ERR_CODES else "internal_error"
    text = t(lang, f"card_fail_{code}")
    if code not in NO_RETRY:
        text += " " + t(lang, f"card_advice_{code}" if can_retry(v) else "card_no_retries")
    return t(lang, "card_error", text=Raw(text))


def short_reason(lang: str | None, v: dict) -> str:
    """Name the failure in a few words, for a line of a list."""
    code = v.get("error_reason") if v.get("error_reason") in ERR_CODES else "unknown"
    return t(lang, f"card_err_{code}")


_HASHTAG = re.compile(r"#\w+")
# yt-dlp gives a video without a description this title.
_NO_TITLE = re.compile(r"\s*TikTok video #\d+\s*")


def display_title(lang: str | None, v: dict) -> str | None:
    """Return the title to show, unescaped: the original without hashtags, else the model's, else one naming the author."""
    for title in (v.get("title"), v.get("ai_title")):
        if not title or _NO_TITLE.fullmatch(title):
            continue
        shown = " ".join(_HASHTAG.sub(" ", title).split())
        # Emoji or punctuation left beside the hashtags names nothing.
        if any(c.isalnum() for c in shown):
            return shown
    return t(lang, "title_by_author", author=Raw(v["author"])) if v.get("author") else None


# Cut fields before escaping, so that a cut never lands inside an HTML entity.
def _card(lang: str | None, v: dict, div: int, lead: str | None) -> str:
    n = lambda base: max(base // div, 2)  # noqa: E731
    title, vid = display_title(lang, v), v["id"]
    ok = v.get("status") == "done"
    lines = [lead] if lead else []
    lines.append(t(lang, "card_head", id=vid, title=cut(title, n(200))) if title else t(lang, "card_head_notitle", id=vid))
    meta = []
    if v.get("author"):
        meta.append(cut(v["author"], n(100)))
    if v.get("duration_sec") is not None:
        meta.append(f"{v['duration_sec'] // 60}:{v['duration_sec'] % 60:02d}")
    if v.get("edited_by_user"):
        meta.append(t(lang, "card_edited"))
    if meta:
        lines.append(f"<i>{esc(' · '.join(meta))}</i>")
    spoken = v.get("original_language")
    if spoken and v.get("error_reason") != "no_speech":
        name = t(lang, f"language_{spoken if spoken in SPOKEN else 'other'}")
        lines.append(t(lang, "card_original", name=name))
    if ok:
        flag = v.get("error_reason")
        if flag in ("no_speech", "unclear_speech"):
            lines.append(t(lang, f"card_{flag}" if v.get("ai_summary") else f"card_{flag}_empty"))
        if v.get("ai_summary"):
            lines.append(f"<blockquote>{esc(cut(v['ai_summary'], n(2000)))}</blockquote>")
    elif v.get("status") in ("pending", "processing"):
        lines.append(t(lang, "card_in_progress"))
    else:
        lines.append(error_line(lang, v))
    tags = tag_names(v)
    if tags:
        shown = " ".join(esc(hashtag(cut(x, n(32)))) for x in tags[:CARD_TAGS])
        if len(tags) > CARD_TAGS:
            shown += f" +{len(tags) - CARD_TAGS}"
        lines.append(t(lang, "card_tags", tags=Raw(shown)))
    if v.get("user_note"):
        lines.append(t(lang, "card_note", note=cut(v["user_note"], n(500))))
    return "\n".join(lines)


def card_text(lang: str | None, video: dict, lead: str | None = None) -> str:
    for div in (1, 2, 4, 8, 16, 32, 64):
        text = _card(lang, video, div, lead)
        if tg_len(text) <= CARD_MAX:
            break
    return text
