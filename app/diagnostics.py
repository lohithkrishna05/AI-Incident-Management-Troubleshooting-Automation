"""Test the AI's guesses against the real system.

The AI can only pick tests from the list at the end of this file. It never writes a
command itself. Every test only reads, and the database connection is opened in
read-only mode, so PostgreSQL refuses any change.

Each test checks one statement that describes a problem. If the statement is true now,
that supports a cause it fits. If it is false, that rules the cause out only when the AI
said beforehand that the cause cannot be right without it.
"""

import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import httpx2
import psycopg

from app.models import DiagnosticResult, Verdict

SLOW_SECONDS = 1.0
CONNECTIONS_LIMIT = 0.8  # part of the allowed connections
BLOCKED_SECONDS = 1

# These mean that our own settings are wrong, not that the database has a problem.
SETTINGS_ERRORS = ("authentication failed", "does not exist", "pg_hba.conf", "no password supplied")


class CannotRun(Exception):
    """The test could not be done, so it says nothing about the problem."""


@dataclass
class Outcome:
    problem_found: bool
    detail: str


@dataclass
class Diagnostic:
    statement: str
    run: Callable[[], Outcome]


def run_tests(names: Iterable[str]) -> dict[str, DiagnosticResult]:
    """Run each named test once. Names that are not in the list are ignored."""
    return {name: run_test(name) for name in dict.fromkeys(names) if name in TESTS}


def run_test(name: str) -> DiagnosticResult:
    test = TESTS[name]
    try:
        outcome = test.run()
    except CannotRun as reason:
        return DiagnosticResult(name=name, statement=test.statement, detail=f"Not tested: {reason}")
    return DiagnosticResult(
        name=name,
        statement=test.statement,
        problem_found=outcome.problem_found,
        detail=outcome.detail,
    )


def judge(results: list[DiagnosticResult], decisive: set[str]) -> tuple[Verdict, str]:
    """Decide what the test results say about a cause, and why.

    A decisive test is one that rules the cause out when it finds no problem.
    """
    found = [r.name for r in results if r.problem_found]
    clear = [r.name for r in results if r.problem_found is False]
    ruled_out = [name for name in clear if name in decisive]
    if found:
        return "supported", f"The problem was found by: {', '.join(found)}."
    if ruled_out:
        return "ruled_out", f"The problem was not found by: {', '.join(ruled_out)}."
    if clear:
        return "inconclusive", "The tests found no problem, but they cannot rule this cause out."
    if results:
        return "untested", "None of the chosen tests could run. See their details."
    return "untested", "No test in the list fits this cause."


def connect() -> psycopg.Connection:
    url = os.environ.get("TARGET_DATABASE_URL", "").strip()
    if not url:
        raise CannotRun("TARGET_DATABASE_URL is not set in the .env file.")
    try:
        return psycopg.connect(
            url,
            autocommit=True,
            connect_timeout=5,
            tcp_user_timeout=10_000,  # milliseconds
            options="-c default_transaction_read_only=on -c statement_timeout=5s",
        )
    except psycopg.ProgrammingError:  # the error text can contain the password
        raise CannotRun("TARGET_DATABASE_URL is not a valid database address.") from None


def query_one(sql: str) -> tuple:
    """Run one query on the target database and return its only row."""
    try:
        with connect() as db:
            return db.execute(sql).fetchone()
    except psycopg.Error as error:
        raise CannotRun(first_line(error)) from error


def database_unreachable() -> Outcome:
    start = time.monotonic()
    try:
        connect().close()
    except psycopg.OperationalError as error:
        if is_settings_error(error):
            raise CannotRun(first_line(error)) from error
        return Outcome(True, f"Could not connect: {first_line(error)}")
    return Outcome(False, f"Connected in {time.monotonic() - start:.2f} seconds.")


def database_slow() -> Outcome:
    try:
        db = connect()
    except psycopg.OperationalError as error:
        if is_settings_error(error):
            raise CannotRun(first_line(error)) from error
        return Outcome(True, f"There was no answer: {first_line(error)}")
    try:
        with db:
            times = []
            for _ in range(5):
                start = time.monotonic()
                db.execute("SELECT 1")
                times.append(time.monotonic() - start)
    except psycopg.errors.QueryCanceled:
        return Outcome(True, "A simple query got no answer within 5 seconds.")
    except psycopg.Error as error:
        raise CannotRun(first_line(error)) from error
    typical = sorted(times)[2]
    return Outcome(typical > SLOW_SECONDS, f"A simple query took {typical * 1000:.1f} ms.")


def database_connections_full() -> Outcome:
    used, allowed = query_one(
        "SELECT sum(numbackends)::int, current_setting('max_connections')::int "
        "FROM pg_stat_database"
    )
    return Outcome(used >= allowed * CONNECTIONS_LIMIT, f"{used} of {allowed} are in use.")


def database_queries_blocked() -> Outcome:
    (blocked,) = query_one(
        "SELECT count(DISTINCT pid) FROM pg_locks "
        f"WHERE NOT granted AND waitstart < clock_timestamp() - interval '{BLOCKED_SECONDS}s'"
    )
    return Outcome(blocked > 0, f"Queries waiting for a lock: {blocked}.")


def external_api_failing() -> Outcome:
    url = os.environ.get("TARGET_API_URL", "").strip()
    if not url:
        raise CannotRun("TARGET_API_URL is not set in the .env file.")
    try:
        with httpx2.stream("GET", url, timeout=10) as response:
            status = response.status_code
    except (httpx2.InvalidURL, httpx2.UnsupportedProtocol):
        raise CannotRun("TARGET_API_URL is not a valid web address.") from None
    except httpx2.HTTPError as error:
        return Outcome(True, f"No reply: {type(error).__name__}.")
    return Outcome(status >= 500, f"It replied with HTTP status {status}.")


def is_settings_error(error: Exception) -> bool:
    return any(text in str(error) for text in SETTINGS_ERRORS)


def first_line(error: Exception) -> str:
    return (str(error).strip().splitlines() or [type(error).__name__])[0]


TESTS = {
    "database_unreachable": Diagnostic(
        "The database does not accept connections.", database_unreachable
    ),
    "database_slow": Diagnostic(
        f"The database does not answer a simple query within {SLOW_SECONDS:g} second.",
        database_slow,
    ),
    "database_connections_full": Diagnostic(
        f"At least {CONNECTIONS_LIMIT:.0%} of the allowed database connections are in use.",
        database_connections_full,
    ),
    "database_queries_blocked": Diagnostic(
        "Database queries are waiting for locks held by other queries.",
        database_queries_blocked,
    ),
    "external_api_failing": Diagnostic(
        "The external API does not reply, or replies with a server error (HTTP 5xx).",
        external_api_failing,
    ),
}
