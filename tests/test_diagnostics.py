import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import psycopg
import pytest

from app import diagnostics
from app.diagnostics import TESTS, connect, judge, run_test, run_tests
from app.models import DiagnosticResult

DATABASE_TESTS = [name for name in TESTS if name.startswith("database")]


@pytest.fixture
def target(test_database_url, monkeypatch):
    monkeypatch.setenv("TARGET_DATABASE_URL", test_database_url)
    return test_database_url


@pytest.mark.parametrize("name", DATABASE_TESTS)
def test_healthy_database_has_no_problems(target, name):
    result = run_test(name)
    assert result.problem_found is False, result.detail


def test_stopped_database(monkeypatch):
    monkeypatch.setenv("TARGET_DATABASE_URL", "postgresql://demo:secret@127.0.0.1:1/demo")
    assert run_test("database_unreachable").problem_found is True
    assert run_test("database_slow").problem_found is True
    for name in ("database_connections_full", "database_queries_blocked"):
        assert run_test(name).problem_found is None


def test_blocked_query_is_found(target):
    with psycopg.connect(target, autocommit=True) as db:
        db.execute("DROP TABLE IF EXISTS busy; CREATE TABLE busy (id int)")
    with psycopg.connect(target) as holder, psycopg.connect(target) as waiter:
        holder.execute("LOCK TABLE busy")
        blocked = threading.Thread(target=lambda: waiter.execute("SELECT * FROM busy"))
        blocked.start()
        time.sleep(1.3)
        result = run_test("database_queries_blocked")
        holder.rollback()
        blocked.join()
    assert result.problem_found is True
    assert result.detail == "Queries waiting for a lock: 1."


def test_limits_decide_what_is_a_problem(target, monkeypatch):
    monkeypatch.setattr(diagnostics, "SLOW_SECONDS", 0)
    monkeypatch.setattr(diagnostics, "CONNECTIONS_LIMIT", 0)
    assert run_test("database_slow").problem_found is True
    assert run_test("database_connections_full").problem_found is True


def test_target_connection_cannot_change_anything(target):
    with connect() as db, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        db.execute("CREATE TABLE should_not_exist (id int)")


@pytest.mark.parametrize("url", ["", "not a url with secret"])
def test_missing_or_invalid_settings_are_not_a_problem_with_the_system(monkeypatch, url):
    monkeypatch.setenv("TARGET_DATABASE_URL", url)
    monkeypatch.setenv("TARGET_API_URL", url)
    for result in run_tests(TESTS).values():
        assert result.problem_found is None, result
        assert "secret" not in result.detail


def test_wrong_password_is_not_reported_as_unreachable(target, monkeypatch):
    monkeypatch.setenv("TARGET_DATABASE_URL", target.replace("password=incidents", "password=bad"))
    for name in DATABASE_TESTS:
        result = run_test(name)
        assert result.problem_found is None
        assert "authentication failed" in result.detail


@pytest.mark.parametrize("status, found", [(200, False), (404, False), (503, True)])
def test_external_api(monkeypatch, status, found):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("TARGET_API_URL", f"http://127.0.0.1:{server.server_port}/health")
    result = run_test("external_api_failing")
    server.server_close()
    assert result.problem_found is found
    assert str(status) in result.detail


def test_external_api_without_a_reply(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("TARGET_API_URL", "http://127.0.0.1:1/")
    assert run_test("external_api_failing").problem_found is True


@pytest.mark.parametrize(
    "found, decisive, verdict",
    [
        ({}, set(), "untested"),
        ({"a": None}, {"a"}, "untested"),
        ({"a": False}, {"a"}, "ruled_out"),
        ({"a": False}, set(), "inconclusive"),
        ({"a": False, "b": None}, {"a"}, "ruled_out"),
        ({"a": False, "b": None}, {"b"}, "inconclusive"),
        ({"a": False, "b": True, "c": None}, {"a"}, "supported"),
    ],
)
def test_judge(found, decisive, verdict):
    results = [
        DiagnosticResult(name=name, statement="x", problem_found=problem, detail="x")
        for name, problem in found.items()
    ]
    assert judge(results, decisive)[0] == verdict


def test_diagnostics_page_runs_every_test(client):
    results = client.get("/diagnostics").json()
    assert [r["name"] for r in results] == list(TESTS)
