# AI Incident Management & Troubleshooting Automation

A backend service that reads application logs, groups repeated errors into incidents and uses an LLM to suggest root causes. Every suggestion is tied to real log lines and to the team's own runbooks.

Built with Python, FastAPI, PostgreSQL, Docker and the Google Gemini API.

## Why

When an application fails, an engineer has to find the error in the logs, work out whether it is new, and decide what to check first. This service does that first pass automatically and leaves the decision to a person.

## How it works

```mermaid
flowchart LR
    A[Application log] --> B[Parse errors and<br/>stack traces]
    B --> C[(PostgreSQL<br/>incidents)]
    C --> D[Find matching<br/>runbook sections]
    D --> E[Hide secrets]
    E --> F[Ask Gemini for<br/>root causes]
    F --> G[Check the evidence and<br/>run read-only tests]
    G --> H{Human review}
    H -->|Approve| I[Incident report]
    H -->|Reject with a note| F
```

1. **Parse.** Extracts errors, stack traces and chained exceptions from plain-text Python logs.
2. **Group.** Gives each error a fingerprint, so a repeat raises the count on one incident instead of creating a new one.
3. **Retrieve.** Finds the runbook sections that fit the incident with PostgreSQL full-text search.
4. **Investigate.** Asks Gemini for up to three likely causes, most likely first, each with a suggested read-only check.
5. **Verify.** Keeps only causes that point to log lines that exist. It then runs read-only tests against the real system and marks each cause as supported, ruled out, inconclusive or untested, with the reason.
6. **Review.** A person approves one cause, which writes an incident report, or rejects them all with a note, which starts a new investigation that uses the note.

## Example

The sample log contains a payment that failed because the database did not answer. This is part of a real response from Gemini:

```json
{
  "model": "gemini-3.8-flash",
  "summary": "The application failed to save a charge record because the database query timed out after waiting 5 seconds for a response from the database host.",
  "causes": [
    {
      "title": "Network latency or connectivity issues between application and database",
      "confidence": "medium",
      "evidence": [
        {
          "line": 8,
          "text": "TimeoutError: no response from db:5432 after 5 seconds"
        }
      ],
      "suggested_check": "Run a non-intrusive latency and packet loss check (such as `ping -c 5 db` or testing port reachability with `nc -zv db 5432`) from the application host."
    }
  ]
}
```

## Design decisions

- **Evidence cannot be invented.** The model returns line numbers, not quotes. The service looks up the lines itself and drops any cause without a valid one.
- **A person has the last word.** No report is written until someone approves a cause. The report comes from a template filled with saved findings, so the AI cannot add to it.
- **The AI cannot run commands.** It picks from a fixed list of tests written in this repository, and the target database is opened in read-only mode.
- **Secrets are hidden first.** Common forms of passwords, tokens, private keys, emails and card numbers are masked before any text is sent to the model.
- **Counts stay correct under load.** Each error is saved with one atomic `INSERT ... ON CONFLICT` statement, so simultaneous requests do not create duplicates or lose counts.
- **The LLM can be replaced.** Only one file knows about Gemini. Tests use a stand-in, so they are free and need no API key.
- **Search needs no extra service.** PostgreSQL full-text search handles a small set of runbooks without a separate vector database.

## Getting started

You need Python 3.11 or newer, Docker, and a [Gemini API key](https://aistudio.google.com/apikey). The commands are for Linux, macOS or WSL.

```bash
git clone https://github.com/lohithkrishna05/AI-Incident-Management-Troubleshooting-Automation.git
cd AI-Incident-Management-Troubleshooting-Automation

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env            # then add your GEMINI_API_KEY to .env
docker compose up -d --wait     # starts PostgreSQL and a demo database to test
uvicorn app.main:app --reload
```

In a second terminal, send a sample log. Then investigate the incident, using the `id` from the first reply:

```bash
curl -X POST http://127.0.0.1:8000/logs --data-binary @samples/database_timeout.log
curl -X POST http://127.0.0.1:8000/incidents/1/investigations
```

Read the causes, then approve one, using the `id` from the end of that reply. This writes the report:

```bash
curl -X POST http://127.0.0.1:8000/investigations/1/approve \
  -H "Content-Type: application/json" -d '{"cause": 1, "reviewer": "Your name"}'
curl http://127.0.0.1:8000/incidents/1/report
```

Interactive API documentation is at http://127.0.0.1:8000/docs. If Gemini does not answer, `python -m app.check_ai` shows which step fails.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/logs` | Save the errors in a log as incidents |
| `POST` | `/logs/parse` | Show the errors in a log without saving them |
| `GET` | `/incidents` | List incidents, most recent first |
| `GET` | `/incidents/{id}` | Show one incident with its latest stack trace |
| `POST` | `/incidents/{id}/investigations` | Ask the AI for likely root causes |
| `GET` | `/incidents/{id}/investigations` | List past investigations |
| `POST` | `/investigations/{id}/approve` | Approve a cause and write the incident report |
| `POST` | `/investigations/{id}/reject` | Reject the causes and investigate again with a note |
| `GET` | `/incidents/{id}/report` | Show the latest incident report as Markdown |
| `GET` | `/incidents/{id}/runbooks` | Show the runbook sections that fit an incident |
| `GET` | `/runbooks/search?q=` | Search the runbooks |
| `GET` | `/diagnostics` | Run every diagnostic test now, without the AI |

## Tests

The tests need the database from `docker compose`. They use a separate test database, so your saved incidents are not touched.

```bash
python -m pytest
```

## Project structure

```text
app/
  main.py          HTTP endpoints
  parser.py        finds errors and stack traces in logs
  storage.py       saves incidents, investigations and reports
  runbooks.py      loads and searches the runbooks
  redact.py        hides secrets
  investigate.py   builds the question and checks the answer
  diagnostics.py   read-only tests that check the causes
  report.py        writes the incident report
  ai.py            talks to Gemini
  check_ai.py      diagnoses the connection to Gemini
runbooks/          sample troubleshooting guides
samples/           made-up logs to try
tests/
```

## Roadmap

- [x] Log parser
- [x] Incident storage
- [x] AI investigation
- [x] Runbook retrieval
- [x] Diagnostic tests that support or rule out each cause
- [x] Human approval and incident reports
- [ ] n8n workflow with Slack alerts

## Limitations

- Reads plain-text Python logs only. JSON logs and other languages are not supported.
- Suggested causes are ideas to check, not confirmed facts. Tests show the state when the investigation runs, so a problem that has already passed can be marked as ruled out.
- The tests look at one database and one external API, set in `.env`.
- Hiding secrets relies on known patterns and cannot catch everything. Use made-up logs with the free Gemini tier, because Google may use that data to improve its products.
- There is no authentication, so the service should run on a trusted machine only.
