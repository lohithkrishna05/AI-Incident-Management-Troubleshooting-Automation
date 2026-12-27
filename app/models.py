"""Shapes of the data the API returns."""

from datetime import datetime

from pydantic import BaseModel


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


class SaveResult(BaseModel):
    lines_read: int
    unrecognized_lines: int
    error_count: int
    incidents: list[IncidentSummary]
