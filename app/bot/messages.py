"""All bot texts by language code. parse_mode is HTML: t() escapes every str value, templates are trusted."""
import html

DEFAULT_LANG = "ru"

MESSAGES: dict[str, dict[str, str]] = {
    "ru": {
        "help": (
            "Пришлите ссылку на видео TikTok (можно несколько в одном сообщении), и я добавлю его в архив.\n\n"
            "/search текст: поиск\n/list: последние видео\n"
            "/tag id +тег -тег: теги (многословный в кавычках: +\"два слова\")\n"
            "/note id текст: заметка (/note id - стирает)\n/delete id: удалить\n/retry id: повторить обработку"
        ),
        "cmd_usage_search": "Формат: /search текст",
        "cmd_usage_tag": "Формат: /tag id +тег -тег (многословный тег в кавычках: +\"два слова\")",
        "cmd_usage_note": "Формат: /note id текст (/note id - стирает заметку)",
        "cmd_usage_delete": "Формат: /delete id",
        "cmd_usage_retry": "Формат: /retry id",
        "cmd_note_too_long": "Заметка слишком длинная (максимум 4000 символов)",
        "cmd_not_found": "Видео #{id} не найдено",
        "cmd_retry_limit": "Лимит повторов для #{id} исчерпан",
        "cmd_not_retryable": "Повторить можно только видео с ошибкой (#{id})",
        "cmd_invalid_tags": "Не удалось изменить теги: имя длиннее 32 символов, тег и в +, и в -, или больше 10 тегов на видео",
        "cmd_bad_query": "Запрос отклонён: слишком длинный текст, тег или слишком много тегов",
        "cmd_rate_limited": "Лимит запросов. Подождите {seconds} с",
        "cmd_retried": "Видео #{id} поставлено на повторную обработку",
        "cmd_deleted": "Удалено #{id}",
        "cmd_delete_confirm": "Удалить #{id}{what}, тегов: {tags}{note}? Подтвердите: /delete {id} да",
        "cmd_note_set": "Заметка к #{id} сохранена",
        "cmd_note_cleared": "Заметка к #{id} стёрта",
        "cmd_tags_now": "Теги #{id}: {tags}",
        "cmd_tags_none": "У #{id} нет тегов",
        "cmd_empty_search": "Ничего не найдено",
        "cmd_empty_list": "Архив пуст",
        "cmd_shown": "Показано {n} из {total}",
        "card_retry_hint": "Повторить: /retry {id}",
        "link_new": "Принято #{id}",
        "link_in_progress": "Уже в обработке #{id}",
        "link_done": "Уже в архиве #{id}",
        "link_requeued": "Уже в архиве #{id}, поставлено на повторную обработку",
        "link_error": "Ошибка обработки #{id}",
        "link_unsupported": "Пока не поддерживается: YouTube и Instagram",
        "err_bad_link": "Не похоже на ссылку на видео TikTok",
        "err_resolve": "Не удалось раскрыть ссылку, попробуйте позже",
        "err_unavailable": "Сервис временно недоступен, попробуйте позже",
        "err_internal": "Внутренняя ошибка",
        "rate_limited": "Лимит запросов. Подождите {seconds} с и пришлите остальные ссылки ({left} шт.)",
        "card_head": "{icon} #{id} <b>{title}</b>",
        "card_head_notitle": "{icon} #{id}",
        "card_meta_error": "Не удалось обработать: {reason}",
        "card_no_speech": "Речи в видео нет, резюме по описанию",
        "card_tags": "Теги: {tags}",
        "card_note": "Заметка: {note}",
        "card_err_download_failed": "не удалось скачать видео",
        "card_err_transcribe_timeout": "распознавание речи заняло слишком много времени",
        "card_err_llm_error": "не удалось составить резюме",
        "card_err_queue_unavailable": "сервис обработки временно недоступен",
        "card_err_internal_error": "внутренняя ошибка",
        "card_err_unknown": "неизвестная ошибка",
        "dropped": "Обработаны первые {max}, остальные ссылки ({dropped} шт.) отброшены: пришлите их отдельным сообщением",
    },
}


class Raw(str):
    """An already escaped fragment: t() inserts it as is."""


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def t(lang: str | None, key: str, **kw) -> str:
    tpl = (MESSAGES.get(lang) or MESSAGES[DEFAULT_LANG]).get(key) or MESSAGES[DEFAULT_LANG][key]
    return tpl.format(**{k: esc(v) if isinstance(v, str) and not isinstance(v, Raw) else v for k, v in kw.items()})


CARD_MAX = 4096  # Telegram message limit, counted on the escaped text
_ERR_CODES = ("download_failed", "transcribe_timeout", "llm_error", "queue_unavailable", "internal_error")


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(n - 1, 1)].rstrip() + "…"


def _card(lang: str | None, v: dict, div: int) -> str:
    """Fields are cut before escaping (never inside an entity); div shrinks every limit."""
    n = lambda base: max(base // div, 2)  # noqa: E731
    title, vid = v.get("title"), v["id"]
    ok = v.get("status") == "done"
    icon = "✅" if ok else "❌"
    head = t(lang, "card_head", icon=icon, id=vid, title=_cut(title, n(200))) if title else t(lang, "card_head_notitle", icon=icon, id=vid)
    lines = [head]
    meta = []
    if v.get("author"):
        meta.append(_cut(v["author"], n(100)))
    if v.get("duration_sec") is not None:
        meta.append(f"{v['duration_sec'] // 60}:{v['duration_sec'] % 60:02d}")
    if meta:
        lines.append(esc(" · ".join(meta)))
    if ok:
        if v.get("error_reason") == "no_speech":
            lines.append(t(lang, "card_no_speech"))
        if v.get("ai_summary"):
            lines.append(esc(_cut(v["ai_summary"], n(1500))))
    else:
        code = v.get("error_reason") if v.get("error_reason") in _ERR_CODES else "unknown"
        lines.append(t(lang, "card_meta_error", reason=Raw(t(lang, f"card_err_{code}"))))
        lines.append(t(lang, "card_retry_hint", id=vid))
    tags = [_cut(x, n(32)) for x in (v.get("ai_tags") or []) + (v.get("user_tags") or [])][:10]
    if tags:
        lines.append(t(lang, "card_tags", tags=Raw(", ".join(esc(x) for x in tags))))
    if v.get("user_note"):
        lines.append(t(lang, "card_note", note=_cut(v["user_note"], n(500))))
    lines.append(esc(_cut(v["url"], n(300))))
    return "\n".join(lines)


def card_text(lang: str | None, video: dict) -> str:
    for div in (1, 2, 4, 8, 16, 32, 64):
        text = _card(lang, video, div)
        if len(text) <= CARD_MAX:
            break
    return text
