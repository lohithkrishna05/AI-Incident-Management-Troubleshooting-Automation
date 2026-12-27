"""HTTP API for the log parser."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.models import ParseResult
from app.parser import parse_log

MAX_LOG_BYTES = 1_000_000

app = FastAPI(title="AI Incident Management", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/logs/parse",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/plain": {"schema": {"type": "string"}}},
        }
    },
    responses={
        400: {"description": "The log is empty"},
        413: {"description": "The log is larger than 1 MB"},
    },
)
async def parse(request: Request) -> ParseResult:
    """Extract errors and stack traces from a plain-text Python log."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_LOG_BYTES:
            raise HTTPException(413, "The log is larger than 1 MB. Send it in parts.")

    text = body.decode("utf-8-sig", errors="replace")
    if not text.strip():
        raise HTTPException(400, "The log is empty.")
    return await run_in_threadpool(parse_log, text)
