from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SAMPLES = Path(__file__).parent.parent / "samples"


def send(client, log):
    response = client.post("/logs", content=log)
    assert response.status_code == 200, response.text
    return response.json()


def send_sample(client, name):
    return send(client, (SAMPLES / name).read_bytes())


def test_same_log_twice_is_one_incident_with_a_count_of_two(client):
    first = send_sample(client, "database_timeout.log")["incidents"][0]
    second = send_sample(client, "database_timeout.log")["incidents"][0]
    assert (first["count"], second["count"]) == (1, 2)
    assert (first["is_new"], second["is_new"]) == (True, False)
    assert first["id"] == second["id"]
    assert first["first_seen"] == second["first_seen"]
    assert second["last_seen"] > first["last_seen"]
    assert len(client.get("/incidents").json()) == 1


def test_repeats_inside_one_log_are_counted(client):
    result = send_sample(client, "missing_key.log")
    assert result["error_count"] == 2
    (incident,) = result["incidents"]
    assert incident["count"] == 2
    assert incident["is_new"]  # the repeat came in the same log
    # The latest occurrence is the one that is kept.
    assert incident["message"] == "Exception on /users/52 [GET]"


def test_incidents_survive_a_restart(start_service):
    with start_service() as client:
        send_sample(client, "database_timeout.log")
    with start_service() as client:
        (incident,) = client.get("/incidents").json()
        assert incident["count"] == 1


def test_open_one_incident(client):
    saved = send_sample(client, "database_timeout.log")["incidents"][0]
    incident = client.get(f"/incidents/{saved['id']}").json()
    assert incident["status"] == "open"
    assert incident["service"] == "payments"
    assert incident["error_type"] == "app.db.DatabaseError"
    error = incident["latest_error"]
    assert error["timestamp"] == "2026-12-27T10:15:06.017000"
    assert error["exception"]["frames"][-1]["function"] == "run_query"
    assert error["earlier_exceptions"][0]["type"] == "TimeoutError"


def test_list_is_newest_first_and_can_be_paged(client):
    for name in ("first", "second", "third"):
        send(client, f"ERROR:{name}:failed")
    services = [i["service"] for i in client.get("/incidents").json()]
    assert services == ["third", "second", "first"]
    page = client.get("/incidents", params={"limit": 1, "offset": 1}).json()
    assert [i["service"] for i in page] == ["second"]


def test_log_without_errors_saves_nothing(client):
    assert send(client, "INFO:web:all good")["incidents"] == []
    assert client.get("/incidents").json() == []


def test_parse_does_not_save(client):
    client.post("/logs/parse", content="ERROR:web:failed")
    assert client.get("/incidents").json() == []


def test_traceback_without_a_log_line_uses_the_exception_message(client):
    log = 'Traceback (most recent call last):\n  File "a.py", line 1, in run\nValueError: bad input'
    assert send(client, log)["incidents"][0]["message"] == "bad input"


def test_requests_at_the_same_time_lose_no_counts(client):
    logs = ["ERROR:a:x\nERROR:b:x\nERROR:c:x", "ERROR:c:x\nERROR:b:x\nERROR:a:x"] * 20
    with ThreadPoolExecutor(8) as threads:
        list(threads.map(lambda log: send(client, log), logs))
    assert [i["count"] for i in client.get("/incidents").json()] == [40, 40, 40]


@pytest.mark.parametrize(
    "log",
    [
        b"ERROR:web:odd \x00 byte",
        "ERROR:web:café 🔥".encode(),
        b"ERROR:web:'; DROP TABLE incidents; --",
    ],
)
def test_unusual_text_is_saved(client, log):
    send(client, log)
    assert len(client.get("/incidents").json()) == 1


@pytest.mark.parametrize(
    "path, status",
    [
        ("/incidents/999", 404),
        ("/incidents/0", 422),
        ("/incidents/abc", 422),
        (f"/incidents/{10**30}", 422),
        ("/incidents?limit=1000", 422),
    ],
)
def test_bad_requests(client, path, status):
    assert client.get(path).status_code == status
