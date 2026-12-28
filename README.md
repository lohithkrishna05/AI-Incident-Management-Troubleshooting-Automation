# AI Incident Management & Troubleshooting Automation

An automated workflow that reads application logs, groups repeated errors into incidents and uses an LLM to suggest root causes. It tests the suggestions, alerts the team in Slack and waits for a person to approve or reject them. Every suggestion is tied to real log lines and to the team's own runbooks.

Built with Python, FastAPI, PostgreSQL, n8n, Slack, Docker and the Google Gemini API.

## Why

When an application fails, an engineer has to find the error in the logs, work out whether it is new, and decide what to check first. This service does that first pass automatically, from the first error to a message in Slack, and leaves the decision to a person.

## How it works

```mermaid
flowchart LR
    A[Failing<br/>application] -->|sends its log| B[n8n webhook]
    B --> C[Parse errors and<br/>stack traces]
    C --> D[(PostgreSQL<br/>incidents)]
    D -->|new incident| E[Find matching<br/>runbook sections]
    E --> F[Hide secrets and<br/>ask Gemini for causes]
    F --> G[Check the evidence and<br/>run read-only tests]
    G --> H[Slack alert]
    H --> I{Human review}
    I -->|Approve| J[Incident report<br/>and Slack message]
    I -->|Reject with a note| E
```

n8n runs the process and the FastAPI service does the work in each step.

1. **Receive.** An application posts its log to an n8n webhook, which passes it to the service.
2. **Parse.** Extracts errors, stack traces and chained exceptions from plain-text Python logs.
3. **Group.** Gives each error a fingerprint, so a repeat raises the count on one incident instead of creating a new one. Only new incidents are investigated.
4. **Retrieve.** Finds the runbook sections that fit the incident with PostgreSQL full-text search.
5. **Investigate.** Asks Gemini for up to three likely causes, most likely first, each with a suggested read-only check.
6. **Verify.** Keeps only causes that point to log lines that exist. It then runs read-only tests against the real system and marks each cause as supported, ruled out, inconclusive or untested, with the reason.
7. **Alert.** n8n posts the causes and test results in Slack with a link to a review form.
8. **Review.** A person approves one cause, which writes an incident report, or rejects them all with a note, which starts a new investigation that uses the note.

The main workflow in n8n:

![The n8n workflow that investigates an incident, alerts Slack and waits for a review](docs/workflow.png)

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
- **A Slack problem does not stop the work.** If a message cannot be sent, the review form still opens and the incident can still be closed.
- **A busy AI does not lose an incident.** When Gemini is overloaded or too slow, n8n says so in Slack and tries again after 2, 5, 10, 20 and 30 minutes.
- **Search needs no extra service.** PostgreSQL full-text search handles a small set of runbooks without a separate vector database.

## Getting started

You need Docker, Python 3.11 or newer, and a [Gemini API key](https://aistudio.google.com/apikey). The commands are for Linux, macOS or WSL.

```bash
git clone https://github.com/lohithkrishna05/AI-Incident-Management-Troubleshooting-Automation.git
cd AI-Incident-Management-Troubleshooting-Automation

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env                    # then add your GEMINI_API_KEY to .env
docker compose up -d --build --wait     # starts the databases, the service and n8n
```

For Slack alerts, create an app at https://api.slack.com/apps, turn on **Incoming Webhooks**, add one for a channel (not a direct message) and put its URL in `.env` as `SLACK_WEBHOOK_URL`. Then run the last command again.

Now break the demo database and let the demo application fail:

```bash
docker compose stop demo-db
python demo/failing_app.py database
```

After a minute or so, the alert appears in Slack. Its link opens the review form, and approving a cause opens the incident report. Start the database again with `docker compose start demo-db`.

| Address | What it is |
| --- | --- |
| http://localhost:5678/home/workflows | The workflows in n8n. The first visit asks you to create a local account. |
| http://localhost:8000/docs | Interactive documentation of the service |

n8n loads the workflows from `n8n/workflows` when it starts. After a change to those files, run `docker compose restart n8n`. This replaces any changes you made to them in the n8n editor.

### Without Slack

Ask n8n for a review of any incident. The reply contains the link to its review form:

```bash
curl http://localhost:5678/webhook/investigate \
  -H "Content-Type: application/json" -d '{"incident_id": 1}'
```

### Without n8n

The service also works on its own, which is handy when you change its code:

```bash
docker compose stop api n8n
docker compose up -d --wait db demo-db
uvicorn app.main:app --reload
```

Then, in a second terminal:

```bash
curl -X POST http://127.0.0.1:8000/logs --data-binary @samples/database_timeout.log
curl -X POST http://127.0.0.1:8000/incidents/1/investigations
curl -X POST http://127.0.0.1:8000/investigations/1/approve \
  -H "Content-Type: application/json" -d '{"cause": 1, "reviewer": "Your name"}'
curl http://127.0.0.1:8000/incidents/1/report
```

If Gemini does not answer, `python -m app.check_ai` shows which step fails.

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

## Webhooks

n8n offers two addresses on http://localhost:5678:

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/webhook/logs` | Send a log. New incidents are investigated automatically. |
| `POST` | `/webhook/investigate` | Start a review of one incident, given as `{"incident_id": 1}` |

## Tests

The tests need the databases from `docker compose`. They use a separate test database, so your saved incidents are not touched.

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
n8n/
  workflows/       the three n8n workflows
  start.sh         loads new or changed workflows, then starts n8n
demo/              a small application that fails on purpose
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
- [x] n8n workflow with Slack alerts

## Limitations

- Reads plain-text Python logs only. JSON logs and other languages are not supported.
- Suggested causes are ideas to check, not confirmed facts. Tests show the state when the investigation runs, so a problem that has already passed can be marked as ruled out.
- The tests look at one database and one external API, set in `.env`.
- Hiding secrets relies on known patterns and cannot catch everything. Use made-up logs with the free Gemini tier, because Google may use that data to improve its products.
- The service and the webhooks have no authentication, so everything listens on your own computer only. The links in Slack therefore open only there.
- A review form stays open for seven days.
