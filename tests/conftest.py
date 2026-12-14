import pytest


@pytest.fixture(autouse=True)
def local_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests run in Actions too; make them behave like a local run unless they opt in."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
