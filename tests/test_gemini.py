import json
from typing import Any

import pytest
import requests
from fakes import response
from test_ai import make_activity

from agent import ai
from agent.providers.base import AIError, RemainingItem
from agent.providers.gemini import MAX_TRIES, GeminiProvider

KEY = "test-key-123"


def gemini_body(text: str, **extra: Any) -> dict[str, Any]:
    return {"candidates": [{"content": {"parts": [{"text": text}]}}], **extra}


class PostSession:
    """Queued results for session.post; records every call."""

    def __init__(self, *results: requests.Response | Exception) -> None:
        self.results = list(results)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, json: dict[str, Any], headers: dict[str, str], timeout: float) -> requests.Response:
        self.calls.append({"url": url, "json": json, "headers": headers})
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def provider(session: PostSession, sleeps: list[float] | None = None, language: Any = "en") -> GeminiProvider:
    sleeps = sleeps if sleeps is not None else []
    return GeminiProvider("gem-model", language, api_key=KEY, session=session, sleep=sleeps.append)  # type: ignore[arg-type]


def test_request_and_parse() -> None:
    text = json.dumps({"done": ["الف"], "remaining": [{"issue": 1, "title": "اول"}]})
    session = PostSession(response(body=gemini_body(text, usageMetadata={"candidatesTokenCount": 5})))
    summary = provider(session).summarize(make_activity([1]))

    assert summary.remaining == [RemainingItem(issue=1, title="اول")]
    call = session.calls[0]
    assert call["url"].endswith("/models/gem-model:generateContent")
    assert KEY not in call["url"]
    assert call["headers"]["x-goog-api-key"] == KEY
    body = call["json"]
    assert body["generationConfig"]["temperature"] == 0
    assert body["generationConfig"]["responseFormat"]["text"]["schema"]["required"] == ["done", "remaining"]
    assert "Write all text in English." in body["systemInstruction"]["parts"][0]["text"]
    assert "#1 Issue 1" in body["contents"][0]["parts"][0]["text"]


def test_language_and_thought_parts() -> None:
    text = json.dumps({"done": [], "remaining": []})
    parts = [{"text": "pondering", "thought": True}, {"text": text}]
    session = PostSession(response(body={"candidates": [{"content": {"parts": parts}}]}))
    provider(session, language="fa").summarize(make_activity([]))
    assert "Persian" in session.calls[0]["json"]["systemInstruction"]["parts"][0]["text"]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retries_then_succeeds(status: int) -> None:
    ok = gemini_body(json.dumps({"done": [], "remaining": []}))
    session, sleeps = PostSession(response(status, body={"error": {}}), requests.Timeout(), response(body=ok)), []
    provider(session, sleeps).summarize(make_activity([]))
    assert len(session.calls) == 3
    assert sleeps == [2, 4]


def test_gives_up_after_max_tries() -> None:
    session = PostSession(*[response(429, body={"error": {}}) for _ in range(MAX_TRIES)])
    with pytest.raises(AIError, match="429"):
        provider(session).summarize(make_activity([]))
    assert len(session.calls) == MAX_TRIES


def test_does_not_retry_client_errors() -> None:
    session = PostSession(response(400, body={"error": {"message": "bad"}}))
    with pytest.raises(AIError, match="400"):
        provider(session).summarize(make_activity([]))
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "result",
    [
        response(body={"promptFeedback": {"blockReason": "SAFETY"}}),
        response(body=gemini_body("not json")),
        response(body=gemini_body('{"done": "a", "remaining": []}')),
    ],
)
def test_bad_output_raises_ai_error(result: requests.Response) -> None:
    with pytest.raises(AIError):
        provider(PostSession(result)).summarize(make_activity([]))


def test_missing_key_fails_without_leaking(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agent.providers.gemini.require_env", lambda name: (_ for _ in ()).throw(RuntimeError(name)))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiProvider("m")


def test_make_provider_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    config = type("C", (), {"ai_provider": "gemini", "ai_model": "m", "output_language": "en"})()
    assert isinstance(ai.make_provider(config), GeminiProvider)  # type: ignore[arg-type]
