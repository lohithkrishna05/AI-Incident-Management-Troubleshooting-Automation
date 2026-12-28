"""Save incidents, investigations and reports in PostgreSQL."""

import os
from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.models import (
    Approval,
    ErrorEvent,
    Incident,
    IncidentSummary,
    Investigation,
    NewInvestigation,
    Rejection,
    Report,
    SavedIncident,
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


def save_errors(db: Connection, errors: list[ErrorEvent]) -> list[SavedIncident]:
    """Save every error and return the incidents they belong to, without repeats."""
    saved: dict[int, SavedIncident] = {}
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
        # A count of 1 means that this error created the incident. Repeats of a new
        # error later in the same log do not make it old.
        known = saved.get(row["id"])
        is_new = known.is_new if known else row["count"] == 1
        saved[row["id"]] = SavedIncident(**row, is_new=is_new)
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


def get_investigation(db: Connection, investigation_id: int) -> Investigation | None:
    row = db.execute("SELECT * FROM investigations WHERE id = %s", (investigation_id,)).fetchone()
    return Investigation(**row) if row else None


def save_decision(
    db: Connection, investigation_id: int, decision: Approval | Rejection
) -> Investigation | None:
    """Save a decision. Returns None if there already was one, because it is final."""
    approved = isinstance(decision, Approval)
    row = db.execute(
        """
        UPDATE investigations
        SET decision = %s, approved_cause = %s, reviewer = %s, review_note = %s,
            reviewed_at = now()
        WHERE id = %s AND decision = 'pending'
        RETURNING *
        """,
        (
            "approved" if approved else "rejected",
            decision.cause if approved else None,
            decision.reviewer,
            decision.note,
            investigation_id,
        ),
    ).fetchone()
    return Investigation(**row) if row else None


def list_rejected(db: Connection, incident_id: int) -> list[Investigation]:
    """Return the rejected investigations since the last approval, oldest first, 3 at most."""
    rows = db.execute(
        """
        SELECT * FROM investigations
        WHERE incident_id = %(id)s AND decision = 'rejected' AND reviewed_at > COALESCE(
            (SELECT max(reviewed_at) FROM investigations
             WHERE incident_id = %(id)s AND decision = 'approved'),
            '-infinity')
        ORDER BY reviewed_at DESC LIMIT 3
        """,
        {"id": incident_id},
    )
    return [Investigation(**row) for row in rows][::-1]


def save_report(db: Connection, investigation: Investigation, markdown: str) -> Report:
    db.execute(
        "UPDATE incidents SET status = 'diagnosed' WHERE id = %s", (investigation.incident_id,)
    )
    row = db.execute(
        "INSERT INTO reports (incident_id, investigation_id, markdown) "
        "VALUES (%s, %s, %s) RETURNING *",
        (investigation.incident_id, investigation.id, markdown),
    ).fetchone()
    return Report(**row)


def get_latest_report(db: Connection, incident_id: int) -> Report | None:
    row = db.execute(
        "SELECT * FROM reports WHERE incident_id = %s ORDER BY id DESC LIMIT 1", (incident_id,)
    ).fetchone()
    return Report(**row) if row else None
