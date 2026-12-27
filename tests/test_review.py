import psycopg
import pytest

from app.ai import AIError
from tests.helpers import cause, save


@pytest.fixture
def investigation(client, ai, url):
    ai.reply["causes"] = [
        cause("Database was down", tests=[("database_unreachable", True)], runbooks=[1]),
        cause("Timeout is too short"),
    ]
    return client.post(url).json()


def approve(client, investigation, **body):
    return client.post(f"/investigations/{investigation['id']}/approve", json=body)


def reject(client, investigation, note="Check the network first"):
    return client.post(f"/investigations/{investigation['id']}/reject", json={"note": note})


def test_new_investigation_waits_for_a_decision(investigation):
    assert investigation["decision"] == "pending"
    assert investigation["reviewed_at"] is None


def test_approval_writes_a_report(client, investigation):
    response = approve(client, investigation, cause=2, note="Seen before", reviewer="Asha")
    assert response.status_code == 200, response.text

    text = client.get("/incidents/1/report").text
    assert text == response.json()["markdown"]
    assert text.startswith("# Incident report 1: Timeout is too short\n")
    for expected in [
        "| Service | `payments` |",
        "| Error | `app.db.DatabaseError` |",
        "| Time in the log | 2026-12-27 10:15:06 |",
        "| Approved by | Asha |",
        "Reviewer's note: Seen before",
        "8: TimeoutError: no response from db:5432 after 5 seconds",
        "No automatic test fits this cause.",
        "1. Check that db:5432 accepts connections.",
        "- Database was down (ruled out)",
    ]:
        assert expected in text

    (saved,) = client.get("/incidents/1/investigations").json()
    assert (saved["decision"], saved["approved_cause"]) == ("approved", 2)
    assert client.get("/incidents/1").json()["status"] == "diagnosed"


def test_report_shows_tests_and_runbooks(client, investigation):
    text = approve(client, investigation, cause=1).json()["markdown"]
    assert "- Test verdict: Ruled out." in text
    assert "| The database does not accept connections. | No | Connected in" in text
    assert "in `runbooks/database-timeouts.md`." in text
    assert "| Approved by | Name not given |" in text


def test_text_from_the_log_cannot_change_the_report(client, ai):
    ai.reply["causes"] = [cause(evidence=[1])]
    url = save(client, "ERROR:web:bad ``` | <b>x</b> password=hunter2")
    text = approve(client, client.post(url).json(), cause=1).json()["markdown"]
    assert "| Message | ```` bad ``` \\| <b>x</b> password=[hidden] ```` |" in text
    assert "````text\n1: ERROR:web:bad ```" in text
    assert "hunter2" not in text


def test_rejection_investigates_again_with_the_note(client, ai, investigation):
    response = reject(client, investigation)
    assert response.status_code == 200, response.text
    assert response.json()["id"] != investigation["id"]
    assert response.json()["decision"] == "pending"
    assert "<review>" not in ai.questions[0]
    assert (
        "Rejected causes: Database was down; Timeout is too short\nNote: Check the network first"
        in ai.questions[1]
    )
    newest, oldest = client.get("/incidents/1/investigations").json()
    assert (oldest["decision"], oldest["review_note"]) == ("rejected", "Check the network first")
    assert client.get("/incidents/1/report").status_code == 404


def test_notes_are_not_used_after_an_approval(client, ai, url, investigation):
    second = reject(client, investigation).json()
    approve(client, second, cause=1)
    client.post(url)
    assert "<review>" not in ai.questions[-1]


def test_rejection_is_kept_when_the_ai_fails(client, ai, url, investigation):
    ai.reply = AIError("The limit is reached.", 503)
    response = reject(client, investigation)
    assert response.status_code == 503
    assert "rejection was saved" in response.json()["detail"]
    assert client.get(url).json()[0]["decision"] == "rejected"

    ai.reply = {"summary": "x", "causes": []}
    assert client.post(url).status_code == 200
    assert "Check the network first" in ai.questions[-1]


def test_a_decision_is_final(client, investigation):
    assert approve(client, investigation, cause=1).status_code == 200
    assert approve(client, investigation, cause=2).status_code == 409
    assert reject(client, investigation).status_code == 409


def test_bad_requests(client, ai, url, investigation):
    assert approve(client, investigation).status_code == 422
    assert approve(client, investigation, cause=0).status_code == 422
    assert approve(client, investigation, cause=3).status_code == 422
    assert reject(client, investigation, note="  ").status_code == 422
    assert approve(client, {"id": 999}, cause=1).status_code == 404
    assert reject(client, {"id": 999}).status_code == 404
    assert client.get("/incidents/1/report").status_code == 404
    assert client.get("/incidents/999/report").status_code == 404

    ai.reply["causes"] = []
    assert approve(client, client.post(url).json(), cause=1).status_code == 409


def test_database_from_an_earlier_version_is_upgraded(start_service, ai, test_database_url):
    with start_service() as client:
        client.post(save(client, "ERROR:web:one\n" * 8))
    with psycopg.connect(test_database_url) as db:
        db.execute("DROP TABLE reports")
        for column in ("decision", "approved_cause", "reviewer", "review_note", "reviewed_at"):
            db.execute(f"ALTER TABLE investigations DROP COLUMN {column}")
    with start_service() as client:
        (old,) = client.get("/incidents/1/investigations").json()
        assert old["decision"] == "pending"
        assert approve(client, old, cause=1).status_code == 200
