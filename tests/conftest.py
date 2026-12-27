"""Give the tests their own database, so they never touch your saved incidents."""

import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.ai import get_ai
from app.main import app
from app.storage import DEFAULT_DATABASE_URL
from tests.helpers import SAMPLES, FakeAI, save

TEST_DATABASE = "incidents_test"


@pytest.fixture(scope="session")
def test_database_url():
    url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    try:
        admin = psycopg.connect(url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError as error:
        pytest.fail(f"Start the database first: docker compose up -d --wait\n{error}", pytrace=False)
    with admin:
        name = sql.Identifier(TEST_DATABASE)
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    return make_conninfo(**{**conninfo_to_dict(url), "dbname": TEST_DATABASE})


@pytest.fixture
def start_service(test_database_url, monkeypatch):
    """Start the service on an empty test database. Can be used more than once in a test."""
    monkeypatch.setenv("DATABASE_URL", test_database_url)
    monkeypatch.setenv("TARGET_DATABASE_URL", test_database_url)
    monkeypatch.setenv("TARGET_API_URL", "")
    with psycopg.connect(test_database_url) as db:
        db.execute("DROP TABLE IF EXISTS reports, investigations, incidents, runbook_sections")
    return lambda: TestClient(app)


@pytest.fixture
def client(start_service):
    with start_service() as client:
        yield client


@pytest.fixture
def ai():
    fake = FakeAI()
    app.dependency_overrides[get_ai] = lambda: fake
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def url(client):
    """Save the sample incident. Returns the address of its investigations."""
    return save(client, (SAMPLES / "database_timeout.log").read_bytes())
