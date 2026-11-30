import html
import math
import re

from app.shared.schemas import MAX_RETRIES

DEFAULT_LANG = "ru"

# A message made of one of these words is answered instead of searched; a button sends the position in both tuples.
THANKS = ("спасибо", "спс", "дякую", "thanks")
GREETINGS = ("привет", "здравствуйте", "привіт", "hello", "hi")
# A voice message that starts with one of these words is run at once.
VOICE_FIND = ("найди", "покажи", "знайди")
VOICE_ASK = ("спроси", "подскажи", "спитай")

# parse_mode is HTML: templates are trusted, and t() escapes every str value that is not Raw.
MESSAGES: dict[str, dict[str, str]] = {
    "ru": {
        "help": (
            "<b>Команды</b>\n"
            "/start — приветствие и что умеет бот\n"
            "/search — открыть поиск\n"
            "/search борщ — сразу искать «борщ»\n"
            "/ask вопрос — отвечу на вопрос по вашим резюме и заметкам и назову номера видео "
            "(поиск только находит видео)\n"
            "/archive — все видео\n"
            "/errors — видео, которые не обработались\n"
            "/tags — видео по тегам\n"
            "/help — этот список\n\n"
            "<b>Команды с номером видео</b> (номер виден на карточке: #30)\n"
            "/note 30 — заметка: посмотреть, дописать, заменить, стереть\n"
            "/tag 30 — теги: добавить, убрать\n"
            "/delete 30 — удалить, сначала спрошу подтверждение\n"
            "/retry 30 — обработать ещё раз после ошибки\n\n"
            "Без номера /note, /tag и /delete открывают архив для выбора видео, а /retry открывает список ошибок.\n"
            "Чтобы сохранить видео, команда не нужна: просто пришлите ссылку.\n"
            "Чтобы найти видео, тоже: напишите слово или несколько слов.\n"
            "Голосовое до 30 секунд: «найди …» ищет, «спроси …» задаёт вопрос по архиву."
        ),
        "start": (
            "<b>Macalla</b>\n"
            "Привет! Я сохраняю видео TikTok в ваш личный архив: распознаю речь, пишу резюме и ставлю теги, "
            "чтобы видео было легко найти.\n\n"
            "Пришлите ссылку, можно до {max} в одном сообщении.\n\n"
            "Кнопки под полем ввода:\n"
            "«Архив» (/archive) — все ваши видео\n"
            "«По тегам» (/tags) — видео по темам\n"
            "Чтобы найти видео, просто напишите слово (или /search).\n"
            "/ask — задать вопрос по архиву\n\n"
            "/errors — что не обработалось\n"
            "/help — все команды\n\n"
            "{meta}"
        ),
        "home_meta": "<i>В архиве {n} видео</i>",
        "home_meta_empty": "<i>Архив пока пуст</i>",
        "find_prompt": "<b>Найти</b>\nЧто ищем? Напишите слово.",
        "find_meta": "<i>Ищу по названию, автору, резюме, тексту видео, тегам и заметкам</i>",
        "input_placeholder": "Ссылка TikTok или слово для поиска",
        "thanks_reply": "😊 Всегда пожалуйста! Присылайте ещё ссылки",
        "greeting_reply": "👋 Привет! Пришлите ссылку на TikTok или слово для поиска",
        # These labels may be wider than the "btn_" ones, one to a row.
        "label_search_word": "Искать «{word}»",
        "label_only_tag": "Только с тегом «{tag}» ({n})",
        "media_hint": "Я понимаю ссылки TikTok, слова для поиска и голосовые. Пришлите ссылку, напишите или скажите слово.",
        "note_media": "Жду текст заметки для #{id}. Напишите или скажите его, либо нажмите «Отмена» выше.",
        "tag_media": "Жду тег для #{id}. Напишите или скажите его, либо нажмите «Отмена» выше.",
        "voice_working": "⏳ Распознаю голосовое…",
        "voice_recognized": "Распознано: «{text}»",
        "voice_what": "Что сделать?",
        "voice_repeat_find": "Скажите ещё раз, что найти.",
        "voice_repeat_ask": "Скажите ещё раз, что спросить.",
        "voice_save_note": "Сохранить это в заметку #{id}?",
        "voice_save_tag": "Добавить это в теги #{id}?",
        "voice_cancelled": "Отменено.",
        "toast_stale_voice": "❗ Эти кнопки устарели. Пришлите голосовое ещё раз.",
        "voice_too_long": "❗ Голосовое длиннее {n} секунд. Запишите короче или напишите текстом.",
        "voice_too_big": "❗ Голосовое слишком большое. Запишите короче или напишите текстом.",
        "voice_limit": "❗ Лимит: {limit} голосовых в час. Следующее можно отправить через {wait}. Пока напишите текстом.",
        "voice_unclear": "❗ Не удалось разобрать речь. Запишите ещё раз или напишите текстом.",
        "voice_failed": "❗ Не получилось распознать. Пришлите голосовое ещё раз через минуту или напишите текстом.",
        "search_truncated": "Ищу по первым 10 словам запроса.",
        "search_partial": "Все слова вместе не нашлись. Показываю видео, где есть часть из них.",
        "found_title": "Найдено в названии",
        "found_author": "Автор: {text}",
        "found_tag": "Тег: {text}",
        "found_summary": "В резюме: {text}",
        "found_note": "В заметке: {text}",
        "found_transcript": "В тексте видео: {text}",
        "results_head_tag": "По тегу {tag}: {total}",
        "results_tag_empty": "По тегу {tag} видео нет.",
        "toast_stale_search": "❗ Эти кнопки устарели. Напишите слово ещё раз.",
        "plural_link": "ссылка|ссылки|ссылок",
        "plural_minute": "минуту|минуты|минут",
        "plural_char": "символ|символа|символов",
        "results_head_q": "По запросу «{q}»: {total}",
        "results_head_all": "Архив: {total}",
        "results_head_errors": "Ошибки: {total}",
        "results_no_errors": "Ошибок нет",
        "results_head_processing": "В обработке: {total}",
        "results_idle": "Сейчас ничего не обрабатывается",
        "index_head": "<b>Теги: {total}</b>\nНажмите тег, чтобы увидеть видео.",
        "index_empty": "Тегов пока нет. Они появляются после обработки видео: пришлите ссылку на TikTok.",
        "label_tag_count": "{tag} ({n})",
        "search_cancel": "Поиск отменён",
        "results_shown": "Показано {a}–{b} из {total}",
        "results_none": "Ничего не найдено. Попробуйте другое слово или пришлите ссылку.",
        "results_empty_archive": "Пока пусто. Сначала пришлите ссылку на TikTok.",
        "hint_note": "Откройте видео и нажмите «Заметка».",
        "hint_tag": "Откройте видео и нажмите «Теги».",
        "hint_delete": "Откройте видео и нажмите «Удалить».",
        "hint_retry": "Откройте видео. Кнопка «Повторить» есть там, где повтор возможен.",
        "retry_refused": "❗ #{id} повторить нельзя",
        "unknown_command": "❗ Такой команды нет. Все команды: /help",
        "searching": "⏳ Ищу…",
        "receiving": "⏳ Принимаю ссылку…",
        "accepted": "<b>Принято #{id}</b>\n⏳ В очереди",
        "stage_downloading": "<b>Принято #{id}</b>\n⏳ Скачиваю видео…",
        "stage_transcribing": "<b>Принято #{id}</b>\n✅ Скачано\n⏳ Распознаю речь…",
        "stage_summarizing": "<b>Принято #{id}</b>\n✅ Скачано\n⏳ Пишу резюме…",
        "stage_retrying": "<b>Принято #{id}</b>\n⏳ Не получилось, скоро попробую ещё раз",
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
        "ask_ask": "Напишите вопрос по своему архиву: отвечу словами и назову номера видео.",
        "ask_waiting": "⏳ Ищу ответ в архиве…\n<i>Если ответа не будет 2 минуты, спросите ещё раз.</i>",
        "ask_question": "<b>Вопрос:</b> {q}",
        "ask_partial": "<i>Учтены {used} из {total} видео</i>",
        "ask_not_found": "В резюме и заметках не нашёл.",
        "ask_not_found_empty": "В резюме и заметках не нашёл. Спросите по-другому или напишите слово для поиска.",
        "ask_failed": "❗ Не получилось ответить. Спросите ещё раз через минуту.",
        "ask_daily": "❗ Лимит: {limit} {word} за 24 часа. Следующий можно задать через {wait}.",
        "ask_pending": "⏳ Ещё отвечаю на прошлый вопрос. Дождитесь ответа и спросите снова.",
        "ask_empty_archive": "Спрашивать пока не о чем: нет готовых видео и заметок. Пришлите ссылку на TikTok.",
        "ask_too_long": "❗ Вопрос слишком длинный: не больше {n} символов. Напишите короче.",
        "ask_cancel": "Вопрос не задан: отменено.",
        "ask_timeout": "❗ Вопрос не задан: время ожидания вышло.",
        "ask_link": "❗ Вопрос не задан: вы прислали ссылку, сохраняю её как новое видео.",
        "ask_media": "Жду вопрос. Напишите или скажите его, либо нажмите «Отмена» выше.",
        "ask_dead": "❗ Время ввода вышло, вопрос не задан.",
        "wait_hours": "{n} ч",
        "wait_minutes": "{n} мин",
        "plural_question": "вопрос|вопроса|вопросов",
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
        "batch_all_dups": "<b>Все эти видео уже в архиве</b>",
        "batch_nothing_new": "<b>Новых видео не добавлено</b>",
        "batch_line_ok": "#{id} {title}",
        "untitled": "без названия",
        "title_by_author": "Видео от {author}",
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
        "btn_ask": "Спросить архив",
        "btn_ask_again": "Спросить ещё раз",
        "btn_search_text": "Искать по тексту",
        "btn_save": "Сохранить",
        "btn_by_tags": "По тегам",
        "btn_to_tags": "◀ К тегам",
        "btn_archive": "Архив",
        "btn_filter_all": "Все",
        "btn_filter_errors": "Ошибки",
        "btn_filter_processing": "В обработке",
        "btn_selected": "• {label}",
        "btn_prev": "◀ Раньше",
        "btn_next": "Ещё ▶",
        "btn_to_results": "◀ К результатам",
        "btn_to_search": "◀ К поиску",
        "btn_to_video": "◀ К видео #{id}",
        "btn_open_video": "Открыть видео #{id}",
        "btn_write_again": "Написать заново",
        "menu_start": "Главный экран",
        "menu_search": "Найти видео",
        "menu_ask": "Спросить архив",
        "menu_archive": "Все видео",
        "menu_errors": "Что не обработалось",
        "menu_tags": "Видео по тегам",
        "menu_note": "Заметка к видео",
        "menu_tag": "Теги видео",
        "menu_delete": "Удалить видео",
        "menu_retry": "Повторить обработку",
        "menu_help": "Как пользоваться",
        "cmd_text_ignored": "❗ Текст после номера не сохранён. Добавьте его кнопками ниже.",
        "cmd_not_ready": "❗ Видео #{id} ещё не обработано",
        "cmd_not_ready_error": "❗ Видео #{id} не обработано: сначала повторите обработку",
        "cmd_not_found": "❗ Видео #{id} не найдено",
        "cmd_not_retryable": "❗ Повторить можно только видео с ошибкой (#{id})",
        "cmd_invalid_tags": "❗ Не удалось изменить теги: имя длиннее 32 символов или больше 10 тегов на видео",
        "cmd_bad_query": "❗ Запрос отклонён: слишком длинный текст, тег или слишком много тегов",
        "cmd_rate_limited": "❗ Лимит запросов. Подождите {seconds} с",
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
        "card_unclear_speech": "<i>Речь распознана плохо, резюме по описанию</i>",
        "card_unclear_speech_empty": "<i>Речь распознана плохо, а описания нет: резюме не из чего составить</i>",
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


def wait_text(lang: str | None, seconds: int) -> str:
    """Return how long to wait, rounded up to minutes."""
    hours, minutes = divmod(max(math.ceil(seconds / 60), 1), 60)
    parts = [t(lang, "wait_hours", n=hours)] if hours else []
    if minutes:
        parts.append(t(lang, "wait_minutes", n=minutes))
    return " ".join(parts)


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
