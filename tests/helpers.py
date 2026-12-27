"""A stand-in for the AI, so the tests are free and need no API key."""

import json
from pathlib import Path

SAMPLES = Path(__file__).parent.parent / "samples"


def cause(title="Database was slow", evidence=(8,), runbooks=(), tests=()):
    return {
        "title": title,
        "explanation": "The query got no reply in time.",
        "confidence": "high",
        "evidence_lines": list(evidence),
        "suggested_check": "Check that db:5432 accepts connections.",
        "runbook_numbers": list(runbooks),
        "tests": [{"name": name, "rules_out": rules_out} for name, rules_out in tests],
    }


class FakeAI:
    model = "fake-model"

    def __init__(self):
        self.reply = {"summary": "The database did not answer.", "causes": [cause()]}
        self.questions = []

    def ask(self, instructions, question, answer_schema):
        self.questions.append(question)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def save(client, log):
    response = client.post("/logs", content=log)
    return f"/incidents/{response.json()['incidents'][0]['id']}/investigations"
