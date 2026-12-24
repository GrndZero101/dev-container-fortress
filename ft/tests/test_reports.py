"""Tests for the typed reports behind ``ft doctor --json`` and friends."""

from __future__ import annotations

import json
import subprocess

import pytest
from ft.cli import app
from ft.reports import DoctorReport
from pydantic import ValidationError
from typer.testing import CliRunner

runner = CliRunner()


def _completed(returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Return a finished process without output.

    Args:
        returncode: Its exit code.

    Returns:
        The process.
    """
    return subprocess.CompletedProcess([], returncode, stdout="", stderr="")


@pytest.mark.parametrize(
    ("docker", "image", "container", "code", "next_step"),
    [
        (True, True, "running", 0, "ft container validate"),
        (True, True, "missing", 0, "ft container up ubuntu"),
        (True, False, "missing", 0, "ft container build ubuntu"),
        (False, False, "missing", 1, "install Docker"),
    ],
)
def test_doctor_json_matches_the_typed_shape(
    monkeypatch: pytest.MonkeyPatch,
    docker: bool,
    image: bool,
    container: str,
    code: int,
    next_step: str,
) -> None:
    """The printed JSON is exactly a DoctorReport, and success sets the exit code."""
    monkeypatch.setattr("ft.cli._docker_available", lambda: (docker, "detail"))
    monkeypatch.setattr("ft.cli._run_command", lambda _: _completed(0 if image else 1))
    monkeypatch.setattr("ft.cli._container_status_value", lambda _: container)

    result = runner.invoke(app, ["doctor", "--json", "ubuntu"])
    assert result.exit_code == code, result.output
    payload = json.loads(result.stdout)
    report = DoctorReport.model_validate(payload)
    assert set(payload) == set(DoctorReport.model_fields)
    assert report.success is (code == 0)
    assert report.targets == ["ubuntu"]
    assert {check.check: check.stat for check in report.host_checks} == {
        "repo_root": "OK",
        "tool_manifest": "OK",
        "docker": "OK" if docker else "FAIL",
    }
    assert {check.check: check.stat for check in report.container_checks} == {
        "ubuntu_image": "OK" if image else "WARN",
        "ubuntu_container": "WARN" if container == "missing" else "OK",
    }
    assert next_step in report.next_step


def test_doctor_json_shape_rejects_drift() -> None:
    """An unknown field or stat fails, so the contract cannot change silently."""
    valid = {
        "success": True,
        "targets": [],
        "host_checks": [],
        "container_checks": [],
        "next_step": "",
    }
    assert DoctorReport.model_validate(valid)
    with pytest.raises(ValidationError):
        DoctorReport.model_validate({**valid, "extra": 1})
    row = {"stat": "MAYBE", "check": "x", "detail": ""}
    with pytest.raises(ValidationError):
        DoctorReport.model_validate({**valid, "host_checks": [row]})
