"""The answer job: the model call, the saved result, checked video numbers, expiry and failures."""

import contextlib
import re
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from unit.test_worker_pipeline import _Mod, system_prompt, user_prompt

from app.config import settings

TG_A, TG_B = 111, 222
QUESTION = "что приготовить на ужин?"
A, B, OTHERS, UNSENT = 90001, 90002, 90009, 90005


def block(found, answer, video_ids):
    return SimpleNamespace(
        type="tool_use", name="save_answer", input={"found": found, "answer": answer, "video_ids": video_ids}
    )


class Llm:
    def __init__(self):
        self.inits, self.calls = [], []
        self.raises = None
        self.content = [block(False, "", [])]

    def replies(self, found=True, answer="Ответ", video_ids=()):
        self.content = [block(found, answer, list(video_ids))]

    def create(self, **kw):
        self.calls.append(kw)
        if self.raises:
            raise self.raises
        usage = SimpleNamespace(input_tokens=5000, output_tokens=120)
        return SimpleNamespace(content=self.content, stop_reason="tool_use", usage=usage)

    def client(self):
        llm = self

        class FakeAnthropic:
            def __init__(self, *a, **kw):
                llm.inits.append(kw)
                self.messages = SimpleNamespace(create=llm.create)

            def with_options(self, **kw):
                llm.inits[-1].update(kw)
                return self

        return FakeAnthropic


def install_llm(monkeypatch) -> Llm:
    from app.worker import ask

    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    llm, module = Llm(), _Mod("anthropic")
    module.APIError = type("APIError", (Exception,), {})
    module.Anthropic = llm.client()
    monkeypatch.setitem(sys.modules, "anthropic", module)
    # The module may have bound these names at import time, so patch them there too.
    for name, fake in (("Anthropic", module.Anthropic), ("anthropic", module)):
        if hasattr(ask, name):
            monkeypatch.setattr(ask, name, fake)
    llm.module = module
    return llm


@pytest.fixture
def llm(monkeypatch):
    return install_llm(monkeypatch)


def add_question(db, question=QUESTION, tg=TG_A, status="pending", age=0, reason=None) -> int:
    insert = (
        "insert into questions(user_id, question, status, error_reason, created_at) "
        "values (:u, :question, :status, :reason, now() - :age * interval '1 second') returning id"
    )
    return db.sql(insert, u=db.user(tg), question=question, status=status, reason=reason, age=age)[0][0]


def row(db, qid) -> dict:
    with db.eng.connect() as c:
        return dict(c.execute(text("select * from questions where id=:i"), {"i": qid}).mappings().one())


def answer(qid) -> None:
    from app.worker.ask import answer_question

    answer_question(qid)


def answer_failing(qid) -> None:
    """Run the job when the plan does not say whether the failure is also raised."""
    from app.worker.ask import answer_question

    with contextlib.suppress(Exception):
        answer_question(qid)


def done_video(db, vid, tg=TG_A, **cols) -> int:
    return db.video(tg, "done", id=vid, **{"title": f"Видео {vid}", "ai_summary": "резюме", **cols})


@pytest.fixture
def two(db):
    done_video(db, A)
    done_video(db, B)
    done_video(db, OTHERS, TG_B)
    return db


def test_answer_question_saves_the_answer_with_its_videos(two, llm):
    qid = add_question(two)
    llm.replies(answer=f"Приготовьте борщ из #{A}.", video_ids=[A])

    answer(qid)

    r = row(two, qid)
    assert (r["status"], r["error_reason"], r["found"]) == ("done", None, True)
    assert (r["answer"], r["video_ids"]) == (f"Приготовьте борщ из #{A}.", [A])


def test_answer_question_saves_used_total_and_tokens(two, llm):
    qid = add_question(two)
    llm.replies(video_ids=[A])

    answer(qid)

    r = row(two, qid)
    assert (r["used"], r["total"]) == (2, 2)
    assert (r["input_tokens"], r["output_tokens"]) == (5000, 120)


def test_answer_question_calls_the_summary_model_once_with_the_save_answer_tool(two, llm):
    answer(add_question(two))

    (call,) = llm.calls
    assert call["model"] == settings.llm_model
    (tool,) = [t for t in call["tools"] if t["name"] == "save_answer"]
    props = tool["input_schema"]["properties"]
    assert (props["found"]["type"], props["answer"]["type"], props["video_ids"]["type"]) == (
        "boolean", "string", "array",
    )
    assert call["tool_choice"]["type"] in ("tool", "any")


def test_answer_question_limits_the_call_to_50_seconds_without_retries(two, llm):
    answer(add_question(two))

    init, call = llm.inits[0], llm.calls[0]
    assert call.get("timeout", init.get("timeout")) == 50
    assert init.get("max_retries") == 0


def test_answer_question_timeout_follows_the_setting(two, llm, monkeypatch):
    monkeypatch.setattr(settings, "ask_llm_timeout", 17)

    answer(add_question(two))

    assert llm.calls[0].get("timeout", llm.inits[0].get("timeout")) == 17


def test_answer_question_keeps_only_the_numbers_that_were_sent(two, llm):
    qid = add_question(two)
    two.video(TG_A, "pending", id=UNSENT)
    llm.replies(video_ids=[A, 999999, OTHERS, UNSENT, B])

    answer(qid)

    assert sorted(row(two, qid)["video_ids"]) == [A, B]


def test_answer_question_removes_foreign_numbers_from_the_text(two, llm):
    qid = add_question(two)
    llm.replies(answer=f"Первый #{A}, лишние #900011 и #9000, чужой #{OTHERS}, второй #{B}.", video_ids=[A, B])

    answer(qid)

    saved = row(two, qid)["answer"]
    assert re.findall(r"#(\d+)", saved) == [str(A), str(B)]


def test_answer_question_keeps_a_sent_number_that_the_list_omits(two, llm):
    qid = add_question(two)
    llm.replies(answer=f"См. #{A} и #{B}.", video_ids=[A])

    answer(qid)

    assert row(two, qid)["answer"] == f"См. #{A} и #{B}."


@pytest.mark.parametrize(
    "found,ids",
    [(True, []), (True, [999999]), (True, [OTHERS]), (False, [A]), (False, [])],
    ids=["no_numbers", "unknown_number", "foreign_number", "model_says_no", "nothing"],
)
def test_answer_question_without_a_real_source_is_saved_as_not_found(two, llm, found, ids):
    qid = add_question(two)
    llm.replies(found=found, video_ids=ids)

    answer(qid)

    r = row(two, qid)
    assert (r["status"], r["found"], r["error_reason"]) == ("done", False, None)
    assert (r["input_tokens"], r["output_tokens"]) == (5000, 120)


def test_answer_question_with_only_foreign_numbers_stores_none_of_them(two, llm):
    qid = add_question(two)
    llm.replies(video_ids=[OTHERS])

    answer(qid)

    assert not row(two, qid)["video_ids"]


def test_answer_question_model_failure_is_llm_error_after_one_call(two, llm):
    qid = add_question(two)
    llm.raises = llm.module.APIError("down")

    answer_failing(qid)

    r = row(two, qid)
    assert (r["status"], r["error_reason"], r["answer"]) == ("error", "llm_error", None)
    assert len(llm.calls) == 1


@pytest.mark.parametrize(
    "content",
    [[], [SimpleNamespace(type="text", text="просто текст")],
     [SimpleNamespace(type="tool_use", name="save_answer", input={"answer": 5})]],
    ids=["empty", "text_only", "wrong_input"],
)
def test_answer_question_unusable_model_reply_is_llm_error(two, llm, content):
    qid = add_question(two)
    llm.content = content

    answer_failing(qid)

    r = row(two, qid)
    assert (r["status"], r["error_reason"]) == ("error", "llm_error")


def test_answer_question_failure_before_the_model_is_internal_error(two, llm):
    qid = add_question(two)

    def broken(conn, cursor, statement, parameters, context, executemany):
        if "from videos" in statement.lower():
            raise RuntimeError("database broke")

    event.listen(Engine, "before_cursor_execute", broken)
    try:
        answer_failing(qid)
    finally:
        event.remove(Engine, "before_cursor_execute", broken)

    r = row(two, qid)
    assert (r["status"], r["error_reason"]) == ("error", "internal_error")
    assert llm.calls == []


def test_answer_question_that_cannot_be_saved_as_is_does_not_stay_pending(two, llm):
    qid = add_question(two)
    llm.replies(answer="до\u0000после", video_ids=[A])

    answer_failing(qid)

    assert row(two, qid)["status"] in ("done", "error")


def test_answer_question_older_than_the_queue_ttl_expires_without_a_model_call(two, llm):
    qid = add_question(two, age=600)

    answer_failing(qid)

    r = row(two, qid)
    assert (r["status"], r["error_reason"]) == ("error", "expired")
    assert llm.calls == [] and r["input_tokens"] is None


def test_answer_question_fresh_question_does_not_expire(two, llm):
    qid = add_question(two, age=5)
    llm.replies(video_ids=[A])

    answer(qid)

    assert row(two, qid)["status"] == "done" and len(llm.calls) == 1


@pytest.mark.parametrize(
    "status,reason",
    [("done", None), ("error", "llm_error"), ("error", "expired"), ("error", "queue_unavailable"),
     ("error", "internal_error")],
)
def test_answer_question_finished_question_is_not_processed_again(two, llm, status, reason):
    qid = add_question(two, status=status, reason=reason)
    before = row(two, qid)

    answer(qid)

    assert llm.calls == [] and row(two, qid) == before


def test_answer_question_run_twice_calls_the_model_once(two, llm):
    qid = add_question(two)
    llm.replies(video_ids=[A])

    answer(qid)
    llm.replies(video_ids=[B])
    answer(qid)

    assert len(llm.calls) == 1 and row(two, qid)["video_ids"] == [A]


def test_answer_question_missing_question_makes_no_model_call(two, llm):
    answer(999999)

    assert llm.calls == []


def test_answer_question_leaves_other_questions_pending(two, llm):
    mine = add_question(two)
    theirs = add_question(two, tg=TG_B)

    answer(mine)

    assert row(two, theirs)["status"] == "pending" and row(two, mine)["status"] == "done"


@pytest.mark.parametrize("language,expected", [("en", "на английском"), ("ru", "на русском"), (None, "на украинском")])
def test_answer_question_asks_for_the_language_of_the_bot(db, llm, language, expected):
    db.video(TG_A, "done", ai_summary="борщ")
    db.sql("update users set language = :l", l=language)

    answer(add_question(db))

    (call,) = llm.calls
    assert expected in system_prompt(call) and expected in user_prompt(call)
