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
