"""Keeps public GitHub Actions logs free of repo content.

Workflow logs of a public repo are public, and the agent also reads private
repos. When `GITHUB_ACTIONS=true` only owner/repo, issue numbers, counts and
action types may be logged: never titles, issue bodies, commit messages or
exception text (API errors can echo them). Local runs keep the full output.
"""

import logging
import os
from types import TracebackType

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS", "").lower() == "true"


class CIFormatter(logging.Formatter):
    """Logs an exception's type only: its message and traceback may carry content."""

    def formatException(self, ei: ExcInfo) -> str:
        return f"{ei[0].__name__} (details hidden in CI)"


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(CIFormatter(LOG_FORMAT) if in_ci() else logging.Formatter(LOG_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
