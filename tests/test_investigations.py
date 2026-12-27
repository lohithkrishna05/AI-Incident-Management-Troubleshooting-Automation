"""These tests use a stand-in for the AI, so they are free and need no API key."""

import json
from pathlib import Path

import psycopg
import pytest

from app.ai import AIError, get_ai
from app.main import app

SAMPLES = Path(__file__).parent.parent / "samples"


def cause(title="Database was slow", evidence=(8,), runbooks=(), tests=()):
    return {
        "title": title,
        "explanation": "The query got no reply in time.",
        "confidence": "high",
        "evidence_lines": list(evidence),
        "suggested_check": "Check that db:5432 accepts connections.",
        "runbook_numbers": list(runbooks),
        "tests": [{"name": name, "rules_out": rules_out} for name, rules_out in tests],
    }


class FakeAI:
    model = "fake-model"

    def __init__(self):
        self.reply = {"summary": "The database did not answer.", "causes": [cause()]}
        self.questions = []

    def ask(self, instructions, question, answer_schema):
        self.questions.append(question)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


@pytest.fixture
def ai():
    fake = FakeAI()
    app.dependency_overrides[get_ai] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


def save(client, log):
    response = client.post("/logs", content=log)
    return f"/incidents/{response.json()['incidents'][0]['id']}/investigations"


@pytest.fixture
def url(client):
    return save(client, (SAMPLES / "database_timeout.log").read_bytes())


def test_causes_quote_the_real_log_lines(client, ai, url):
    response = client.post(url)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["model"] == "fake-model"
    assert result["summary"] == "The database did not answer."
    assert result["causes"][0]["evidence"] == [
        {"line": 8, "text": "TimeoutError: no response from db:5432 after 5 seconds"}
    ]
    assert client.get(url).json() == [result]


def test_order_is_kept_and_only_three_causes_are_used(client, ai, url):
    ai.reply["causes"] = [cause(title) for title in "abcd"]
    assert [c["title"] for c in client.post(url).json()["causes"]] == ["a", "b", "c"]


def test_causes_without_real_evidence_are_dropped(client, ai, url):
    ai.reply["causes"] = [cause("made up", [999]), cause("none", []), cause("mixed", [999, 8, 8])]
    (kept,) = client.post(url).json()["causes"]
    assert kept["title"] == "mixed"
    assert [e["line"] for e in kept["evidence"]] == [8]


def test_ai_may_say_it_does_not_know(client, ai, url):
    ai.reply = {"summary": "The log does not show enough.", "causes": []}
    response = client.post(url)
    assert response.status_code == 200
    assert response.json()["causes"] == []


def test_ai_sees_numbered_lines_from_before_the_error(client, ai, url):
    client.post(url)
    assert "\n1: 2026-12-27 10:15:01,004 INFO payments: Received" in ai.questions[0]
    assert "\n8: TimeoutError" in ai.questions[0]
    assert "Returned 503" not in ai.questions[0]


def test_secrets_never_reach_the_ai_or_the_evidence(client, ai):
    log = "INFO:web:login password=hunter2\nERROR:web:connect to postgresql://app:hunter2@db failed"
    ai.reply["causes"] = [cause(evidence=[1, 2])]
    result = client.post(save(client, log)).json()
    assert "hunter2" not in ai.questions[0]
    assert "hunter2" not in json.dumps(result)
    assert "postgresql://app:[hidden]@db" in ai.questions[0]


def test_long_errors_are_shortened_from_the_middle(client, ai):
    frames = "\n".join(f'  File "a.py", line {n}, in run' for n in range(500))
    log = f"ERROR:web:failed\nTraceback (most recent call last):\n{frames}\nValueError: {'x' * 9000}"
    client.post(save(client, log))
    lines = ai.questions[0].split("<log>\n")[1].split("\n</log>")[0].split("\n")
    assert len(lines) == 200
    assert lines[0].startswith("1: ") and lines[-1].startswith("503: ValueError")
    assert max(map(len, lines)) < 510


@pytest.mark.parametrize("reply", ["not json", '{"summary": "no causes"}', "[]"])
def test_unreadable_answer_is_an_error_and_is_not_saved(client, ai, url, reply):
    ai.reply = reply
    assert client.post(url).status_code == 502
    assert client.get(url).json() == []


def test_ai_failure_is_reported(client, ai, url):
    ai.reply = AIError("The limit is reached.", 503)
    response = client.post(url)
    assert response.status_code == 503
    assert response.json()["detail"] == "The limit is reached."


def test_missing_key_is_explained(client, url, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    response = client.post(url)
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]


def test_incident_from_before_this_version(client, ai, url, test_database_url):
    with psycopg.connect(test_database_url) as db:
        db.execute("UPDATE incidents SET latest_error = latest_error - 'log_lines' - 'log_start_line'")
    assert client.post(url).status_code == 409


def test_unknown_incident(client, ai):
    assert client.post("/incidents/999/investigations").status_code == 404
    assert client.get("/incidents/999/investigations").status_code == 404


def test_causes_name_the_runbook_sections_they_used(client, ai, url):
    ai.reply["causes"] = [cause(runbooks=[1, 1, 99]), cause(runbooks=[])]
    first, second = client.post(url).json()["causes"]
    best = client.get(url.replace("investigations", "runbooks")).json()[0]
    assert first["runbooks"] == [{k: best[k] for k in ("file", "title", "heading")}]
    assert second["runbooks"] == []
    assert '<runbook number="1">\nDatabase timeouts: ' in ai.questions[0]


def test_investigation_works_without_a_matching_runbook(client, ai):
    ai.reply["causes"] = [cause(evidence=[1], runbooks=[1])]
    result = client.post(save(client, "ERROR:shop:purple zebra")).json()
    assert result["causes"][0]["runbooks"] == []
    assert "<runbook" not in ai.questions[0]


UNREACHABLE = "postgresql://demo:demo@127.0.0.1:1/demo"


def test_tests_decide_the_verdict(client, ai, url):
    ai.reply["causes"] = [
        cause("down", tests=[("database_unreachable", True)]),
        cause("overloaded", tests=[("database_unreachable", False), ("database_slow", False)]),
        cause("setting is wrong", tests=[]),
    ]
    down, overloaded, setting = client.post(url).json()["causes"]
    assert down["verdict"] == "ruled_out"
    assert down["tests"][0]["detail"].startswith("Connected")
    assert (setting["verdict"], setting["tests"]) == ("untested", [])
    assert setting["verdict_reason"] == "No test in the list fits this cause."
    assert overloaded["verdict"] == "inconclusive"


def test_ai_cannot_run_anything_outside_the_list(client, ai, url):
    ai.reply["causes"] = [cause(tests=[("rm -rf /", True)])]
    (result,) = client.post(url).json()["causes"]
    assert (result["verdict"], result["tests"]) == ("untested", [])


def test_unreachable_database_supports_the_cause(client, ai, url, monkeypatch):
    monkeypatch.setenv("TARGET_DATABASE_URL", UNREACHABLE)
    ai.reply["causes"] = [
        cause("down", tests=[("database_unreachable", True)]),
        cause("slow", tests=[("database_slow", False)]),
        cause("locks", tests=[("database_queries_blocked", True)]),
    ]
    result = client.post(url).json()
    assert [c["verdict"] for c in result["causes"]] == ["supported", "supported", "untested"]
    assert "could run" in result["causes"][2]["verdict_reason"]
    assert client.get(url).json() == [result]


def test_investigation_from_before_tests_existed(client, ai, url, test_database_url):
    client.post(url)
    with psycopg.connect(test_database_url) as db:
        db.execute("UPDATE investigations SET causes = causes #- '{0,verdict}' #- '{0,verdict_reason}'")
    assert client.get(url).json()[0]["causes"][0]["verdict_reason"].startswith("This was")
