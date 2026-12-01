"""Gemini provider: plain REST `generateContent` with JSON structured output.

See docs/API_NOTES.md (Gemini) for the request shape and gotchas.
The API key goes in the `x-goog-api-key` header only, never in the URL or logs.
"""

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from agent.config import Language, require_env
from agent.providers.base import (
    SUMMARY_SCHEMA,
    Activity,
    AIError,
    Summary,
    parse_summary,
    render_activity,
    system_prompt,
)

log = logging.getLogger(__name__)

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
TIMEOUT_SECONDS = 60
MAX_TRIES = 4  # backoff 2s, 4s, 8s between tries
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class GeminiProvider:
    def __init__(
        self,
        model: str,
        language: Language = "en",
        api_key: str | None = None,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self.language = language
        self._api_key = api_key if api_key is not None else require_env("GEMINI_API_KEY")
        self._session = session or requests.Session()
        self._sleep = sleep

    def _payload(self, activity: Activity) -> dict[str, Any]:
        return {
            "systemInstruction": {"parts": [{"text": system_prompt(self.language)}]},
            "contents": [{"role": "user", "parts": [{"text": render_activity(activity)}]}],
            "generationConfig": {
                "temperature": 0,
                "thinkingConfig": {"thinkingLevel": "minimal"},
                "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": SUMMARY_SCHEMA}},
            },
        }

    def _post(self, payload: dict[str, Any]) -> requests.Response:
        """POST with retries on timeouts, connection errors, 429 and 5xx."""
        url = f"{BASE_URL}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        for attempt in range(1, MAX_TRIES + 1):
            try:
                resp = self._session.post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt == MAX_TRIES:
                    raise AIError(f"Gemini unreachable after {MAX_TRIES} tries: {type(exc).__name__}") from exc
                reason = type(exc).__name__
            else:
                if resp.status_code not in RETRY_STATUSES:
                    return resp
                if attempt == MAX_TRIES:
                    raise AIError(f"Gemini returned {resp.status_code} after {MAX_TRIES} tries: {resp.text[:200]}")
                reason = str(resp.status_code)
            delay = 2**attempt
            log.warning("Gemini try %d failed (%s); retrying in %ds", attempt, reason, delay)
            self._sleep(delay)
        raise AssertionError("unreachable")

    def summarize(self, activity: Activity) -> Summary:
        started = time.monotonic()
        resp = self._post(self._payload(activity))
        if not resp.ok:
            raise AIError(f"Gemini returned {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p["text"] for p in parts if not p.get("thought") and "text" in p)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            # e.g. a safety block has no candidates/content; the body says why.
            raise AIError(f"Gemini response has no text: {resp.text[:200]!r}") from exc

        usage = data.get("usageMetadata", {})
        log.info(
            "Gemini %s: %s prompt / %s output tokens in %.1fs",
            self.model,
            usage.get("promptTokenCount"),
            usage.get("candidatesTokenCount"),
            time.monotonic() - started,
        )
        return parse_summary(text)
