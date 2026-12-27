from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import MAX_LOG_BYTES, app

client = TestClient(app)
SAMPLES = Path(__file__).parent.parent / "samples"


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "name, count",
    [("database_timeout.log", 1), ("missing_key.log", 2), ("failed_http_call.log", 2)],
)
def test_parses_each_sample(name, count):
    response = client.post("/logs/parse", content=(SAMPLES / name).read_bytes())
    assert response.status_code == 200
    assert response.json()["error_count"] == count


@pytest.mark.parametrize("body", [b"", b" \n\n "])
def test_empty_log_is_rejected(body):
    assert client.post("/logs/parse", content=body).status_code == 400


def test_oversized_log_is_rejected():
    assert client.post("/logs/parse", content=b"x" * (MAX_LOG_BYTES + 1)).status_code == 413


def test_invalid_utf8_does_not_crash():
    response = client.post("/logs/parse", content=b"ERROR:web:bad byte \xff here")
    assert response.status_code == 200
    assert response.json()["error_count"] == 1
