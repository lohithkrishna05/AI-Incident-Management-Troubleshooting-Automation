from pathlib import Path

import pytest

from app.runbooks import RUNBOOK_FOLDER, search_words, split_sections

SAMPLES = Path(__file__).parent.parent / "samples"

RUNBOOK = """# Slow pages

Use this when pages are slow.

## Look at the graphs

Open the dashboard.

```bash
## not a heading
top
```

## Empty section

## Restart

Ask first.
"""


def test_split_sections():
    assert split_sections(RUNBOOK) == [
        ("Slow pages", "Overview", "Use this when pages are slow."),
        (
            "Slow pages",
            "Look at the graphs",
            "Open the dashboard.\n\n```bash\n## not a heading\ntop\n```",
        ),
        ("Slow pages", "Restart", "Ask first."),
    ]


def test_search_words_splits_python_names_and_drops_common_words():
    assert search_words("TimeoutError: the request failed, TimeoutError 502!") == [
        "timeouterror",
        "timeout",
        "the",
        "502",
    ]


def search(client, text, **params):
    response = client.get("/runbooks/search", params={"q": text, **params})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    "text, file, heading",
    [
        ("database timeout", "database-timeouts.md", None),
        ("rate limit", "external-api-failures.md", "Check for rate limits"),
        ("disk is full", "disk-full.md", None),
        ("too many connections", "database-timeouts.md", "Check for too many connections"),
    ],
)
def test_search_finds_the_right_section(client, text, file, heading):
    best = search(client, text)[0]
    assert best["file"] == file
    assert heading in (None, best["heading"])


def test_search_matches_other_forms_of_a_word(client):
    assert search(client, "retry")[0]["heading"] == "Check the retries"


@pytest.mark.parametrize("text", ["the", "zebra", "!!! | & :* ' \\ (", "'; DROP zebra; --"])
def test_search_without_a_match_is_empty(client, text):
    assert search(client, text) == []


def test_search_limits(client):
    assert len(search(client, "check", limit=2)) == 2
    assert client.get("/runbooks/search", params={"q": ""}).status_code == 422


@pytest.mark.parametrize(
    "name, file",
    [
        ("database_timeout.log", "database-timeouts.md"),
        ("missing_key.log", "missing-data.md"),
        ("failed_http_call.log", "external-api-failures.md"),
    ],
)
def test_each_sample_finds_its_runbook(client, name, file):
    saved = client.post("/logs", content=(SAMPLES / name).read_bytes()).json()["incidents"][0]
    matches = client.get(f"/incidents/{saved['id']}/runbooks").json()
    assert matches[0]["file"] == file
    assert len(matches) <= 3


def test_unknown_incident(client):
    assert client.get("/incidents/999/runbooks").status_code == 404


def test_restart_picks_up_changed_files(start_service, monkeypatch, tmp_path):
    (tmp_path / "slow.md").write_text(RUNBOOK, encoding="utf-8")
    monkeypatch.setattr("app.runbooks.load_runbooks.__defaults__", (tmp_path,))
    with start_service() as client:
        assert search(client, "dashboard")[0]["title"] == "Slow pages"
    (tmp_path / "slow.md").unlink()
    with start_service() as client:
        assert search(client, "dashboard") == []


def test_every_runbook_has_a_title_and_sections():
    for path in RUNBOOK_FOLDER.glob("*.md"):
        sections = split_sections(path.read_text(encoding="utf-8"))
        assert len(sections) > 1, path.name
        assert sections[0][0] != "Untitled", path.name
