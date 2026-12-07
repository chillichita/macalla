import re
import string

import pytest


def _fields(template: str) -> list[str]:
    return [f for _, f, _, _ in string.Formatter().parse(template) if f]


def _ru():
    from app.bot.messages import MESSAGES

    return MESSAGES["ru"]


def test_default_lang_is_ru():
    from app.bot.messages import DEFAULT_LANG

    assert DEFAULT_LANG == "ru"


def test_messages_ru_is_not_empty():
    assert len(_ru()) > 0


@pytest.mark.parametrize(
    "text,kw,expected",
    [
        ("", {}, ""),
        ("abcd", {}, "abcd"),
        ("ab cd", {}, "ab…"),
        ("ab cd", {"rstrip": False}, "ab …"),
        ("a\nb", {}, "a\nb"),
        ("a \n b", {"collapse": True}, "a b"),
    ],
)
def test_cut_limits_length_with_an_ellipsis(text, kw, expected):
    from app.bot.messages import cut

    assert cut(text, 4, **kw) == expected


@pytest.mark.parametrize(
    "name,expected",
    [("self-awareness", "#self_awareness"), ("mother-in-law", "#mother_in_law"), ("a b", "#a_b"), ("a - b", "#a_b"),
     ("tag", "#tag")],
)
def test_hashtag_shows_hyphens_and_spaces_as_underscores(name, expected):
    from app.bot.messages import hashtag

    assert hashtag(name) == expected


def test_esc_str_escapes_html_but_not_quotes():
    from app.bot.messages import esc

    assert esc("<b>&") == "&lt;b&gt;&amp;"
    assert esc("\"'") == "\"'"


def test_esc_number_goes_through_str():
    from app.bot.messages import esc

    assert esc(5) == "5"


@pytest.mark.parametrize("lang", ["xx", None, ""])
def test_t_unknown_or_missing_lang_falls_back_to_ru(lang):
    from app.bot.messages import t

    key = next(k for k, v in _ru().items() if not _fields(v))
    assert t(lang, key) == t("ru", key)


def test_t_unknown_key_raises_keyerror():
    from app.bot.messages import t

    with pytest.raises(KeyError):
        t("ru", "no_such_key_anywhere")


def test_t_str_value_is_escaped():
    from app.bot.messages import t

    key, tpl = next((k, v) for k, v in _ru().items() if _fields(v))
    kw = {f: 7 for f in _fields(tpl)}
    kw[_fields(tpl)[0]] = "<b>&"

    assert "&lt;b&gt;&amp;" in t("ru", key, **kw)


def test_t_number_value_is_not_escaped():
    from app.bot.messages import t

    key, tpl = next((k, v) for k, v in _ru().items() if _fields(v))
    kw = {f: 7 for f in _fields(tpl)}

    assert "7" in t("ru", key, **kw)


def test_t_template_without_fields_is_returned_verbatim():
    from app.bot.messages import t

    plain = {k: v for k, v in _ru().items() if not _fields(v)}
    assert plain
    for key, tpl in plain.items():
        assert t("ru", key) == tpl


def test_templates_with_hostile_values_leave_only_allowed_tags():
    from app.bot.messages import t

    allowed = re.compile(r"</?(b|i|code|blockquote|pre)>")
    for key, tpl in _ru().items():
        kw = {f: "<script>&" for f in _fields(tpl)}
        out = allowed.sub("", t("ru", key, **kw))
        assert "<" not in out, key
        assert ">" not in out.replace("&gt;", ""), key
