"""HTTP API for incident management."""

import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse
from psycopg import Connection, OperationalError

from app import storage
from app.models import Incident, IncidentSummary, ParseResult, SaveResult
from app.parser import parse_log

MAX_LOG_BYTES = 1_000_000
MAX_ID = 2**63 - 1  # the largest number PostgreSQL can use as an id

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Connect to the database when the service starts, and disconnect when it stops."""
    pool = storage.create_pool()
    try:
        pool.open(wait=True, timeout=10)
        with pool.connection() as db:
            storage.create_tables(db)
        app.state.pool = pool
        yield
    except OperationalError:
        logger.error("Cannot reach the database. Start it with: docker compose up -d --wait")
        raise
    finally:
        pool.close()


app = FastAPI(title="AI Incident Management", version="0.2.0", lifespan=lifespan)


@app.exception_handler(OperationalError)
def database_unavailable(request: Request, error: OperationalError) -> JSONResponse:
    logger.error("Database error: %s", error)
    return JSONResponse({"detail": "The database is not available."}, status_code=503)


def get_db(request: Request) -> Iterator[Connection]:
    """Lend a connection to one request. Its changes are all saved, or none are."""
    with request.app.state.pool.connection() as db:
        yield db


async def read_log(request: Request) -> str:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_LOG_BYTES:
            raise HTTPException(413, "The log is larger than 1 MB. Send it in parts.")

    text = body.decode("utf-8-sig", errors="replace")
    if not text.strip():
        raise HTTPException(400, "The log is empty.")
    return text


Database = Annotated[Connection, Depends(get_db, scope="function")]
LogText = Annotated[str, Depends(read_log)]

# Describes the plain-text body on the /docs page.
LOG_DOCS = {
    "openapi_extra": {
        "requestBody": {
            "required": True,
            "content": {"text/plain": {"schema": {"type": "string"}}},
        }
    },
    "responses": {
        400: {"description": "The log is empty"},
        413: {"description": "The log is larger than 1 MB"},
    },
}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/logs/parse", **LOG_DOCS)
def parse(text: LogText) -> ParseResult:
    """Show the errors in a plain-text Python log without saving them."""
    return parse_log(text)


@app.post("/logs", **LOG_DOCS)
def save(text: LogText, db: Database) -> SaveResult:
    """Save the errors in a plain-text Python log as incidents."""
    result = parse_log(text)
    return SaveResult(
        lines_read=result.lines_read,
        unrecognized_lines=result.unrecognized_lines,
        error_count=result.error_count,
        incidents=storage.save_errors(db, result.errors),
    )


@app.get("/incidents")
def list_incidents(
    db: Database,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_ID)] = 0,
) -> list[IncidentSummary]:
    """List incidents, most recently seen first."""
    return storage.list_incidents(db, limit, offset)


@app.get("/incidents/{incident_id}", responses={404: {"description": "No such incident"}})
def get_incident(db: Database, incident_id: Annotated[int, Path(ge=1, le=MAX_ID)]) -> Incident:
    """Show one incident with its latest error and stack trace."""
    incident = storage.get_incident(db, incident_id)
    if incident is None:
        raise HTTPException(404, "There is no incident with this id.")
    return incident
