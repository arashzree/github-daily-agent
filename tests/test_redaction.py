import logging

import pytest
from fakes import FakeTodoist
from test_main import COMMIT, CONFIG, FakeGitHub, FakeProvider, Issue, Summary, run

from agent import main
from agent.providers.base import AIError, RemainingItem
from agent.redaction import CIFormatter, configure_logging, in_ci

SECRET_TITLE = "Rotate the Hunter2 credentials"
SECRET_BODY = "Private issue body text"
SECRET_COMMIT = "fix: private commit message"
SECRET_BULLET = "Shipped confidential feature"
ISSUE = Issue(number=7, title=SECRET_TITLE, labels=[], body=SECRET_BODY, url="https://x/7")
COMMIT_ = COMMIT.model_copy(update={"message": SECRET_COMMIT})
SUMMARY = Summary(done=[SECRET_BULLET], remaining=[RemainingItem(issue=7, title=SECRET_TITLE)])
SECRETS = [SECRET_TITLE, SECRET_BODY, SECRET_COMMIT, SECRET_BULLET, "Hunter2", "confidential"]


class LeakyProvider:
    """Fails with an error message that echoes repo content, like an API error body can."""

    def summarize(self, activity: object) -> Summary:
        raise AIError(f"Gemini returned 400: {SECRET_TITLE} {SECRET_BODY}")


def test_in_ci_follows_github_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not in_ci()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert in_ci()
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert not in_ci()


def test_local_dry_run_keeps_detailed_plan(capsys: pytest.CaptureFixture[str]) -> None:
    run(FakeTodoist(), FakeProvider(SUMMARY), dry_run=True, commits=[COMMIT_], open_issues=[ISSUE])
    out = capsys.readouterr().out
    assert SECRET_TITLE in out and SECRET_BULLET in out


@pytest.mark.parametrize("dry_run", [True, False])
def test_ci_run_prints_no_titles_or_bodies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, dry_run: bool
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    caplog.set_level(logging.INFO)
    todoist = FakeTodoist()
    run(todoist, FakeProvider(SUMMARY), dry_run=dry_run, commits=[COMMIT_], open_issues=[ISSUE])

    output = capsys.readouterr().out + caplog.text
    for secret in SECRETS:
        assert secret not in output
    assert "=== owner/repo ===" in output
    assert "Plan: 2 action(s): 2 create" in output
    assert "create #7" in output and "create summary" in output
    assert bool(todoist.writes) is (not dry_run)  # redaction never changes behavior


def test_ci_plan_counts_roll_and_close() -> None:
    from agent.todoist_client import Action, format_plan

    plan = [
        Action(kind="update_due", marker="[gh-agent:o/r#3]", content=SECRET_TITLE, task_id="1"),
        Action(kind="close", marker="[gh-agent:o/r#4]", content=SECRET_TITLE, task_id="2"),
    ]
    text = format_plan(plan, redact=True)
    assert text == "Plan: 2 action(s): 1 roll, 1 close\n  roll #3\n  close #4"
    assert SECRET_TITLE not in text


def test_ci_failure_log_hides_exception_text(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    caplog.set_level(logging.INFO)
    # Same path as production: the formatter, not caplog's default one.
    formatter = CIFormatter("%(message)s")
    gh = FakeGitHub({"owner/repo": ([COMMIT_], [ISSUE])})
    provider = LeakyProvider()
    todoist = FakeTodoist()
    failed = main.run(CONFIG, github=gh, provider=provider, todoist=todoist, dry_run=True, now=main.datetime.now(main.UTC))  # type: ignore[arg-type]
    assert failed == ["owner/repo"]

    for record in caplog.records:
        record.exc_text = None  # caplog already rendered it with its own formatter
    rendered = "\n".join(formatter.format(r) for r in caplog.records)
    assert "AIError (details hidden in CI)" in rendered
    assert SECRET_TITLE not in rendered and SECRET_BODY not in rendered


def test_ai_retry_warning_logs_type_only(caplog: pytest.LogCaptureFixture) -> None:
    from agent import ai

    caplog.set_level(logging.WARNING)
    provider = LeakyProvider()
    activity = main.Activity(repo="o/r", commits=[COMMIT_], open_issues=[ISSUE], closed_issues=[])
    with pytest.raises(AIError):
        ai.summarize(provider, activity)
    assert SECRET_TITLE not in caplog.text
    assert "AIError" in caplog.text


def test_configure_logging_picks_formatter(monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers.clear()
    try:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        configure_logging()
        assert isinstance(root.handlers[0].formatter, CIFormatter)
    finally:
        root.handlers[:] = saved
