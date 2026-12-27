"""Find the runbook sections that fit a problem.

A runbook is a Markdown file that explains how to look into one kind of problem. Each
"## " section is stored on its own, so a search returns the part that matters.
"""

import re
from pathlib import Path

from psycopg import Connection

from app.models import ErrorEvent, RunbookMatch

RUNBOOK_FOLDER = Path(__file__).parent.parent / "runbooks"
MAX_WORDS = 100

# Words that are in most errors or runbooks, so they say nothing about the problem.
COMMON_WORDS = set(
    "app application call called could error errors exception fail failed failure file got "
    "handling line name none object raise raised read request response return returned run "
    "service srv use user value when".split()
)

# A section matches when it contains any of the words. Matches in a title or heading
# count more than matches in the text, and the best match comes first.
SEARCH = """
    SELECT file, title, heading, content, round(ts_rank(search, query)::numeric, 3)::float AS score
    FROM runbook_sections, to_tsquery('english', %(words)s) AS query
    WHERE search @@ query
    ORDER BY ts_rank(search, query) DESC, file, position
    LIMIT %(limit)s
"""


def load_runbooks(db: Connection, folder: Path = RUNBOOK_FOLDER) -> int:
    """Replace the stored sections with what is in the files now. Returns how many."""
    sections = [
        (path.name, position, *section)
        for path in sorted(folder.glob("*.md"))
        for position, section in enumerate(split_sections(path.read_text(encoding="utf-8")))
    ]
    db.execute("DELETE FROM runbook_sections")
    with db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO runbook_sections (file, position, title, heading, content) "
            "VALUES (%s, %s, %s, %s, %s)",
            sections,
        )
    return len(sections)


def split_sections(text: str) -> list[tuple[str, str, str]]:
    """Split a runbook into (title, heading, content), one for each "## " heading."""
    title = "Untitled"
    parts: list[tuple[str, list[str]]] = [("Overview", [])]
    in_code = False
    for line in text.splitlines():
        if line.startswith("```"):
            in_code = not in_code  # a "#" inside a code block is not a heading
        if not in_code and line.startswith("# "):
            title = line[2:].strip()
        elif not in_code and line.startswith("## "):
            parts.append((line[3:].strip(), []))
        else:
            parts[-1][1].append(line)
    sections = [(title, heading, "\n".join(lines).strip()) for heading, lines in parts]
    return [section for section in sections if section[2]]


def search_runbooks(db: Connection, text: str, limit: int = 3) -> list[RunbookMatch]:
    """Return the sections that fit the text best, best first."""
    words = search_words(text)
    if not words:
        return []
    rows = db.execute(SEARCH, {"words": " | ".join(words), "limit": limit})
    return [RunbookMatch(**row) for row in rows]


def runbooks_for(db: Connection, error: ErrorEvent, limit: int = 3) -> list[RunbookMatch]:
    """Return the sections that fit an error best, best first."""
    texts = [error.message]
    for exception in [*error.earlier_exceptions, error.exception]:
        if exception:
            texts += [(exception.type or "").split(".")[-1], exception.message]
    return search_runbooks(db, "\n".join(texts), limit)


def search_words(text: str) -> list[str]:
    """Pick the words to search for, without repeats.

    Only letters and digits are kept, so nothing in the text can be read as a search
    command. "TimeoutError" also gives "timeout", because runbooks use plain words.
    """
    words = []
    for word in re.findall(r"[A-Za-z0-9]+", text):
        words += [word, *re.findall(r"[A-Z]?[a-z]+", word)]
    useful = [w.lower() for w in words if len(w) > 2 and w.lower() not in COMMON_WORDS]
    return list(dict.fromkeys(useful))[:MAX_WORDS]
