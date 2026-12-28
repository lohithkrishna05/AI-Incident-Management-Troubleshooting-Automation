"""Shapes of the data the API returns."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Frame(BaseModel):
    """One step of a stack trace."""

    file: str
    line: int
    function: str | None = None


class ExceptionInfo(BaseModel):
    """An exception and the stack trace that led to it."""

    type: str | None = None  # None when the log was cut off before the exception
    message: str = ""
    frames: list[Frame] = []


class ErrorEvent(BaseModel):
    """One error found in a log."""

    fingerprint: str
    start_line: int  # 1-based position in the submitted log
    end_line: int
    timestamp: datetime | None = None
    level: str | None = None
    service: str | None = None
    message: str = ""
    exception: ExceptionInfo | None = None
    # Exceptions raised before this one in a chained traceback, oldest first.
    earlier_exceptions: list[ExceptionInfo] = []
    # The error as it appears in the log, with a few lines from before it.
    log_start_line: int = 1
    log_lines: list[str] = []


class ParseResult(BaseModel):
    lines_read: int
    unrecognized_lines: int
    error_count: int
    errors: list[ErrorEvent]


class IncidentSummary(BaseModel):
    """One problem being tracked, however many times it has happened."""

    id: int
    fingerprint: str
    status: str
    service: str | None
    error_type: str | None
    message: str
    count: int
    # When this service received the error. The time in the log is in latest_error.
    first_seen: datetime
    last_seen: datetime


class Incident(IncidentSummary):
    latest_error: ErrorEvent


class SavedIncident(IncidentSummary):
    is_new: bool  # False when the same error was already known


class SaveResult(BaseModel):
    lines_read: int
    unrecognized_lines: int
    error_count: int
    incidents: list[SavedIncident]


class Evidence(BaseModel):
    """A log line that supports a cause."""

    line: int
    text: str


class RunbookSection(BaseModel):
    """One part of a runbook."""

    file: str
    title: str
    heading: str


class RunbookMatch(RunbookSection):
    """A section that fits a problem. A higher score is a better fit."""

    content: str
    score: float


class DiagnosticResult(BaseModel):
    """What a diagnostic test found when the investigation ran."""

    name: str
    statement: str  # the problem that the test looks for
    problem_found: bool | None = None  # None when the test could not run
    detail: str


Verdict = Literal[
    "supported",  # a test found the problem
    "ruled_out",  # a test that settles the question did not find it
    "inconclusive",  # tests ran and found nothing, but the cause is still possible
    "untested",  # no test fits, or none could run
]


class Cause(BaseModel):
    title: str
    explanation: str
    confidence: Literal["high", "medium", "low"]
    evidence: list[Evidence]
    suggested_check: str
    runbooks: list[RunbookSection] = []  # the runbook sections the AI used
    verdict: Verdict = "untested"  # what the tests say about this cause
    verdict_reason: str = "This was saved by an earlier version."
    tests: list[DiagnosticResult] = []


class NewInvestigation(BaseModel):
    """What the AI suggests. These are ideas to check, not confirmed facts."""

    model: str
    summary: str
    causes: list[Cause]  # most likely first


class Investigation(NewInvestigation):
    id: int
    incident_id: int
    created_at: datetime
    # The decision of the person who reviewed it.
    decision: Literal["pending", "approved", "rejected"]
    approved_cause: int | None  # 1 is the first cause in the list
    reviewer: str
    review_note: str
    reviewed_at: datetime | None


class Approval(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    cause: int = Field(ge=1, description="The cause you agree with. 1 is the first in the list.")
    note: str = Field("", max_length=1000)
    reviewer: str = Field("", max_length=100, description="Your name, for the report")


class Rejection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    note: str = Field(
        min_length=1, max_length=1000, description="What is wrong, or what to look at instead"
    )
    reviewer: str = Field("", max_length=100, description="Your name")


class Report(BaseModel):
    id: int
    incident_id: int
    investigation_id: int
    created_at: datetime
    markdown: str
