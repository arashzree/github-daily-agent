import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent.config import load_config

BASE = {
    "repos": ["owner/repo"],
    "timezone": "Asia/Tehran",
    "ai_provider": "ollama",
    "ai_model": "m",
    "task_sink": "todoist",
    "todoist_project": "Daily Agent",
}


def write(tmp_path: Path, **extra: object) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**BASE, **extra}))
    return path


def test_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path))
    assert config.output_language == "en"
    assert (config.max_commits, config.max_issues, config.issue_body_chars) == (50, 30, 300)


def test_output_language_fa(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, output_language="fa")).output_language == "fa"


@pytest.mark.parametrize("extra", [{"output_language": "de"}, {"unknown_key": 1}, {"target_repo": "owner/repo"}])
def test_rejects_invalid(tmp_path: Path, extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        load_config(write(tmp_path, **extra))


def test_repo_config_is_valid() -> None:
    assert load_config().output_language == "en"


def test_repos_deduplicated_keeping_order(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, repos=["a/x", "b/y", "a/x"]))
    assert config.repos == ["a/x", "b/y"]


def test_empty_repos_fails_with_clear_message(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="list is empty"):
        load_config(write(tmp_path, repos=[]))


@pytest.mark.parametrize("repos", [["no-slash"], ["a/b", "a/b/c"], [""], ["a/ b"]])
def test_invalid_repo_format(tmp_path: Path, repos: list[str]) -> None:
    with pytest.raises(ValidationError, match="owner/name"):
        load_config(write(tmp_path, repos=repos))


def test_repos_cap(tmp_path: Path) -> None:
    many = [f"o/r{i}" for i in range(11)]
    with pytest.raises(ValidationError, match="max_repos=10"):
        load_config(write(tmp_path, repos=many))
    assert len(load_config(write(tmp_path, repos=many, max_repos=11)).repos) == 11
    # Duplicates don't count towards the cap.
    assert len(load_config(write(tmp_path, repos=many[:10] + many[:5])).repos) == 10
