"""The two text files, the new Russian texts, and the current language of t()."""

import ast
import asyncio
import contextvars
import re
import string
import tomllib

import pytest
from conftest import ROOT

from unit.test_bot_lang_base import in_lang, table
from unit.test_bot_ux_a_base import lines

LANGS = ("ru", "uk")
CYRILLIC = re.compile("[Ѐ-ԯ]")
ABOUT = "Бот отвечает на языке из первого ряда. Резюме, названия и теги новых видео будут на языке из второго."
APPROVED = [
    "Язык",
    "/language — язык бота и резюме",
    ABOUT,
    "✅ Язык бота изменён",
    "✅ Новые видео получат резюме на этом языке",
    "❗ Сервис временно недоступен. Повторите через пару минут.",
]
EMOJI_RANGES = ((0x2190, 0x21FF), (0x2300, 0x23FF), (0x25A0, 0x27BF), (0x2B00, 0x2BFF), (0x1F000, 0x1FAFF))
EMOJI = set("✅🗑❗⏳◀▶✕↗→")
OWN_EMOJI = {"thanks_reply": "\U0001F60A", "greeting_reply": "\U0001F44B"}


def fields(template: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(template) if f is not None}


def strings(node) -> list[str]:
    if isinstance(node, dict):
        return [s for value in node.values() for s in strings(value)]
    return [node]


@pytest.mark.parametrize("lang", LANGS)
def test_messages_are_the_texts_of_the_toml_file_of_the_language(lang):
    with open(ROOT / "app" / "bot" / "texts" / f"{lang}.toml", "rb") as f:
        stored = tomllib.load(f)

    assert set(strings(stored)) == set(table(lang).values())


def test_texts_both_languages_have_the_same_keys():
    assert set(table("uk")) == set(table("ru"))


def test_texts_each_key_has_the_same_placeholders_in_both_languages():
    ru, uk = table("ru"), table("uk")

    different = {k: (fields(ru[k]), fields(uk.get(k, ""))) for k in ru if fields(ru[k]) != fields(uk.get(k, ""))}

    assert different == {}


@pytest.mark.parametrize("lang", LANGS)
def test_texts_every_plural_has_three_non_empty_forms(lang):
    plurals = {k: v.split("|") for k, v in table(lang).items() if k.startswith("plural_")}

    assert plurals
    assert [k for k, forms in plurals.items() if len(forms) != 3 or not all(forms)] == []


def test_texts_ukrainian_holds_no_russian_only_letters():
    assert [k for k, v in table("uk").items() if re.search("[ыэъёЫЭЪЁ]", v)] == []


@pytest.mark.parametrize(
    "key",
    ["help", "start", "find_prompt", "media_hint", "ask_waiting", "card_no_speech", "delete_preview",
     "batch_progress", "voice_failed", "unknown_command"],
)
def test_texts_ukrainian_is_translated(key):
    assert table("uk")[key] != table("ru")[key]


def test_texts_ukrainian_button_labels_are_short():
    assert [k for k, v in table("uk").items() if k.startswith("btn_") and len(v) > 20] == []


def test_texts_ukrainian_with_hostile_values_leave_only_allowed_tags():
    from app.bot.messages import t

    allowed = re.compile(r"</?(b|i|code|blockquote|pre)>")
    for key, template in table("uk").items():
        out = allowed.sub("", t("uk", key, **{f: "<script>&" for f in fields(template)}))
        assert "<" not in out and ">" not in out.replace("&gt;", ""), key


def test_texts_ukrainian_uses_only_the_allowed_emoji():
    found = {
        (k, c) for k, v in table("uk").items() for c in v
        if any(a <= ord(c) <= b for a, b in EMOJI_RANGES) and c not in EMOJI and c != OWN_EMOJI.get(k)
    }

    assert found == set()


@pytest.mark.parametrize("line", APPROVED)
def test_texts_russian_holds_the_approved_new_line(line):
    assert any(line in lines(v) for v in table("ru").values())


def test_messages_module_keeps_no_phrases_outside_the_text_files():
    tree = ast.parse((ROOT / "app" / "bot" / "messages.py").read_text(encoding="utf-8-sig"))
    scopes = (ast.Module, ast.ClassDef, ast.FunctionDef)
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, scopes) and n.body and isinstance(n.body[0], ast.Expr)}

    # Single recognized words may stay in code, a phrase is a text of the bot.
    phrases = [
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
        and CYRILLIC.search(n.value) and " " in n.value.strip()
    ]

    assert phrases == []


@pytest.mark.parametrize("lang", LANGS)
def test_t_reads_the_requested_language_whatever_the_current_one_is(lang):
    from app.bot.messages import t

    other = "uk" if lang == "ru" else "ru"

    assert in_lang(other, lambda: t(lang, "help")) == table(lang)["help"]


def test_lang_is_russian_until_it_is_set():
    from app.bot import messages

    assert contextvars.Context().run(messages.lang) == "ru"


@pytest.mark.parametrize("code", LANGS)
def test_use_lang_sets_the_current_language(code):
    from app.bot import messages

    assert in_lang(code, messages.lang) == code


def test_lang_of_concurrent_tasks_is_kept_apart():
    from app.bot import messages

    async def chosen(code):
        messages.use_lang(code)
        # The other task sets its language during this pause.
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return messages.lang()

    async def both():
        return await asyncio.gather(chosen("uk"), chosen("ru"), chosen("uk"))

    assert asyncio.run(both()) == ["uk", "ru", "uk"]
