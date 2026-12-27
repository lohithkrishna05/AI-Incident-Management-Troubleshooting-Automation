import io
import logging
from datetime import datetime
from pathlib import Path

import pytest

from app.parser import parse_log

SAMPLES = Path(__file__).parent.parent / "samples"


def parse_sample(name):
    return parse_log((SAMPLES / name).read_text())


def test_database_timeout_keeps_the_original_cause():
    result = parse_sample("database_timeout.log")
    assert result.error_count == 1
    assert result.unrecognized_lines == 0

    error = result.errors[0]
    assert error.timestamp == datetime(2026, 12, 27, 10, 15, 6, 17000)
    assert (error.level, error.service) == ("ERROR", "payments")
    assert error.message == "Could not save charge for order 48213"
    assert (error.start_line, error.end_line) == (2, 17)

    assert error.exception.type == "app.db.DatabaseError"
    assert error.exception.message == "charge was not saved"
    assert [(f.function, f.line) for f in error.exception.frames] == [
        ("save_charge", 27),
        ("run_query", 43),
    ]
    assert [e.type for e in error.earlier_exceptions] == ["TimeoutError"]


def test_missing_key_repeats_share_a_fingerprint():
    first, second = parse_sample("missing_key.log").errors
    assert first.exception.type == "KeyError"
    assert first.exception.message == "'email'"
    assert first.message != second.message
    assert first.fingerprint == second.fingerprint


def test_failed_http_call_has_no_traceback():
    result = parse_sample("failed_http_call.log")
    first, second = result.errors  # the warning is not an error
    assert first.exception is None
    assert first.service == "shipping"
    assert (first.start_line, first.end_line) == (3, 3)
    assert first.fingerprint == second.fingerprint


@pytest.mark.parametrize(
    "line, level, service, message",
    [
        ("2026-12-27 10:00:00 ERROR payments: failed", "ERROR", "payments", "failed"),
        ("2026-12-27T10:00:00Z CRITICAL failed again", "CRITICAL", None, "failed again"),
        ("2026-12-27 10:00:00,123 - a.b - ERROR - failed", "ERROR", "a.b", "failed"),
        ("2026-12-27 10:00:00 | ERROR | worker | failed", "ERROR", "worker", "failed"),
        ("2026-12-27 10:00:00 [ERROR] failed again", "ERROR", None, "failed again"),
        ("2026-12-27 10:00:00 ERROR [worker] failed", "ERROR", "worker", "failed"),
        ("[2026-12-27 10:00:00,123] ERROR in app: failed", "ERROR", "app", "failed"),
        ("ERROR:root:failed", "ERROR", "root", "failed"),
        ("ERROR:    Exception in ASGI application", "ERROR", None, "Exception in ASGI application"),
        ("\x1b[31mERROR\x1b[0m:    failed again", "ERROR", None, "failed again"),
        ("2026-12-27 10:00:00 ERROR", "ERROR", None, ""),
    ],
)
def test_log_line_formats(line, level, service, message):
    (error,) = parse_log(line).errors
    assert (error.level, error.service, error.message) == (level, service, message)


def test_reads_what_python_really_logs():
    def fail():
        try:
            {}["missing"]
        except KeyError:
            int("not a number")

    output = io.StringIO()
    logger = logging.getLogger("real")
    logger.propagate = False
    handler = logging.StreamHandler(output)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    try:
        fail()
    except ValueError:
        logger.exception("It broke")
    finally:
        logger.removeHandler(handler)

    (error,) = parse_log(output.getvalue()).errors
    assert (error.service, error.message) == ("real", "It broke")
    assert error.exception.type == "ValueError"
    assert error.exception.frames[-1].function == "fail"
    assert [e.type for e in error.earlier_exceptions] == ["KeyError"]


TRACEBACK = """Traceback (most recent call last):
  File "/srv/app/jobs.py", line 8, in run
    raise RuntimeError("stopped")
RuntimeError: stopped"""


def test_traceback_without_a_log_line():
    (error,) = parse_log(TRACEBACK).errors
    assert error.exception.type == "RuntimeError"
    assert error.level is None and error.timestamp is None
    assert (error.start_line, error.end_line) == (1, 4)


def test_traceback_below_an_info_line_does_not_borrow_its_details():
    (error,) = parse_log(f"2026-12-27 10:00:00 INFO web: Started\n{TRACEBACK}").errors
    assert error.message == "" and error.service is None
    assert (error.start_line, error.end_line) == (2, 5)


def test_two_unrelated_tracebacks_are_two_errors():
    result = parse_log(f"{TRACEBACK}\n{TRACEBACK}\n\n{TRACEBACK}")
    assert [(e.start_line, e.end_line) for e in result.errors] == [(1, 4), (5, 8), (10, 13)]


def test_multiline_exception_message():
    log = TRACEBACK + "\n[SQL: SELECT 1]\n\nServer stopped"
    result = parse_log(log)
    assert result.errors[0].exception.message == "stopped\n[SQL: SELECT 1]"
    assert result.unrecognized_lines == 1


def test_syntax_error_frame_has_no_function():
    log = (
        "Traceback (most recent call last):\n"
        '  File "/srv/app/main.py", line 3, in <module>\n'
        "    import jobs\n"
        '  File "/srv/app/jobs.py", line 2\n'
        "    def run(\n"
        "           ^\n"
        "SyntaxError: '(' was never closed"
    )
    (error,) = parse_log(log).errors
    assert error.exception.type == "SyntaxError"
    assert error.exception.frames[-1].function is None


def test_cut_off_traceback_keeps_its_frames():
    cut = "\n".join(TRACEBACK.split("\n")[:3])
    (error,) = parse_log(f"ERROR:web:failed\n{cut}\n").errors
    assert error.exception.type is None
    assert len(error.exception.frames) == 1
    assert error.end_line == 4


def test_windows_line_endings():
    (error,) = parse_log(TRACEBACK.replace("\n", "\r\n") + "\r\n").errors
    assert error.exception.message == "stopped"


def test_text_that_is_not_a_log():
    result = parse_log("hello\n\nthere was an error somewhere\n")
    assert result.errors == []
    assert result.unrecognized_lines == 2


def test_impossible_date_keeps_the_error():
    (error,) = parse_log("2026-13-45 10:00:00 ERROR web: failed").errors
    assert error.timestamp is None
    assert error.message == "failed"


def test_fingerprint_ignores_line_numbers_and_install_folder():
    moved = TRACEBACK.replace("line 8", "line 90").replace("/srv/", "/home/me/")
    other = TRACEBACK.replace("in run", "in stop")
    a, b, c = (parse_log(t).errors[0].fingerprint for t in (TRACEBACK, moved, other))
    assert a == b
    assert a != c


def test_fingerprint_separates_services():
    a, b = parse_log("ERROR:web:failed\nERROR:worker:failed").errors
    assert a.fingerprint != b.fingerprint
