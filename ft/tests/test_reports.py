"""Tests for the typed reports behind ``ft doctor --json`` and friends."""

from __future__ import annotations

import json
import subprocess

import pytest
from ft.cli import app
from ft.reports import ContainerValidationSummary, DoctorReport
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
    monkeypatch.setattr("ft.common.docker_available", lambda: (docker, "detail"))
    monkeypatch.setattr(
        "ft.common.run_command", lambda _: _completed(0 if image else 1)
    )
    monkeypatch.setattr("ft.containers.container_status_value", lambda _: container)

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


HUD = """[settings] prompt_engine_resolved: starship
[tools] starship: available
[tools] atuin: available
[tools] zoxide: available
[tools] fzf: available"""


@pytest.mark.parametrize("fault", [None, "user", "tool", "hud"])
def test_validate_json_matches_the_typed_shape(
    monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    """The JSON is exactly a summary, and any one failed check fails it."""

    def fake_shell(_container: str, command: str) -> tuple[bool, str]:
        """Answer the in-container checks, with at most one of them wrong."""
        if command == "whoami":
            return True, "root" if fault == "user" else "vscode"
        if "SHELL_CONFIG_PROFILE" in command:
            return True, "zsh-tll-citadel-dev-fortress"
        if "$PATH" in command:
            return True, "/home/vscode/.local/bin:/usr/bin"
        if command == "fortress-hud":
            return True, HUD.replace("starship: available", "starship: missing") if (
                fault == "hud"
            ) else HUD
        if fault == "tool" and "rg" in command:
            return False, ""
        return True, "/usr/bin/tool"

    monkeypatch.setattr("ft.common.run_command", lambda _: _completed())
    monkeypatch.setattr("ft.containers.shell_text", fake_shell)

    result = runner.invoke(app, ["container", "validate", "--json", "ubuntu"])
    assert result.exit_code == (1 if fault else 0), result.output
    payload = json.loads(result.stdout)
    summary = ContainerValidationSummary.model_validate(payload)
    assert set(payload) == set(ContainerValidationSummary.model_fields)
    assert summary.success is (fault is None)
    assert summary.targets == [report.target for report in summary.reports]
    failed = [check for check in summary.reports[0].checks if check.stat == "FAIL"]
    assert len(failed) == (1 if fault else 0), failed


def test_validate_json_reports_a_missing_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A container that is not there fails with a single, typed check."""
    monkeypatch.setattr("ft.common.run_command", lambda _: _completed(1))
    result = runner.invoke(app, ["container", "validate", "--json", "all"])
    assert result.exit_code == 1
    summary = ContainerValidationSummary.model_validate_json(result.stdout)
    # Hosts that cannot run every target, such as arm64 with Arch, match fewer.
    assert summary.targets
    assert [report.target for report in summary.reports] == summary.targets
    for report in summary.reports:
        assert [(row.check, row.stat) for row in report.checks] == [
            ("container", "FAIL")
        ]
