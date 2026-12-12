"""Orchestrates the nightly run: github_client -> ai -> todoist_client. Supports --dry-run."""

import argparse
import logging
import sys
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from agent import ai
from agent.config import Config, load_config, require_env
from agent.github_client import GitHubClient
from agent.providers.base import Activity, AIProvider, Summary
from agent.todoist_client import (
    TodoistClient,
    build_plan,
    execute,
    format_plan,
    load_state,
)

log = logging.getLogger("agent")


def run_repo(
    config: Config,
    repo: str,
    *,
    github: GitHubClient,
    provider: AIProvider,
    todoist: TodoistClient,
    dry_run: bool,
    now: datetime,
) -> None:
    """The pipeline for one repo. Writes to Todoist only after everything else succeeded."""
    since = now - timedelta(hours=config.lookback_hours)
    log.info("[%s] fetching activity since %s", repo, since.isoformat(timespec="minutes"))
    activity = Activity(
        repo=repo,
        commits=github.fetch_commits(repo, since),
        open_issues=github.fetch_open_issues(repo),
        closed_issues=github.fetch_recently_closed_issues(repo, since),
    )
    log.info(
        "[%s] %d commits, %d open issues, %d recently closed",
        repo,
        len(activity.commits),
        len(activity.open_issues),
        len(activity.closed_issues),
    )
    # No commits and no open issues: no AI call and no summary task. Recently
    # closed issues are still synced so their tasks get closed.
    quiet = not activity.commits and not activity.open_issues
    if activity.is_empty():
        log.info("[%s] no activity; nothing to do", repo)
        return

    # Read Todoist before the slow AI call so a bad token fails fast.
    state = load_state(todoist, config.todoist_project, now)
    log.info(
        "[%s] Todoist: %d open, %d recently completed tasks", repo, len(state.open_tasks), len(state.completed_tasks)
    )

    if quiet:
        log.info("[%s] no commits or open issues; skipping AI call", repo)
        summary = Summary(done=[], remaining=[])
    else:
        log.info("[%s] summarizing with %s/%s", repo, config.ai_provider, config.ai_model)
        summary = ai.summarize(provider, activity)

    today = now.astimezone(ZoneInfo(config.timezone)).date()
    plan = build_plan(activity, summary, state, today, config.output_language)
    print(f"=== {repo} ===\n{format_plan(plan)}", flush=True)

    if dry_run:
        log.info("[%s] dry run: nothing written to Todoist", repo)
        return
    execute(todoist, state, plan)
    log.info("[%s] executed %d action(s)", repo, len(plan))


def run(
    config: Config,
    *,
    github: GitHubClient,
    provider: AIProvider,
    todoist: TodoistClient,
    dry_run: bool,
    now: datetime,
) -> list[str]:
    """Process every configured repo in order; return the repos that failed.

    One repo failing never stops the others.
    """
    failed: list[str] = []
    for repo in config.repos:
        try:
            run_repo(config, repo, github=github, provider=provider, todoist=todoist, dry_run=dry_run, now=now)
        except Exception as exc:
            log.exception("[%s] failed (%s)", repo, type(exc).__name__)
            failed.append(repo)
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent", description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print the plan, don't write to Todoist")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        config = load_config()
        failed = run(
            config,
            github=GitHubClient.from_config(config, require_env("GH_PAT")),
            provider=ai.make_provider(config),
            todoist=TodoistClient(require_env("TODOIST_API_TOKEN")),
            dry_run=args.dry_run,
            now=datetime.now(UTC),
        )
    except Exception:
        log.exception("run failed")
        return 1
    if failed:
        log.error("%d of %d repo(s) failed: %s", len(failed), len(config.repos), ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
