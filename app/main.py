"""HTTP API for incident management."""

import logging
from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from psycopg import Connection, OperationalError

from app import storage
from app.ai import AIError, AIProvider, get_ai
from app.diagnostics import TESTS, run_tests
from app.investigate import investigate
from app.models import (
    Approval,
    DiagnosticResult,
    Incident,
    IncidentSummary,
    Investigation,
    ParseResult,
    Rejection,
    Report,
    RunbookMatch,
    SaveResult,
)
from app.parser import parse_log
from app.report import write_report
from app.runbooks import load_runbooks, runbooks_for, search_runbooks

load_dotenv()  # reads settings such as GEMINI_API_KEY from the .env file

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
            logger.info("Loaded %s runbook sections.", load_runbooks(db))
        app.state.pool = pool
        yield
    except OperationalError:
        logger.error("Cannot reach the database. Start it with: docker compose up -d --wait")
        raise
    finally:
        pool.close()


app = FastAPI(title="AI Incident Management", version="0.7.0", lifespan=lifespan)


@app.exception_handler(OperationalError)
def database_unavailable(request: Request, error: OperationalError) -> JSONResponse:
    logger.error("Database error: %s", error)
    return JSONResponse({"detail": "The database is not available."}, status_code=503)


@app.exception_handler(AIError)
def ai_unavailable(request: Request, error: AIError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status_code)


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
IncidentId = Annotated[int, Path(ge=1, le=MAX_ID)]
InvestigationId = Annotated[int, Path(ge=1, le=MAX_ID)]
AI = Annotated[AIProvider, Depends(get_ai)]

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


def find_incident(db: Connection, incident_id: int) -> Incident:
    incident = storage.get_incident(db, incident_id)
    if incident is None:
        raise HTTPException(404, "There is no incident with this id.")
    return incident


NOT_FOUND = {404: {"description": "No such incident"}}
REVIEW_ERRORS = {
    404: {"description": "No such investigation"},
    409: {"description": "It was already reviewed"},
}


@app.get("/incidents/{incident_id}", responses=NOT_FOUND)
def get_incident(db: Database, incident_id: IncidentId) -> Incident:
    """Show one incident with its latest error and stack trace."""
    return find_incident(db, incident_id)


def ask_ai(request: Request, incident_id: int, ai: AIProvider) -> Investigation:
    """Investigate an incident and save the result."""
    # The database connection is given back while the AI is thinking.
    with request.app.state.pool.connection() as db:
        incident = find_incident(db, incident_id)
        runbooks = runbooks_for(db, incident.latest_error)
        rejected = storage.list_rejected(db, incident_id)
    if not incident.latest_error.log_lines:
        raise HTTPException(
            409, "This incident was saved before log lines were kept. Send its log again first."
        )
    logger.info("Asking %s about incident %s. This can take minutes.", ai.model, incident_id)
    result = investigate(incident, runbooks, rejected, ai)
    with request.app.state.pool.connection() as db:
        return storage.save_investigation(db, incident_id, result)


@app.post("/incidents/{incident_id}/investigations", responses=NOT_FOUND)
def start_investigation(request: Request, incident_id: IncidentId, ai: AI) -> Investigation:
    """Ask the AI for likely root causes and test them. This can take a few minutes."""
    return ask_ai(request, incident_id, ai)


@app.get("/incidents/{incident_id}/investigations", responses=NOT_FOUND)
def list_investigations(db: Database, incident_id: IncidentId) -> list[Investigation]:
    """List the investigations of an incident, newest first."""
    find_incident(db, incident_id)
    return storage.list_investigations(db, incident_id)


def find_undecided(db: Connection, investigation_id: int) -> Investigation:
    investigation = storage.get_investigation(db, investigation_id)
    if investigation is None:
        raise HTTPException(404, "There is no investigation with this id.")
    if investigation.decision != "pending":
        raise HTTPException(409, f"This investigation was already {investigation.decision}.")
    return investigation


def decide(db: Connection, investigation_id: int, decision: Approval | Rejection) -> Investigation:
    saved = storage.save_decision(db, investigation_id, decision)
    if saved is None:  # someone else decided a moment ago
        raise HTTPException(409, "This investigation was already reviewed.")
    return saved


@app.post("/investigations/{investigation_id}/approve", responses=REVIEW_ERRORS)
def approve(db: Database, investigation_id: InvestigationId, approval: Approval) -> Report:
    """Agree with one of the causes. This writes the incident report."""
    investigation = find_undecided(db, investigation_id)
    if not investigation.causes:
        raise HTTPException(409, "This investigation found no causes, so reject it instead.")
    if approval.cause > len(investigation.causes):
        raise HTTPException(
            422, f"This investigation has {len(investigation.causes)} causes. Choose one of them."
        )
    approved = decide(db, investigation_id, approval)
    incident = find_incident(db, approved.incident_id)
    return storage.save_report(db, approved, write_report(incident, approved))


@app.post("/investigations/{investigation_id}/reject", responses=REVIEW_ERRORS)
def reject(
    request: Request, investigation_id: InvestigationId, rejection: Rejection, ai: AI
) -> Investigation:
    """Disagree with the causes. The AI investigates again with your note."""
    with request.app.state.pool.connection() as db:
        find_undecided(db, investigation_id)
        incident_id = decide(db, investigation_id, rejection).incident_id
    try:
        return ask_ai(request, incident_id, ai)
    except AIError as error:
        raise AIError(
            f"Your rejection was saved, but the new investigation failed. {error} "
            f"To try again: POST /incidents/{incident_id}/investigations",
            error.status_code,
        ) from error


@app.get("/incidents/{incident_id}/report", responses=NOT_FOUND)
def get_report(db: Database, incident_id: IncidentId) -> PlainTextResponse:
    """Show the latest incident report as Markdown text."""
    find_incident(db, incident_id)
    report = storage.get_latest_report(db, incident_id)
    if report is None:
        raise HTTPException(404, "There is no report yet. Approve an investigation first.")
    return PlainTextResponse(report.markdown)


@app.get("/incidents/{incident_id}/runbooks", responses=NOT_FOUND)
def list_incident_runbooks(db: Database, incident_id: IncidentId) -> list[RunbookMatch]:
    """Show the runbook sections that fit an incident best. This does not use the AI."""
    return runbooks_for(db, find_incident(db, incident_id).latest_error)


@app.get("/runbooks/search")
def search(
    db: Database,
    q: Annotated[str, Query(min_length=1, max_length=500, examples=["database timeout"])],
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
) -> list[RunbookMatch]:
    """Search the runbooks by words. This does not use the AI."""
    return search_runbooks(db, q, limit)


@app.get("/diagnostics")
def run_diagnostics() -> list[DiagnosticResult]:
    """Run every diagnostic test now. The tests only read, and this does not use the AI."""
    return list(run_tests(TESTS).values())
