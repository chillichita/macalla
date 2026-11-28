import html

DEFAULT_LANG = "ru"

# parse_mode is HTML: templates are trusted, and t() escapes every str value that is not Raw.
MESSAGES: dict[str, dict[str, str]] = {
    "ru": {
        "help": (
            "Пришлите ссылку на видео TikTok (можно несколько в одном сообщении), и я добавлю его в архив.\n\n"
            "/search текст: поиск\n/archive: архив\n/list: последние видео текстом\n"
            "/tag id +тег -тег: теги (многословный в кавычках: +\"два слова\")\n"
            "/note id текст: заметка (/note id - стирает)\n/delete id: удалить\n/retry id: повторить обработку"
        ),
        "home_title": "<b>Macalla</b>",
        "home_body": "<blockquote>Пришлите ссылку на TikTok. Я переведу ролик в текст, сделаю резюме и теги.</blockquote>",
        "home_meta": "<i>В архиве {n} {word}</i>",
        "home_meta_empty": "<i>Архив пока пуст</i>",
        "how_title": "<b>Как это работает</b>",
        "how_body": (
            "1. Пришлите ссылку на видео TikTok.\n2. Я скачаю ролик и распознаю речь.\n"
            "3. Сделаю резюме и теги.\n4. Найдёте ролик по слову из резюме, текста или заметки."
        ),
        "how_meta": "<i>До {max} ссылок в сообщении. Видео не храню, только текст.</i>",
        "find_prompt": "<b>Найти</b>\nЧто ищем? Напишите слово.",
        "find_meta": "<i>Ищу по названию, резюме, тексту ролика, тегам и заметкам</i>",
        "plural_record": "запись|записи|записей",
        "plural_link": "ссылка|ссылки|ссылок",
        "results_head_q": "По запросу «{q}»: {total}",
        "results_head_all": "Архив: {total}",
        "results_shown": "Показано {a}–{b} из {total}",
        "results_none": "Ничего не найдено. Попробуйте другое слово.",
        "results_empty_archive": "Пока пусто. Сначала пришлите ссылку на TikTok.",
        "searching": "Ищу…",
        "accepted": "<b>Принято #{id}</b>\nОбрабатываю…\n<i>Скачиваю, распознаю речь, пишу резюме</i>",
        "accepted_lead": "<i>Принято #{id}</i>",
        "dup_lead": "<i>Уже сохранено #{id}</i>",
        "dup_error": "<b>Ошибка обработки #{id}</b>",
        "card_edited": "изменено вами",
        "card_transcript": "<b>Текст ролика</b>",
        "tags_screen": "<b>Теги #{id}</b>\nНажмите тег, чтобы убрать или вернуть его.\n<i>Сохраняется сразу. На видео не больше 10 тегов.</i>",
        "tags_screen_empty": "<b>Теги #{id}</b>\nТегов пока нет.\n<i>Сохраняется сразу. На видео не больше 10 тегов.</i>",
        "toast_tag_removed": "Тег «{tag}» убран",
        "toast_tag_restored": "Тег «{tag}» возвращён",
        "toast_tag_limit": "На видео не больше 10 тегов",
        "toast_gone": "Запись уже удалена",
        "toast_deleted": "Удалено #{id}",
        "toast_delete_cancel": "Удаление отменено",
        "toast_retried": "Поставлено на повторную обработку",
        "toast_retry_limit": "Лимит повторов исчерпан",
        "toast_error": "Не получилось, попробуйте позже",
        "gone": "Удалено #{id}",
        "delete_preview": "<b>Удалить #{id}?</b>\n<blockquote>{preview}</blockquote>\n<i>Тегов: {tags}. Заметка: {note}.</i>\nДействие необратимо: теги и заметка исчезнут вместе с записью.",
        "note_yes": "есть",
        "note_no": "нет",
        "note_ask": "Напишите текст заметки для #{id}.\n<i>Жду {s} секунд</i>",
        "tag_ask": "Напишите новый тег для #{id}. Несколько тегов через запятую.\n<i>Жду {s} секунд</i>",
        "note_timeout": "Заметка не сохранена: время ожидания вышло.",
        "note_cancel": "Заметка не сохранена: отменено.",
        "note_link": "Заметка не сохранена: вы прислали ссылку, сохраняю её как новый ролик.",
        "note_got": "Заметка для #{id} получена.",
        "tag_timeout": "Тег не добавлен: время ожидания вышло.",
        "tag_cancel": "Тег не добавлен: отменено.",
        "tag_link": "Тег не добавлен: вы прислали ссылку, сохраняю её как новый ролик.",
        "tag_got": "Тег для #{id} получен.",
        "mode_gone": "Запись #{id} удалена, ввод отменён.",
        "note_saved": "Заметка сохранена для #{id}",
        "tags_added": "Добавлено к #{id}: {tags}",
        "cmd_usage_tag": "Формат: /tag 5 +тег -тег. Проще кнопкой «Теги» под карточкой.",
        "batch_progress": "<b>Пачка: {n} {word}</b>\nОбработано {k} из {n}\n{bar}",
        "batch_done": "<b>Готово: сохранено {ok} из {n}</b>",
        "batch_errors": "Ошибок: {n}",
        "batch_line_ok": "#{id} {title}",
        "untitled": "без названия",
        "batch_line_err": "#{id} не получилось: {reason}",
        "batch_dups": "Уже были в архиве: {ids}",
        "batch_unsupported": "Другие площадки, пока не поддерживаются: {n}",
        "batch_not_tiktok": "Не ссылки TikTok: {n}",
        "batch_photo": "Посты с фото, пока не поддерживаются: {n}",
        "batch_unfinished": "Ещё обрабатываются: {ids}. Карточки придут отдельно.",
        "batch_rate_limited": "Принято {ok} из {n} ссылок. Остальные пришлите через {seconds} с:",
        "btn_tags": "Теги",
        "btn_note": "Заметка",
        "btn_tiktok": "В TikTok ↗",
        "btn_more": "⋯",
        "btn_less": "✕",
        "btn_delete": "Удалить",
        "btn_retry": "Повторить",
        "btn_cancel": "Отмена",
        "btn_back": "◀ Назад",
        "btn_done": "◀ Готово",
        "btn_add_tag": "+ Добавить тег",
        "btn_find": "Найти",
        "btn_how": "Как это работает",
        "btn_prev": "◀ Раньше",
        "btn_next": "Ещё ▶",
        "btn_to_results": "◀ К результатам",
        "menu_start": "Главная",
        "menu_search": "Найти ролик",
        "menu_archive": "Открыть архив",
        "cmd_usage_search": "Формат: /search текст",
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
        # The word the user types to confirm /delete; keep it equal to the one in cmd_delete_confirm.
        "cmd_delete_confirm_word": "да",
        "cmd_delete_note_mark": ", есть заметка",
        "cmd_note_set": "Заметка к #{id} сохранена",
        "cmd_note_cleared": "Заметка к #{id} стёрта",
        "cmd_tags_now": "Теги #{id}: {tags}",
        "cmd_tags_none": "У #{id} нет тегов",
        "cmd_empty_search": "Ничего не найдено",
        "cmd_empty_list": "Архив пуст",
        "cmd_shown": "Показано {n} из {total}",
        "link_new": "Принято #{id}",
        "link_in_progress": "Уже в обработке #{id}",
        "link_done": "Уже в архиве #{id}",
        "link_requeued": "Уже в архиве #{id}, поставлено на повторную обработку",
        "link_error": "Ошибка обработки #{id}",
        "link_unsupported": "Пока не поддерживается: YouTube и Instagram",
        "err_bad_link": "Не похоже на ссылку на видео TikTok. В приложении: «Поделиться» → «Копировать ссылку», и пришлите её сюда",
        "err_photo": "Посты с фото пока не поддерживаются",
        "err_resolve": "Не удалось раскрыть ссылку. Пришлите её ещё раз через минуту",
        "err_unavailable": "Сервис временно недоступен. Пришлите ссылку ещё раз через пару минут",
        "err_internal": "Что-то пошло не так. Попробуйте ещё раз, а если повторяется, сообщите администратору",
        "rate_limited": "Лимит запросов. Подождите {seconds} с и пришлите остальные ссылки ({left} шт.)",
        "card_head": "<b>#{id}</b> <b>{title}</b>",
        "card_head_notitle": "<b>#{id}</b>",
        "card_meta_error": "<i>Не удалось обработать: {reason}</i>",
        "card_no_speech": "<i>Речи в видео нет, резюме по описанию</i>",
        "card_no_speech_empty": "<i>Речи в видео нет, описания тоже нет: резюме не из чего составить</i>",
        "card_in_progress": "<i>Ещё обрабатывается. Когда закончу, пришлю результат.</i>",
        "card_tags": "{tags}",
        "card_note": "Заметка: {note}",
        "card_err_download_failed": "не удалось скачать видео",
        "card_err_transcribe_timeout": "распознавание речи заняло слишком много времени",
        "card_err_llm_error": "не удалось составить резюме",
        "card_err_queue_unavailable": "сервис обработки временно недоступен",
        "card_err_internal_error": "внутренняя ошибка",
        "card_err_timeout": "обработка заняла слишком много времени",
        "card_err_too_long": "ролик слишком длинный",
        "card_err_too_large": "файл ролика слишком большой",
        "card_err_audio_failed": "не удалось извлечь звук",
        "card_err_transcribe_failed": "не удалось распознать речь",
        "card_err_unknown": "неизвестная ошибка",
        "dropped": "Обработаны первые {max}, остальные ссылки ({dropped} шт.) отброшены: пришлите их отдельным сообщением",
    },
}


class Raw(str):
    pass


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def t(lang: str | None, key: str, **kw) -> str:
    tpl = (MESSAGES.get(lang) or MESSAGES[DEFAULT_LANG]).get(key) or MESSAGES[DEFAULT_LANG][key]
    return tpl.format(**{k: esc(v) if isinstance(v, str) and not isinstance(v, Raw) else v for k, v in kw.items()})


# Telegram limits a message to 4096 UTF-16 units, counted here on the escaped text.
CARD_MAX = 4096
# Keep this in step with every code the worker and the API write to error_reason.
ERR_CODES = ("download_failed", "too_long", "too_large", "audio_failed", "transcribe_failed", "transcribe_timeout",
             "llm_error", "queue_unavailable", "internal_error", "timeout")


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
    """Return the Russian plural form for n from a 'one|few|many' string."""
    one, few, many = forms.split("|")
    n10, n100 = n % 10, n % 100
    return one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many


def hashtag(name: str) -> str:
    return "#" + "_".join(name.split())


# Cut fields before escaping, so that a cut never lands inside an HTML entity.
def _card(lang: str | None, v: dict, div: int, lead: str | None) -> str:
    n = lambda base: max(base // div, 2)  # noqa: E731
    title, vid = v.get("title"), v["id"]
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
    if ok:
        if v.get("error_reason") == "no_speech":
            lines.append(t(lang, "card_no_speech" if v.get("ai_summary") else "card_no_speech_empty"))
        if v.get("ai_summary"):
            lines.append(f"<blockquote>{esc(cut(v['ai_summary'], n(1500)))}</blockquote>")
    elif v.get("status") in ("pending", "processing"):
        lines.append(t(lang, "card_in_progress"))
    else:
        code = v.get("error_reason") if v.get("error_reason") in ERR_CODES else "unknown"
        lines.append(t(lang, "card_meta_error", reason=Raw(t(lang, f"card_err_{code}"))))
    tags = [cut(x, n(32)) for x in (v.get("ai_tags") or []) + (v.get("user_tags") or [])][:10]
    if tags:
        lines.append(t(lang, "card_tags", tags=Raw(" ".join(esc(hashtag(x)) for x in tags))))
    if ok and v.get("transcript"):
        lines.append(f"<blockquote expandable>{t(lang, 'card_transcript')}\n{esc(cut(v['transcript'], n(2000)))}</blockquote>")
    if v.get("user_note"):
        lines.append(t(lang, "card_note", note=cut(v["user_note"], n(500))))
    return "\n".join(lines)


def card_text(lang: str | None, video: dict, lead: str | None = None) -> str:
    for div in (1, 2, 4, 8, 16, 32, 64):
        text = _card(lang, video, div, lead)
        if tg_len(text) <= CARD_MAX:
            break
    return text
