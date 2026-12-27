"""Save incidents and their investigations in PostgreSQL."""

import os
from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.models import (
    ErrorEvent,
    Incident,
    IncidentSummary,
    Investigation,
    NewInvestigation,
)

# The default matches compose.yaml. Set DATABASE_URL to use another database.
DEFAULT_DATABASE_URL = "postgresql://incidents:incidents@127.0.0.1:5433/incidents"
SCHEMA = Path(__file__).with_name("schema.sql")

SUMMARY_COLUMNS = "id, fingerprint, status, service, error_type, message, count, first_seen, last_seen"

# One statement both looks for the fingerprint and saves, so two requests that arrive
# together cannot create two incidents for the same error.
SAVE_ERROR = f"""
    INSERT INTO incidents (fingerprint, service, error_type, message, latest_error)
    VALUES (%(fingerprint)s, %(service)s, %(error_type)s, %(message)s, %(latest_error)s)
    ON CONFLICT (fingerprint) DO UPDATE SET
        count = incidents.count + 1,
        last_seen = now(),
        message = EXCLUDED.message,
        latest_error = EXCLUDED.latest_error
    RETURNING {SUMMARY_COLUMNS}
"""


def create_pool() -> ConnectionPool:
    """Prepare a set of reusable database connections. Call open() before use."""
    return ConnectionPool(
        os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
        kwargs={"row_factory": dict_row, "connect_timeout": 5},
        min_size=1,
        max_size=5,
        timeout=5,
        check=ConnectionPool.check_connection,  # replaces connections lost in a restart
        open=False,
    )


def create_tables(db: Connection) -> None:
    db.execute(SCHEMA.read_text(encoding="utf-8"))


def save_errors(db: Connection, errors: list[ErrorEvent]) -> list[IncidentSummary]:
    """Save every error and return the incidents they belong to, without repeats."""
    saved: dict[int, IncidentSummary] = {}
    # A fixed order stops two requests from each waiting for a row the other holds.
    # Sorting keeps repeats of one error in log order, so the newest is saved last.
    for error in sorted(errors, key=lambda e: e.fingerprint):
        exception = error.exception
        row = db.execute(
            SAVE_ERROR,
            {
                "fingerprint": error.fingerprint,
                "service": error.service,
                "error_type": exception.type if exception else None,
                "message": error.message or (exception.message if exception else ""),
                "latest_error": Jsonb(error.model_dump(mode="json")),
            },
        ).fetchone()
        saved[row["id"]] = IncidentSummary(**row)
    return sorted(saved.values(), key=lambda incident: incident.id)


def list_incidents(db: Connection, limit: int, offset: int) -> list[IncidentSummary]:
    rows = db.execute(
        f"SELECT {SUMMARY_COLUMNS} FROM incidents ORDER BY last_seen DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    )
    return [IncidentSummary(**row) for row in rows]


def get_incident(db: Connection, incident_id: int) -> Incident | None:
    row = db.execute(
        f"SELECT {SUMMARY_COLUMNS}, latest_error FROM incidents WHERE id = %s", (incident_id,)
    ).fetchone()
    return Incident(**row) if row else None


def save_investigation(db: Connection, incident_id: int, new: NewInvestigation) -> Investigation:
    row = db.execute(
        """
        INSERT INTO investigations (incident_id, model, summary, causes)
        VALUES (%s, %s, %s, %s) RETURNING *
        """,
        (incident_id, new.model, new.summary, Jsonb(new.model_dump(mode="json")["causes"])),
    ).fetchone()
    return Investigation(**row)


def list_investigations(db: Connection, incident_id: int) -> list[Investigation]:
    rows = db.execute(
        "SELECT * FROM investigations WHERE incident_id = %s ORDER BY id DESC", (incident_id,)
    )
    return [Investigation(**row) for row in rows]
