"""Find errors and stack traces in plain-text Python logs.

The work happens in two steps:

1. Split the log into records. A line such as "2026-12-27 10:15:02,123 ERROR
   payments: ..." starts a record; the lines below it belong to that record.
2. Turn each record into zero or more errors by reading its tracebacks.
"""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime

from app.models import ErrorEvent, ExceptionInfo, Frame, ParseResult

ERROR_LEVELS = {"ERROR", "CRITICAL", "FATAL"}
QUIET_LEVELS = {"DEBUG", "INFO"}
LINES_BEFORE = 10  # how much of the log before an error is kept with it

LEVEL = r"(?P<level>DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL|FATAL)"
NAME = r"(?P<service>[A-Za-z_][\w.\-]*)"

TIMESTAMP = re.compile(
    r"^\[?(?P<timestamp>\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?"
    r"(?:Z|[+-]\d\d:?\d\d)?)\]?\s*(?:[-|]\s+)?(?P<rest>.*)$"
)

# What can follow a timestamp, most specific first.
AFTER_TIMESTAMP = [
    # payments - ERROR - message
    re.compile(rf"^{NAME}\s+[-|]\s+{LEVEL}\s+[-|]\s+(?P<message>.*)$"),
    # ERROR in payments: message   (Flask)
    re.compile(rf"^\[?{LEVEL}\]?\s+in\s+{NAME}:\s+(?P<message>.*)$"),
    # ERROR [payments] message
    re.compile(rf"^\[?{LEVEL}\]?\s+\[{NAME}\]:?\s+(?P<message>.*)$"),
    # ERROR payments: message   |   ERROR - payments - message
    re.compile(rf"^\[?{LEVEL}\]?\s+(?:[-|]\s+)?{NAME}(?::|\s+[-|])\s+(?P<message>.*)$"),
    # ERROR message   |   ERROR: message
    re.compile(rf"^\[?{LEVEL}\]?:?(?:\s+[-|])?(?:\s+(?P<message>.*))?$"),
]

WITHOUT_TIMESTAMP = [
    # ERROR:payments:message   (logging.basicConfig default)
    re.compile(rf"^{LEVEL}:{NAME}:(?P<message>.*)$"),
    # ERROR:    message   (Uvicorn)
    re.compile(rf"^{LEVEL}:\s+(?P<message>.*)$"),
]

TRACEBACK_START = "Traceback (most recent call last):"
CHAIN_MARKERS = {
    "During handling of the above exception, another exception occurred:",
    "The above exception was the direct cause of the following exception:",
}
FRAME = re.compile(r'^\s+File "(?P<file>.+)", line (?P<line>\d{1,9})(?:, in (?P<function>.+))?$')
EXCEPTION = re.compile(r"^(?P<type>[A-Za-z_][\w.<>]*)(?::\s?(?P<message>.*))?$")
ANSI_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


@dataclass
class Record:
    """A log line and the lines that belong to it."""

    start: int  # index of the first line
    lines: list[str] = field(default_factory=list)
    is_logged: bool = False  # False for text before the first log line
    timestamp: datetime | None = None
    level: str | None = None
    service: str | None = None
    message: str = ""


@dataclass
class Traceback:
    """A traceback, including any exceptions chained before it."""

    start: int
    end: int
    exceptions: list[ExceptionInfo]


def parse_log(text: str) -> ParseResult:
    lines = split_lines(text)
    errors: list[ErrorEvent] = []
    unrecognized = 0

    for record in split_records(lines):
        tracebacks = read_tracebacks(record)
        for error in errors_from(record, tracebacks):
            first = max(0, error.start_line - 1 - LINES_BEFORE)
            error.log_start_line = first + 1
            error.log_lines = lines[first : error.end_line]
            errors.append(error)
        if not record.is_logged:
            covered = {i for t in tracebacks for i in range(t.start, t.end + 1)}
            unrecognized += sum(
                1
                for i, line in enumerate(record.lines, record.start)
                if line.strip() and i not in covered
            )

    return ParseResult(
        lines_read=len(lines),
        unrecognized_lines=unrecognized,
        error_count=len(errors),
        errors=errors,
    )


def split_lines(text: str) -> list[str]:
    # PostgreSQL cannot store the NUL character, which damaged logs can contain.
    text = ANSI_COLOUR.sub("", text).replace("\r\n", "\n").replace("\x00", "")
    lines = [line.rstrip() for line in text.split("\n")]
    if lines[-1] == "":
        lines.pop()
    return lines


def split_records(lines: list[str]) -> list[Record]:
    records: list[Record] = []
    for index, line in enumerate(lines):
        record = read_log_line(line, index)
        if record:
            records.append(record)
        elif not records:
            records.append(Record(start=index))
        records[-1].lines.append(line)
    return records


def read_log_line(line: str, index: int) -> Record | None:
    """Return a new record if this line starts one."""
    stamped = TIMESTAMP.match(line)
    text = stamped["rest"] if stamped else line
    patterns = AFTER_TIMESTAMP if stamped else WITHOUT_TIMESTAMP

    record = Record(start=index, is_logged=True)
    if stamped:
        record.timestamp = to_datetime(stamped["timestamp"])
        record.message = text

    for pattern in patterns:
        match = pattern.match(text)
        if match:
            found = match.groupdict()
            record.level = {"WARN": "WARNING"}.get(found["level"], found["level"])
            record.service = found.get("service")
            record.message = (found["message"] or "").strip()
            return record
    return record if stamped else None


def to_datetime(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace(",", "."))
    except ValueError:  # looks like a date but is not one, such as month 13
        return None


def read_tracebacks(record: Record) -> list[Traceback]:
    lines = record.lines
    found: list[Traceback] = []
    chained = False  # True once a marker links the next traceback to the last
    i = 0
    while i < len(lines):
        if lines[i] in CHAIN_MARKERS:
            chained = bool(found)
        elif lines[i] == TRACEBACK_START:
            exception, last = read_exception(lines, i)
            end = record.start + last
            if chained:
                found[-1].exceptions.append(exception)
                found[-1].end = end
            else:
                found.append(Traceback(record.start + i, end, [exception]))
            chained = False
            i = last
        i += 1
    return found


def read_exception(lines: list[str], start: int) -> tuple[ExceptionInfo, int]:
    """Read one traceback. Returns the exception and the index of its last line."""
    frames: list[Frame] = []
    last = start
    for i in range(start + 1, len(lines)):
        line = lines[i]
        frame = FRAME.match(line)
        if frame:
            frames.append(
                Frame(file=frame["file"], line=int(frame["line"]), function=frame["function"])
            )
        elif line and not line[0].isspace():
            # The first unindented line names the exception.
            match = EXCEPTION.match(line)
            if not match:
                break
            message = [match["message"] or ""]
            last = i
            # A message can run over several lines; a blank line ends it.
            while last + 1 < len(lines) and lines[last + 1] not in ("", TRACEBACK_START):
                last += 1
                message.append(lines[last])
            return (
                ExceptionInfo(type=match["type"], message="\n".join(message), frames=frames),
                last,
            )
        last = i
    return ExceptionInfo(frames=frames), last  # the log was cut off


def errors_from(record: Record, tracebacks: list[Traceback]) -> list[ErrorEvent]:
    if not tracebacks:
        if record.level not in ERROR_LEVELS:
            return []
        return [build_error(record, None)]

    errors = []
    # An error line can be followed by a traceback that it logged itself. A traceback
    # under a routine INFO line was printed by something else, so the line's details
    # do not describe it. The same goes for a second, unrelated traceback.
    owns_first = record.is_logged and record.level not in QUIET_LEVELS
    for position, traceback in enumerate(tracebacks):
        source = record if owns_first and position == 0 else Record(start=traceback.start)
        errors.append(build_error(source, traceback))
    return errors


def build_error(record: Record, traceback: Traceback | None) -> ErrorEvent:
    if traceback:
        end = traceback.end
        *earlier, exception = traceback.exceptions
    else:
        used = [i for i, line in enumerate(record.lines) if line.strip()]
        end = record.start + used[-1]
        earlier, exception = [], None

    return ErrorEvent(
        fingerprint=fingerprint(record.service, record.message, exception),
        start_line=record.start + 1,
        end_line=end + 1,
        timestamp=record.timestamp,
        level=record.level,
        service=record.service,
        message=record.message,
        exception=exception,
        earlier_exceptions=earlier,
    )


def fingerprint(service: str | None, message: str, exception: ExceptionInfo | None) -> str:
    """Give repeats of the same error the same short id.

    With a stack trace, the id depends on the exception type and the path through the
    code. Line numbers are left out so that an unrelated edit does not change it.
    Without one, it depends on the message with its changing parts removed.
    """
    if exception and exception.frames:
        parts = [exception.type or ""]
        parts += [f"{short_path(f.file)}:{f.function}" for f in exception.frames]
    else:
        parts = [exception.type or "" if exception else "", without_values(message)]
    text = "\n".join([service or "", *parts])
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def short_path(path: str) -> str:
    """Keep the last two parts, so the install folder does not matter."""
    return "/".join(re.split(r"[\\/]", path)[-2:])


def without_values(message: str) -> str:
    message = re.sub(r"'[^']*'|\"[^\"]*\"", "<text>", message)
    message = re.sub(r"\b0x[0-9a-fA-F]+\b", "<id>", message)
    message = re.sub(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", "<id>", message)
    return re.sub(r"\d+", "<n>", message)
