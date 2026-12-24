"""Fixtures for the ft command tests."""

import pytest


@pytest.fixture(autouse=True)
def _pin_host_architecture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin host architecture so target fan-out does not depend on the test host."""
    monkeypatch.setattr("ft.platforms.detect_architecture", lambda: "amd64")
