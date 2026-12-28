"""Talk to the AI service. This is the only file that knows we use Gemini."""

import logging
import os
from typing import Any, Protocol

import httpx2
from google import genai
from google.genai import types

DEFAULT_MODEL = "gemini-3.8-flash"
CONNECT_SECONDS = 10  # reaching Gemini is quick, so a longer wait means a network problem
ANSWER_SECONDS = 600  # writing the answer can take minutes when Gemini is busy

logger = logging.getLogger("uvicorn.error")


class AIError(Exception):
    """The AI could not answer. The message is safe to show to the user."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class AIProvider(Protocol):
    """What an AI service must offer. To use another one, write a class with these."""

    model: str

    def ask(self, instructions: str, question: str, answer_schema: dict[str, Any]) -> str:
        """Return the answer as JSON text in the shape of answer_schema."""


class Gemini:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        base_url: str | None = None,
        answer_seconds: float = ANSWER_SECONDS,
    ):
        self.model = model
        self.client = genai.Client(
            api_key=api_key,
            enterprise=False,
            http_options=types.HttpOptions(
                base_url=base_url,
                # Set here because the library's own timeout setting takes only one number.
                client_args={"timeout": httpx2.Timeout(answer_seconds, connect=CONNECT_SECONDS)},
                retry_options=types.HttpRetryOptions(attempts=2),
            ),
        )

    def ask(self, instructions: str, question: str, answer_schema: dict[str, Any]) -> str:
        try:
            answer = self.client.interactions.create(
                model=self.model,
                system_instruction=instructions,
                input=question,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": answer_schema,
                },
                # Gemini thinks before it answers. "low" is the fastest level.
                generation_config={"thinking_level": "low"},
                store=False,  # do not keep the conversation for later requests
            )
        except Exception as error:  # the library does not publish its error classes
            logger.error("Gemini request failed: %s (%s)", error, type(error.__cause__).__name__)
            raise explain(error) from error
        if answer.status != "completed" or not answer.output_text:
            logger.error("Gemini gave no answer, status: %s", answer.status)
            raise AIError("Gemini did not finish its answer. Try again.")
        return answer.output_text


def explain(error: Exception) -> AIError:
    cause = error.__cause__
    if isinstance(cause, httpx2.TimeoutException) and not isinstance(cause, httpx2.ConnectTimeout):
        return AIError("Gemini took too long to answer. Try again later.", 504)
    if isinstance(cause, httpx2.TransportError):  # no connection, or it broke halfway
        return AIError(
            "Could not reach Gemini. To find out why, run: python -m app.check_ai", 503
        )
    status = getattr(error, "status_code", None)
    if status == 429:
        return AIError("The Gemini usage limit is reached. Wait a while and try again.", 503)
    if status == 503:
        return AIError("Gemini is too busy right now. Try again in a few minutes.", 503)
    if status in (401, 403) or (status == 400 and "api key" in str(error).lower()):
        return AIError("Gemini did not accept the API key. Check GEMINI_API_KEY in your .env file.")
    if status == 404:
        return AIError("Gemini does not have this model. Check GEMINI_MODEL in your .env file.")
    if status == 400:
        return AIError("Gemini rejected the request. The service log has the details.")
    return AIError("Gemini is not available right now. Try again in a minute.", 503)


def get_ai() -> AIProvider:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise AIError("GEMINI_API_KEY is not set. Add it to your .env file and restart.", 503)
    return Gemini(api_key, os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL)
