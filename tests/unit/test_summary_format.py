"""The save_summary fields, the summary text built from them, the short title and the unclear speech sign."""

from types import SimpleNamespace

import pytest

from unit import test_worker_pipeline as wp

env = wp.env

MISSING = object()
FIELDS = {"summary", "points", "source", "title", "speech_unclear", "tags", "original_language"}
SPEECH, DESCRIPTION, BOTH = "По речи: ", "По описанию: ", "По речи и описанию: "
PREFIXES = {"speech": SPEECH, "description": DESCRIPTION, "both": BOTH}


def answer(**fields):
    """Return a save_summary tool block; a field set to MISSING is left out of the answer."""
    data = {
        "summary": "Как сварить борщ.",
        "points": ["Свёклу запечь", "Добавить уксус", "Дать настояться"],
        "source": "both",
        "title": "Борщ по-домашнему",
        "speech_unclear": False,
        "tags": ["борщ"],
        **fields,
    }
    data = {k: v for k, v in data.items() if v is not MISSING}
    return SimpleNamespace(type="tool_use", name="save_summary", input=data)


def run(env, **fields):
    env.llm_content = [answer(**fields)]
    return env.run()


def without_speech(env):
    env.segments = []


def without_description(env, desc=""):
    env.info.update(description=desc, tags=[])


def tool_schema(env) -> dict:
    env.llm_content = [answer()]
    env.run()
    return env.llm_calls[0]["tools"][0]["input_schema"]


def test_tool_schema_requires_every_field(env):
    schema = tool_schema(env)

    assert set(schema["properties"]) == FIELDS
    assert set(schema["required"]) == FIELDS


@pytest.mark.parametrize("field,kind", [("points", "array"), ("speech_unclear", "boolean"), ("title", "string")])
def test_tool_schema_declares_the_type_of_a_new_field(env, field, kind):
    assert tool_schema(env)["properties"][field]["type"] == kind


def test_llm_call_allows_2000_output_tokens(env):
    run(env)

    assert env.llm_calls[0]["max_tokens"] == 2000


def test_summary_text_is_the_source_line_followed_by_one_bullet_per_point(env):
    r = run(env)

    assert r.summary == "По речи и описанию: Как сварить борщ.\n• Свёклу запечь\n• Добавить уксус\n• Дать настояться"


@pytest.mark.parametrize("source", PREFIXES)
def test_summary_with_speech_and_description_names_the_source_chosen_by_the_model(env, source):
    r = run(env, source=source, points=[])

    assert r.summary == PREFIXES[source] + "Как сварить борщ."


@pytest.mark.parametrize("desc,tags", [("", ["борщ"]), ("Рецепт борща", [])], ids=["only_hashtags", "only_description"])
def test_summary_with_hashtags_or_description_alone_lets_the_model_choose_the_source(env, desc, tags):
    env.info.update(description=desc, tags=tags)

    r = run(env, source="description", points=[])

    assert r.summary == DESCRIPTION + "Как сварить борщ."


@pytest.mark.parametrize("source", PREFIXES)
@pytest.mark.parametrize("desc", ["", "   ", None])
def test_summary_without_description_and_hashtags_is_by_speech_whatever_the_model_says(env, desc, source):
    without_description(env, desc)

    r = run(env, source=source, points=[])

    assert r.summary == SPEECH + "Как сварить борщ."


@pytest.mark.parametrize("source", PREFIXES)
def test_summary_without_speech_is_by_description_whatever_the_model_says(env, source):
    without_speech(env)

    r = run(env, source=source, points=[])

    assert r.summary == DESCRIPTION + "Как сварить борщ." and r.no_speech is True


def test_summary_without_speech_drops_the_points(env):
    without_speech(env)

    r = run(env, source="both")

    assert r.summary == DESCRIPTION + "Как сварить борщ."


@pytest.mark.parametrize("n", [1, 2])
def test_summary_keeps_one_or_two_points(env, n):
    points = ["Первый", "Второй"][:n]

    r = run(env, points=points)

    assert r.summary.split("\n")[1:] == [f"• {p}" for p in points]


def test_summary_keeps_the_first_seven_points(env):
    r = run(env, points=[f"Пункт {i}" for i in range(1, 11)])

    assert r.summary.split("\n")[1:] == [f"• Пункт {i}" for i in range(1, 8)]


def test_summary_points_sent_as_one_string_are_split_by_lines(env):
    r = run(env, points="Первый\nВторой\nТретий")

    assert r.summary.split("\n")[1:] == ["• Первый", "• Второй", "• Третий"]


def test_summary_blank_lines_in_points_string_make_no_empty_bullets(env):
    r = run(env, points="\nПервый\n\n   \nВторой\n")

    assert r.summary.split("\n")[1:] == ["• Первый", "• Второй"]


def test_summary_blank_items_in_points_make_no_empty_bullets(env):
    r = run(env, points=["", "Первый", "   "])

    assert r.summary.split("\n")[1:] == ["• Первый"]


def test_summary_line_breaks_inside_texts_leave_every_further_line_a_bullet(env):
    r = run(env, summary="Как сварить\nборщ.", points=["Свёклу\nзапечь"])

    first, *rest = r.summary.split("\n")
    assert first.startswith(BOTH) and rest and all(line.startswith("• ") for line in rest)


def test_summary_first_sentence_of_450_chars_is_kept_whole(env):
    r = run(env, summary="x" * 450, points=[])

    assert r.summary == BOTH + "x" * 450


@pytest.mark.parametrize("length", [451, 5000])
def test_summary_longer_first_sentence_is_cut_to_450_chars(env, length):
    r = run(env, summary="  " + "x" * length, points=[])

    assert r.summary.startswith(BOTH + "x" * 440)
    assert len(r.summary) <= len(BOTH) + 450


def test_summary_is_cut_at_a_word_with_an_ellipsis(env):
    r = run(env, summary="word " * 200, points=[])

    assert r.summary.endswith("word…") and len(r.summary) <= len(BOTH) + 450


def test_summary_point_of_200_chars_is_kept_whole(env):
    r = run(env, points=["y" * 200])

    assert r.summary.split("\n")[1] == "• " + "y" * 200


@pytest.mark.parametrize("length", [201, 5000])
def test_summary_longer_point_is_cut_to_200_chars(env, length):
    r = run(env, points=["y" * length])

    line = r.summary.split("\n")[1]
    assert line.startswith("• " + "y" * 190) and len(line) <= len("• ") + 200


def test_summary_of_oversized_answer_stays_within_2000_chars_with_seven_points(env):
    r = run(env, summary="x" * 5000, points=["y" * 5000] * 20)

    assert len(r.summary) <= 2000
    assert len(r.summary.split("\n")) == 8


def test_summary_strips_control_chars_and_lone_surrogates_from_points(env):
    r = run(env, points=["Пер\x00вый‮", "Вто\ud800рой"])

    assert r.summary.split("\n")[1:] == ["• Первый", "• Второй"]


@pytest.mark.parametrize("blank", ["", "   "])
def test_summary_blank_first_sentence_with_points_is_llm_error(env, blank):
    env.llm_content = [answer(summary=blank)]

    with pytest.raises(env.p.PipelineError) as ei:
        env.run()

    assert ei.value.code == "llm_error"


def test_answer_without_points_gives_only_the_first_line(env):
    r = run(env, points=MISSING)

    assert r.summary == BOTH + "Как сварить борщ."


def test_answer_without_source_is_accepted(env):
    r = run(env, source=MISSING, points=[])

    assert r.summary in {p + "Как сварить борщ." for p in PREFIXES.values()}


def test_answer_without_title_gives_no_ai_title(env):
    assert run(env, title=MISSING).ai_title is None


def test_answer_without_speech_unclear_means_clear_speech(env):
    r = run(env, speech_unclear=MISSING)

    assert r.speech_unclear is False and "\n• " in r.summary


def test_answer_with_only_summary_and_tags_is_accepted(env):
    r = run(env, points=MISSING, source=MISSING, title=MISSING, speech_unclear=MISSING)

    assert r.summary.endswith("Как сварить борщ.") and r.tags == ["борщ"]
    assert r.ai_title is None and r.speech_unclear is False


def test_ai_title_is_returned_beside_the_original_title(env):
    r = run(env, title="  Борщ по-домашнему  ")

    assert (r.ai_title, r.title) == ("Борщ по-домашнему", "Title")


def test_ai_title_of_60_chars_is_kept_whole(env):
    assert run(env, title="t" * 60).ai_title == "t" * 60


@pytest.mark.parametrize("length", [61, 500])
def test_ai_title_longer_than_60_chars_is_cut(env, length):
    title = run(env, title="t" * length).ai_title

    assert title.startswith("t" * 50) and len(title) <= 60


@pytest.mark.parametrize("blank", ["", "   "])
def test_ai_title_blank_becomes_none(env, blank):
    assert run(env, title=blank).ai_title is None


def test_ai_title_has_no_control_chars_or_lone_surrogates(env):
    assert run(env, title="Бо\x00рщ‮\ud800").ai_title == "Борщ"


def test_ai_title_is_kept_for_a_video_without_speech(env):
    without_speech(env)

    assert run(env).ai_title == "Борщ по-домашнему"


def test_unclear_speech_code_is_unclear_speech(env):
    assert env.p.UNCLEAR_SPEECH == "unclear_speech"


@pytest.mark.parametrize("source", PREFIXES)
def test_unclear_speech_gives_a_summary_by_description_without_points(env, source):
    r = run(env, speech_unclear=True, source=source)

    assert r.summary == DESCRIPTION + "Как сварить борщ."
    assert r.speech_unclear is True and r.no_speech is False


def test_unclear_speech_with_only_hashtags_keeps_the_summary(env):
    env.info.update(description="", tags=["борщ"])

    r = run(env, speech_unclear=True)

    assert r.summary == DESCRIPTION + "Как сварить борщ."


@pytest.mark.parametrize("desc", ["", "   ", None])
def test_unclear_speech_without_description_and_hashtags_drops_the_summary(env, desc):
    without_description(env, desc)

    r = run(env, speech_unclear=True)

    assert r.summary is None and r.speech_unclear is True


def test_unclear_speech_without_description_keeps_tags_transcript_and_tokens(env):
    without_description(env)

    r = run(env, speech_unclear=True, tags=["Борщ"])

    assert r.tags == ["борщ"]
    assert r.transcript == "Привет, это тестовая речь"
    assert (r.input_tokens, r.output_tokens) == (1200, 150)


def test_run_without_llm_call_has_no_ai_title_and_no_unclear_speech(env):
    without_speech(env)
    without_description(env)

    r = env.run()

    assert env.llm_calls == []
    assert r.ai_title is None and r.speech_unclear is False
