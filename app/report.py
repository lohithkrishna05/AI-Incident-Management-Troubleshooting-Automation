"""Write an incident report in Markdown from findings that a person approved.

The report is filled in from a template, not written by the AI, so it can only contain
what was saved and reviewed.
"""

import re
from datetime import UTC, datetime

from app.models import Cause, Incident, Investigation
from app.redact import hide_secrets

VERDICTS = {
    "supported": "Supported",
    "ruled_out": "Ruled out",
    "inconclusive": "Inconclusive",
    "untested": "Untested",
}


def write_report(incident: Incident, investigation: Investigation) -> str:
    """Investigation must be approved, so that it says which cause was chosen."""
    number = investigation.approved_cause
    cause = investigation.causes[number - 1]
    others = [c for i, c in enumerate(investigation.causes, 1) if i != number]
    logged_at = incident.latest_error.timestamp

    parts = [
        f"# Incident report {incident.id}: {one_line(cause.title)}",
        table(
            ["", ""],
            [
                ["Service", code(incident.service) if incident.service else "Unknown"],
                ["Error", code(incident.error_type) if incident.error_type else "Not given"],
                ["Message", code(hide_secrets(incident.message)) if incident.message else "None"],
                ["Times received", str(incident.count)],
                ["First received", when(incident.first_seen)],
                ["Last received", when(incident.last_seen)],
                ["Time in the log", f"{logged_at:%Y-%m-%d %H:%M:%S}" if logged_at else "None"],
                ["Approved by", one_line(investigation.reviewer) or "Name not given"],
                ["Approved at", when(investigation.reviewed_at)],
            ],
        ),
        "## What happened",
        one_line(investigation.summary),
        "## Likely cause",
        f"**{one_line(cause.title)}**",
        one_line(cause.explanation),
        f"- AI confidence: {cause.confidence}\n"
        f"- Test verdict: {VERDICTS[cause.verdict]}. {one_line(cause.verdict_reason)}",
    ]
    if investigation.review_note:
        parts.append(f"Reviewer's note: {one_line(investigation.review_note)}")
    parts += [
        "## Evidence from the log",
        code_block("\n".join(f"{e.line}: {e.text}" for e in cause.evidence)),
        "## Test results",
        test_results(cause),
        "## Next steps",
        next_steps(cause),
    ]
    if others:
        parts += [
            "## Other causes considered",
            "\n".join(f"- {one_line(c.title)} ({VERDICTS[c.verdict].lower()})" for c in others),
        ]
    parts += [
        "---",
        f"Causes suggested by {investigation.model} and approved by a person. "
        "The tests show the state when the investigation ran, at "
        f"{when(investigation.created_at)}.",
    ]
    return "\n\n".join(parts) + "\n"


def test_results(cause: Cause) -> str:
    if not cause.tests:
        return "No automatic test fits this cause."
    found = {True: "Yes", False: "No", None: "Could not run"}
    rows = [[t.statement, found[t.problem_found], t.detail] for t in cause.tests]
    return table(["Problem looked for", "Found", "Details"], rows)


def next_steps(cause: Cause) -> str:
    steps = [one_line(cause.suggested_check)]
    steps += [f'Follow "{r.heading}" in `runbooks/{r.file}`.' for r in cause.runbooks]
    return "\n".join(f"{number}. {step}" for number, step in enumerate(steps, 1))


def table(header: list[str], rows: list[list[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(
        "| " + " | ".join(one_line(cell).replace("|", "\\|") for cell in line) + " |"
        for line in lines
    )


def one_line(text: str) -> str:
    return " ".join(text.split())


def code(text: str) -> str:
    """Show text from the log exactly as it is, even if it looks like Markdown."""
    fence = "`" * (longest_backticks(text) + 1)
    space = " " if "`" in text else ""
    return f"{fence}{space}{one_line(text)}{space}{fence}"


def code_block(text: str) -> str:
    fence = "`" * max(3, longest_backticks(text) + 1)
    return f"{fence}text\n{text}\n{fence}"


def longest_backticks(text: str) -> int:
    return max(map(len, re.findall("`+", text)), default=0)


def when(time: datetime) -> str:
    return f"{time.astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"
