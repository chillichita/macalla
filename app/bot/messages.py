"""All bot texts by language code. parse_mode is HTML: t() escapes every str value, templates are trusted."""
import html

DEFAULT_LANG = "ru"

MESSAGES: dict[str, dict[str, str]] = {
    "ru": {
        "help": "Пришлите ссылку на видео TikTok (можно несколько в одном сообщении), и я добавлю его в архив.",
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
        "dropped": "Обработаны первые {max}, остальные ссылки ({dropped} шт.) отброшены: пришлите их отдельным сообщением",
    },
}


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def t(lang: str | None, key: str, **kw) -> str:
    tpl = (MESSAGES.get(lang) or MESSAGES[DEFAULT_LANG]).get(key) or MESSAGES[DEFAULT_LANG][key]
    return tpl.format(**{k: esc(v) if isinstance(v, str) else v for k, v in kw.items()})
