"""Check what we send to Gemini and how we read its replies, using a local server."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.ai import AIError, Gemini


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.requests.append((self.path, self.headers, json.loads(body)))
            time.sleep(self.server.delay)
            reply = json.dumps(self.server.reply).encode()
            self.send_response(self.server.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.status, server.reply, server.delay = [], 200, {}, 0
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def gemini(server, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    return Gemini("test-key", "test-model", base_url=f"http://127.0.0.1:{server.server_port}")


def test_request_and_answer(server, gemini):
    server.reply = {
        "id": "1",
        "status": "completed",
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": '{"a": 1}'}]}],
    }
    assert gemini.ask("Be brief.", "Why?", {"type": "object"}) == '{"a": 1}'
    ((path, headers, body),) = server.requests
    assert path.endswith("/interactions")
    assert headers["x-goog-api-key"] == "test-key"
    assert body["model"] == "test-model"
    assert body["system_instruction"] == "Be brief."
    assert body["input"] == "Why?"
    assert body["response_format"]["schema"] == {"type": "object"}
    assert body["generation_config"] == {"thinking_level": "low"}
    assert body["store"] is False


@pytest.mark.parametrize(
    "status, message, expected, our_status",
    [
        (400, "API key not valid.", "did not accept the API key", 502),
        (403, "Forbidden", "did not accept the API key", 502),
        (404, "No such model", "GEMINI_MODEL", 502),
        (400, "Bad schema", "rejected the request", 502),
        (429, "Quota", "usage limit", 503),
        (503, "Overloaded", "too busy", 503),
        (500, "Broken", "not available", 503),
    ],
)
def test_errors_are_explained(server, gemini, status, message, expected, our_status):
    server.status = status
    server.reply = {"error": {"code": status, "message": message}}
    with pytest.raises(AIError, match=expected) as caught:
        gemini.ask("", "Why?", {})
    assert caught.value.status_code == our_status


def test_unfinished_answer(server, gemini):
    server.reply = {"id": "1", "status": "failed", "steps": []}
    with pytest.raises(AIError, match="did not finish"):
        gemini.ask("", "Why?", {})


def test_slow_answer(server, gemini):
    server.delay = 0.5
    slow = Gemini("test-key", base_url=f"http://127.0.0.1:{server.server_port}", answer_seconds=0.1)
    with pytest.raises(AIError, match="took too long") as caught:
        slow.ask("", "Why?", {})
    assert caught.value.status_code == 504
    assert len(server.requests) == 1


def test_no_connection(server, gemini):
    server.shutdown()
    server.server_close()
    with pytest.raises(AIError, match="Could not reach Gemini"):
        gemini.ask("", "Why?", {})
