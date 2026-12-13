"""The log records of a failed answer job: the question id, the exception type and location, never any texts."""

import logging
import re

from sqlalchemy import event
from sqlalchemy.engine import Engine
from unit.test_logging import SECRET

from integration.test_worker_ask import add_question, answer_failing, llm, two  # noqa: F401

WHERE = r"app/\S+\.py:\d+ in \S+"


def record_starting(caplog, prefix):
    (record,) = [r for r in caplog.records if r.getMessage().startswith(prefix)]
    assert record.name == "app.worker.ask"
    return record


def test_answer_question_model_failure_logs_a_warning_without_texts(two, llm, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    qid = add_question(two, question=SECRET)
    llm.raises = llm.module.APIError(SECRET)

    answer_failing(qid)

    record = record_starting(caplog, f"question {qid}: model call failed:")
    assert record.levelno == logging.WARNING
    assert re.fullmatch(rf"question {qid}: model call failed: APIError at {WHERE}", record.getMessage())
    assert SECRET not in caplog.text


def test_answer_question_unexpected_failure_logs_an_error_without_texts(two, llm, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    qid = add_question(two, question=SECRET)

    def broken(conn, cursor, statement, parameters, context, executemany):
        if "from videos" in statement.lower():
            raise RuntimeError(SECRET)

    event.listen(Engine, "before_cursor_execute", broken)
    try:
        answer_failing(qid)
    finally:
        event.remove(Engine, "before_cursor_execute", broken)

    record = record_starting(caplog, f"question {qid} failed:")
    assert record.levelno == logging.ERROR
    assert re.fullmatch(rf"question {qid} failed: RuntimeError at {WHERE}", record.getMessage())
    assert SECRET not in caplog.text
