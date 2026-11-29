import html

from app.shared.schemas import MAX_RETRIES

DEFAULT_LANG = "ru"

# parse_mode is HTML: templates are trusted, and t() escapes every str value that is not Raw.
MESSAGES: dict[str, dict[str, str]] = {
    "ru": {
        "help": (
            "Пришлите ссылку на видео TikTok (можно несколько в одном сообщении), и я добавлю его в архив.\n"
            "Заметка, теги и удаление: кнопками под видео.\n\n"
            "/search слово: поиск\n/archive: архив\n/list: последние видео текстом\n"
            "/note 30, /tag 30, /delete 30, /retry 30: то же, что кнопки под видео #30"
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
        "plural_minute": "минуту|минуты|минут",
        "plural_char": "символ|символа|символов",
        "results_head_q": "По запросу «{q}»: {total}",
        "results_head_all": "Архив: {total}",
        "results_shown": "Показано {a}–{b} из {total}",
        "results_none": "Ничего не найдено. Попробуйте другое слово.",
        "results_empty_archive": "Пока пусто. Сначала пришлите ссылку на TikTok.",
        "result_error": "❗ ошибка · ",
        "hint_note": "Откройте видео и нажмите «Заметка».",
        "hint_tag": "Откройте видео и нажмите «Теги».",
        "hint_delete": "Откройте видео и нажмите «Удалить».",
        "hint_retry": "Откройте видео и нажмите «Повторить».",
        "searching": "⏳ Ищу…",
        "receiving": "⏳ Принимаю ссылку…",
        "accepted": "<b>Принято #{id}</b>\n⏳ Обрабатываю…\n<i>Скачиваю, распознаю речь, пишу резюме</i>",
        "accepted_lead": "<i>Принято #{id}</i>",
        "dup_lead": "<i>Уже сохранено #{id}</i>",
        "dup_error": "<b>Ошибка обработки #{id}</b>",
        "card_edited": "изменено вами",
        "transcript": "<b>Текст видео #{id}</b>\n{text}",
        "transcript_caption": "Текст видео #{id}",
        "tags_screen": "<b>Теги #{id}</b>\n{tags}\n<i>На видео не больше 10 тегов.</i>",
        "tags_empty": "Тегов пока нет.",
        "tags_remove": "<b>Теги #{id}</b>\nНажмите тег, чтобы убрать его.",
        "toast_tag_removed": "🗑 Тег «{tag}» убран",
        "toast_tag_restored": "✅ Тег «{tag}» возвращён",
        "toast_tag_limit": "❗ На видео не больше 10 тегов",
        "toast_gone": "❗ Видео уже удалено",
        "toast_deleted": "🗑 Удалено #{id}",
        "toast_delete_cancel": "Удаление отменено",
        "toast_retried": "✅ Поставлено на повторную обработку",
        "toast_retry_limit": "❗ Лимит повторов исчерпан",
        "toast_no_text": "❗ У видео #{id} нет текста",
        "gone": "🗑 Удалено #{id}",
        "delete_preview": "<b>Удалить #{id}?</b>\n<blockquote>{preview}</blockquote>\n<i>Тегов: {tags}. Заметка: {note}.</i>\nДействие необратимо: теги и заметка исчезнут вместе с видео.",
        "note_yes": "есть",
        "note_no": "нет",
        "note_screen": "<b>Заметка #{id}</b>\n<pre>{note}</pre>",
        "note_screen_empty": "<b>Заметка #{id}</b>\nЗаметки нет.",
        "note_caption": "Заметка #{id}",
        "note_ask": "Напишите текст заметки для #{id}.",
        "note_append": "Пришлите, что дописать в заметку #{id}.",
        "note_replace": "Напишите новый текст заметки #{id}, он заменит старый.",
        "tag_ask": "Напишите новый тег для #{id}. Несколько тегов через запятую.",
        "mode_wait": "<i>Жду {n} {word}</i>",
        "note_timeout": "❗ Заметка не сохранена: время ожидания вышло.",
        "note_cancel": "Заметка не сохранена: отменено.",
        "note_link": "❗ Заметка не сохранена: вы прислали ссылку, сохраняю её как новое видео.",
        "note_dead": "❗ Время ввода вышло, заметка не изменена.",
        "tag_timeout": "❗ Тег не добавлен: время ожидания вышло.",
        "tag_cancel": "Тег не добавлен: отменено.",
        "tag_link": "❗ Тег не добавлен: вы прислали ссылку, сохраняю её как новое видео.",
        "tag_dead": "❗ Время ввода вышло, тег не добавлен.",
        "mode_gone": "❗ Видео #{id} удалено, ввод отменён.",
        "note_saving": "⏳ Сохраняю заметку…",
        "tag_saving": "⏳ Сохраняю тег…",
        "note_erasing": "⏳ Стираю заметку…",
        "note_saved": "✅ Заметка сохранена для #{id}",
        "note_erased": "🗑 Заметка к #{id} стёрта",
        "note_restored": "✅ Прежняя заметка возвращена для #{id}",
        "note_prev_gone": "❗ Прежняя заметка уже недоступна",
        "tags_added": "✅ Добавлено к #{id}: {tags}",
        "note_save_unavailable": "❗ Не удалось сохранить заметку для #{id}: сервис временно недоступен. Пришлите текст ещё раз через пару минут.",
        "tag_save_unavailable": "❗ Не удалось сохранить тег для #{id}: сервис временно недоступен. Пришлите текст ещё раз через пару минут.",
        "note_save_failed": "❗ Не удалось сохранить заметку для #{id}. Попробуйте ещё раз, а если повторяется, сообщите администратору.",
        "tag_save_failed": "❗ Не удалось сохранить тег для #{id}. Попробуйте ещё раз, а если повторяется, сообщите администратору.",
        "note_change_failed": "❗ Не удалось изменить заметку для #{id}. Попробуйте ещё раз через пару минут.",
        "note_too_long": "❗ Заметка не сохранена: она длиннее 4000 символов. Нажмите «Заметка» под видео и пришлите текст короче.",
        "note_no_room": "❗ Не помещается: в заметке осталось {n} {word}. Пришлите короче.",
        "batch_progress": "<b>⏳ Пачка: {n} {word}</b>\nОбработано {k} из {n}\n{bar}",
        "batch_done": "<b>✅ Готово: сохранено {ok} из {n}</b>",
        "batch_errors": "❗ Ошибок: {n}",
        "batch_line_ok": "#{id} {title}",
        "untitled": "без названия",
        "batch_line_err": "❗ #{id} не получилось: {reason}",
        "batch_dups": "Уже были в архиве: {ids}",
        "batch_unsupported": "Другие площадки, пока не поддерживаются: {n}",
        "batch_not_tiktok": "Не ссылки TikTok: {n}",
        "batch_photo": "Посты с фото, пока не поддерживаются: {n}",
        "batch_unfinished": "Ещё обрабатываются: {ids}. Карточки придут отдельно.",
        "batch_rate_limited": "❗ Принято {ok} из {n} ссылок. Остальные пришлите через {seconds} с:",
        "btn_text": "Текст видео",
        "btn_tags": "Теги ({n})",
        "btn_note": "Заметка",
        "btn_tiktok": "В TikTok ↗",
        "btn_delete": "Удалить",
        "btn_retry": "Повторить",
        "btn_cancel": "Отмена",
        "btn_back": "◀ Назад",
        "btn_done": "◀ Готово",
        "btn_add_tag": "+ Добавить",
        "btn_remove_tag": "− Удалить",
        "btn_tag_x": "✕ {tag}",
        "btn_restore_tag": "Вернуть «{tag}»",
        "btn_append": "Дописать",
        "btn_replace": "Заменить",
        "btn_erase": "Стереть",
        "btn_note_add": "Добавить",
        "btn_restore_note": "Вернуть прежнюю",
        "btn_find": "Найти",
        "btn_how": "Как это работает",
        "btn_prev": "◀ Раньше",
        "btn_next": "Ещё ▶",
        "btn_to_results": "◀ К результатам",
        "menu_start": "Главная",
        "menu_search": "Найти ролик",
        "menu_archive": "Открыть архив",
        "cmd_usage_search": "Формат: /search текст",
        "cmd_text_ignored": "❗ Текст после номера не сохранён. Добавьте его кнопками ниже.",
        "cmd_not_ready": "❗ Видео #{id} ещё не обработано",
        "cmd_not_ready_error": "❗ Видео #{id} не обработано: сначала повторите обработку",
        "cmd_not_found": "❗ Видео #{id} не найдено",
        "cmd_not_retryable": "❗ Повторить можно только видео с ошибкой (#{id})",
        "cmd_invalid_tags": "❗ Не удалось изменить теги: имя длиннее 32 символов или больше 10 тегов на видео",
        "cmd_bad_query": "❗ Запрос отклонён: слишком длинный текст, тег или слишком много тегов",
        "cmd_rate_limited": "❗ Лимит запросов. Подождите {seconds} с",
        "cmd_empty_search": "Ничего не найдено",
        "cmd_empty_list": "Архив пуст",
        "cmd_shown": "Показано {n} из {total}",
        "link_new": "Принято #{id}",
        "link_in_progress": "Уже в обработке #{id}",
        "link_done": "Уже в архиве #{id}",
        "link_requeued": "✅ Уже в архиве #{id}, поставлено на повторную обработку",
        "link_error": "❗ Ошибка обработки #{id}",
        "link_unsupported": "❗ Пока не поддерживается: YouTube и Instagram",
        "err_bad_link": "❗ Не похоже на ссылку на видео TikTok. В приложении: «Поделиться» → «Копировать ссылку», и пришлите её сюда",
        "err_photo": "❗ Посты с фото пока не поддерживаются",
        "err_resolve": "❗ Не удалось раскрыть ссылку. Пришлите её ещё раз через минуту",
        "err_unavailable": "❗ Сервис временно недоступен. Пришлите ссылку ещё раз через пару минут",
        "err_retry": "❗ Сервис временно недоступен. Повторите через пару минут.",
        "err_internal": "❗ Что-то пошло не так. Попробуйте ещё раз, а если повторяется, сообщите администратору",
        "rate_limited": "❗ Лимит запросов. Подождите {seconds} с и пришлите остальные ссылки ({left} шт.)",
        "card_head": "<b>#{id}</b> <b>{title}</b>",
        "card_head_notitle": "<b>#{id}</b>",
        "card_no_speech": "<i>Речи в видео нет, резюме по описанию</i>",
        "card_no_speech_empty": "<i>Речи в видео нет, описания тоже нет: резюме не из чего составить</i>",
        "card_in_progress": "<i>⏳ Ещё обрабатывается. Когда закончу, пришлю результат.</i>",
        "card_tags": "{tags}",
        "card_note": "Заметка: {note}",
        "card_error": "❗ {text}",
        "card_no_retries": "Попытки закончились. Удалите видео и пришлите ссылку заново.",
        "card_fail_download_failed": "Не удалось скачать видео: возможно, оно удалено или закрыто.",
        "card_advice_download_failed": "Проверьте в TikTok и нажмите «Повторить».",
        "card_fail_too_long": "Видео длиннее 30 минут, такие я не обрабатываю. Его можно удалить.",
        "card_fail_too_large": "Файл видео слишком большой, такие я не обрабатываю. Его можно удалить.",
        "card_fail_audio_failed": "Не удалось извлечь звук.",
        "card_advice_audio_failed": "Нажмите «Повторить».",
        "card_fail_transcribe_failed": "Не удалось распознать речь.",
        "card_advice_transcribe_failed": "Нажмите «Повторить».",
        "card_fail_transcribe_timeout": "Распознавание речи заняло слишком много времени.",
        "card_advice_transcribe_timeout": "Нажмите «Повторить».",
        "card_fail_llm_error": "Не удалось составить резюме.",
        "card_advice_llm_error": "Нажмите «Повторить» через несколько минут.",
        "card_fail_queue_unavailable": "Обработка временно недоступна.",
        "card_advice_queue_unavailable": "Нажмите «Повторить» через пару минут.",
        "card_fail_timeout": "Обработка заняла слишком много времени.",
        "card_advice_timeout": "Нажмите «Повторить».",
        "card_fail_internal_error": "Что-то пошло не так.",
        "card_advice_internal_error": "Нажмите «Повторить».",
        # The batch summary names the reason in a few words.
        "card_err_download_failed": "не удалось скачать видео",
        "card_err_transcribe_timeout": "распознавание речи заняло слишком много времени",
        "card_err_llm_error": "не удалось составить резюме",
        "card_err_queue_unavailable": "сервис обработки временно недоступен",
        "card_err_internal_error": "внутренняя ошибка",
        "card_err_timeout": "обработка заняла слишком много времени",
        "card_err_too_long": "видео слишком длинное",
        "card_err_too_large": "файл видео слишком большой",
        "card_err_audio_failed": "не удалось извлечь звук",
        "card_err_transcribe_failed": "не удалось распознать речь",
        "card_err_unknown": "неизвестная ошибка",
        "dropped": "❗ Обработаны первые {max}, остальные ссылки ({dropped} шт.) отброшены: пришлите их отдельным сообщением",
    },
}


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
             "llm_error", "queue_unavailable", "internal_error", "timeout")
# Retrying these would hit the same limit again.
NO_RETRY = ("too_long", "too_large")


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
