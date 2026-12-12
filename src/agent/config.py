"""Loads and validates config.json plus environment-provided secrets."""

import os
import re
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, model_validator

REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.json"

Language = Literal["en", "fa"]


class Config(BaseModel):
    """Non-secret settings from config.json. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repos: list[str]
    timezone: str
    ai_provider: str
    ai_model: str
    output_language: Language = "en"
    task_sink: str
    todoist_project: str
    lookback_hours: int = Field(default=24, gt=0)
    # Caps keep the prompt small enough for the local LLM's context.
    max_commits: int = Field(default=50, gt=0)
    max_issues: int = Field(default=30, gt=0)
    issue_body_chars: int = Field(default=300, ge=0)
    max_repos: int = Field(default=10, gt=0)

    @model_validator(mode="after")
    def _check_repos(self) -> "Config":
        """Validate `owner/name` format, drop duplicates (keeping order), enforce the cap."""
        bad = [r for r in self.repos if not REPO_RE.match(r)]
        if bad:
            raise ValueError(f"repos: not in owner/name format: {bad}")
        unique = list(dict.fromkeys(self.repos))
        if not unique:
            raise ValueError("repos: list is empty; add at least one owner/name")
        if len(unique) > self.max_repos:
            raise ValueError(f"repos: {len(unique)} repos exceeds max_repos={self.max_repos}")
        # Frozen model: bypass __setattr__ to store the deduplicated list.
        object.__setattr__(self, "repos", unique)
        return self


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read and validate config.json."""
    return Config.model_validate_json(path.read_text(encoding="utf-8"))


def require_env(name: str) -> str:
    """Return a secret from the environment, loading .env first if present.

    Existing environment variables win over .env, so in GitHub Actions the
    repository secrets are used as-is.
    """
    load_dotenv()
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set (add it to .env locally or to repo secrets)")
    return value
