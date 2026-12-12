from datetime import UTC, datetime
from typing import Any

import pytest
from fakes import FakeTodoist

from agent import main
from agent.config import Config
from agent.github_client import Commit, Issue
from agent.providers.base import Activity, AIError, RemainingItem, Summary

NOW = datetime(2026, 9, 27, 4, 0, tzinfo=UTC)
CONFIG = Config(
    repos=["owner/repo"],
    timezone="Asia/Tehran",
    ai_provider="ollama",
    ai_model="m",
    task_sink="todoist",
    todoist_project="Daily Agent",
)
COMMIT = Commit(sha="abc1234", message="feat: x", author="octo", date=NOW, url="u")
ISSUE = Issue(number=1, title="Issue 1", labels=[], body="", url="https://x/1")


class FakeGitHub:
    """Per-repo data; a repo mapped to an Exception raises it on fetch."""

    def __init__(self, data: dict[str, tuple[list[Commit], list[Issue]] | Exception]) -> None:
        self.data = data

    def _get(self, repo: str) -> tuple[list[Commit], list[Issue]]:
        item = self.data[repo]
        if isinstance(item, Exception):
            raise item
        return item

    def fetch_commits(self, repo: str, since: datetime) -> list[Commit]:
        return self._get(repo)[0]

    def fetch_open_issues(self, repo: str) -> list[Issue]:
        return self._get(repo)[1]

    def fetch_recently_closed_issues(self, repo: str, since: datetime) -> list[Issue]:
        return []


class FakeProvider:
    def __init__(self, result: Summary | AIError, *, fail_for: set[str] | None = None) -> None:
        self.result = result
        self.fail_for = fail_for or set()
        self.calls: list[str] = []

    def summarize(self, activity: Activity) -> Summary:
        self.calls.append(activity.repo)
        if isinstance(self.result, AIError) or activity.repo in self.fail_for:
            raise AIError("bad output")
        return self.result


SUMMARY = Summary(done=["Add Todoist client"], remaining=[RemainingItem(issue=1, title="Write ai module")])


def run(todoist: FakeTodoist, provider: FakeProvider, *, dry_run: bool, repos: list[str] | None = None, **github: Any) -> list[str]:
    repos = repos or ["owner/repo"]
    config = CONFIG.model_copy(update={"repos": repos})
    data = github.get("data") or {r: (github.get("commits", [COMMIT]), github.get("open_issues", [ISSUE])) for r in repos}
    gh = FakeGitHub(data)
    return main.run(config, github=gh, provider=provider, todoist=todoist, dry_run=dry_run, now=NOW)  # type: ignore[arg-type]


def test_dry_run_prints_plan_and_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    todoist = FakeTodoist()
    run(todoist, FakeProvider(SUMMARY), dry_run=True)

    out = capsys.readouterr().out
    assert "Plan: 2 action(s)" in out
    assert "Write ai module (#1)" in out
    # 04:00 UTC is 07:30 in Tehran, so "today" is the 27th; the summary is due the 28th.
    assert "Done on 2026-09-27  (due 2026-09-28)" in out
    assert todoist.writes == []


def test_real_run_executes_then_second_run_is_empty(capsys: pytest.CaptureFixture[str]) -> None:
    todoist = FakeTodoist()
    run(todoist, FakeProvider(SUMMARY), dry_run=False)
    assert len(todoist.writes) == 2

    run(todoist, FakeProvider(SUMMARY), dry_run=False)
    assert len(todoist.writes) == 2
    assert capsys.readouterr().out.rstrip().endswith("Plan: 0 actions")


def test_no_activity_skips_ai_and_todoist() -> None:
    provider = FakeProvider(SUMMARY)
    todoist = FakeTodoist()
    run(todoist, provider, dry_run=False, commits=[], open_issues=[])
    assert provider.calls == []
    assert todoist.writes == []


def test_bad_ai_output_writes_nothing() -> None:
    todoist = FakeTodoist()
    assert run(todoist, FakeProvider(AIError("bad")), dry_run=False) == ["owner/repo"]
    assert todoist.writes == []


def test_main_returns_nonzero_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> Config:
        raise RuntimeError("no config")

    monkeypatch.setattr(main, "load_config", boom)
    assert main.main(["--dry-run"]) == 1


def test_two_repos_one_plan_each_with_prefixed_titles(capsys: pytest.CaptureFixture[str]) -> None:
    todoist = FakeTodoist()
    provider = FakeProvider(SUMMARY)
    assert run(todoist, provider, dry_run=False, repos=["alice/api", "bob/web"]) == []

    assert provider.calls == ["alice/api", "bob/web"]
    out = capsys.readouterr().out
    assert "=== alice/api ===" in out and "=== bob/web ===" in out
    assert sorted(todoist.writes) == [
        "create [api] Done on 2026-09-27",
        "create [api] Write ai module (#1)",
        "create [web] Done on 2026-09-27",
        "create [web] Write ai module (#1)",
    ]


def test_same_issue_number_in_two_repos_does_not_collide() -> None:
    todoist = FakeTodoist()
    run(todoist, FakeProvider(SUMMARY), dry_run=False, repos=["alice/api", "bob/web"])
    markers = [t.marker for t in todoist.open]
    assert "[gh-agent:alice/api#1]" in markers and "[gh-agent:bob/web#1]" in markers
    assert len(set(markers)) == len(markers) == 4

    # A second run does nothing.
    before = list(todoist.writes)
    run(todoist, FakeProvider(SUMMARY), dry_run=False, repos=["alice/api", "bob/web"])
    assert todoist.writes == before


def test_one_repo_failing_does_not_stop_others_or_write_for_it() -> None:
    todoist = FakeTodoist()
    gh_data: dict[str, tuple[list[Commit], list[Issue]] | Exception] = {
        "a/gone": RuntimeError("GitHub returned 404 for a/gone"),
        "b/badai": ([COMMIT], [ISSUE]),
        "c/ok": ([COMMIT], [ISSUE]),
    }
    provider = FakeProvider(SUMMARY, fail_for={"b/badai"})
    failed = run(todoist, provider, dry_run=False, repos=list(gh_data), data=gh_data)

    assert failed == ["a/gone", "b/badai"]
    assert sorted(todoist.writes) == ["create [ok] Done on 2026-09-27", "create [ok] Write ai module (#1)"]
    assert all("[gh-agent:c/ok" in (t.marker or "") for t in todoist.open)


def test_main_exits_nonzero_when_a_repo_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "load_config", lambda: CONFIG)
    monkeypatch.setattr(main, "require_env", lambda name: "x")
    monkeypatch.setattr(main.GitHubClient, "from_config", classmethod(lambda cls, c, t: None))
    monkeypatch.setattr(main.ai, "make_provider", lambda c: None)
    monkeypatch.setattr(main, "TodoistClient", lambda token: None)
    monkeypatch.setattr(main, "run", lambda *a, **k: ["owner/repo"])
    assert main.main(["--dry-run"]) == 1
    monkeypatch.setattr(main, "run", lambda *a, **k: [])
    assert main.main(["--dry-run"]) == 0


def test_repo_with_no_activity_skips_ai_and_writes_nothing_while_others_run() -> None:
    todoist = FakeTodoist()
    provider = FakeProvider(SUMMARY)
    data: dict[str, tuple[list[Commit], list[Issue]] | Exception] = {"a/quiet": ([], []), "b/busy": ([COMMIT], [ISSUE])}
    assert run(todoist, provider, dry_run=False, repos=list(data), data=data) == []
    assert provider.calls == ["b/busy"]
    assert all("[quiet]" not in w for w in todoist.writes)


def test_commits_but_no_open_issues_still_summarizes() -> None:
    todoist = FakeTodoist()
    provider = FakeProvider(Summary(done=["x"], remaining=[]))
    run(todoist, provider, dry_run=False, open_issues=[])
    assert provider.calls == ["owner/repo"]
    assert todoist.writes == ["create [repo] Done on 2026-09-27"]
