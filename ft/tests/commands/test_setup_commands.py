"""Tests for the ft setup commands."""

from __future__ import annotations

from pathlib import Path

from command_helpers import runner
from ft.cli import app

from ft import common


def test_root_cli_uses_help_when_no_args_are_passed() -> None:
    """The root CLI should show help instead of erroring on empty invocation."""
    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Operator CLI for Dev Fortress" in result.stdout
    assert "tool" in result.stdout
    assert "container" in result.stdout
    assert "workspace" in result.stdout
    assert "host" in result.stdout
    assert "deploy" in result.stdout
    assert "doctor" in result.stdout
    assert "completion" in result.stdout


def test_completion_group_uses_help_when_no_args_are_passed() -> None:
    """Completion subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["completion"])

    assert result.exit_code == 0
    assert "Generate and install shell completion artifacts" in result.stdout
    assert "show" in result.stdout
    assert "path" in result.stdout
    assert "install" in result.stdout


def test_doctor_defaults_to_all_targets(monkeypatch: object) -> None:
    """Doctor should inspect all known targets when none are specified."""
    calls: list[list[str]] = []

    def fake_run_doctor(targets: list[str], *, json_output: bool = False) -> bool:
        calls.append(targets + (["--json"] if json_output else []))
        return True

    monkeypatch.setattr("ft.containers.run_doctor", fake_run_doctor)

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert calls == [["ubuntu", "alpine", "arch"]]


def test_completion_path_uses_xdg_layout(monkeypatch: object) -> None:
    """Completion path should resolve into the XDG-managed Dev Fortress directory."""
    monkeypatch.setenv("XDG_DATA_HOME", "/tmp/dev-fortress-data")

    result = runner.invoke(app, ["completion", "path", "zsh"])

    assert result.exit_code == 0
    assert (
        result.stdout.strip()
        == "/tmp/dev-fortress-data/dev-container-fortress/completions/zsh/_ft"
    )


def test_completion_show_prints_generated_source(monkeypatch: object) -> None:
    """Completion show should print the generated shell source."""
    monkeypatch.setattr(
        "ft.commands.completion._generate_ft_completion_source",
        lambda shell_name: "#compdef ft\n",
    )

    result = runner.invoke(app, ["completion", "show", "zsh"])

    assert result.exit_code == 0
    assert result.stdout == "#compdef ft\n"


def test_completion_install_writes_generated_source(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Completion install should write the generated artifact into the XDG path."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(
        "ft.commands.completion._generate_ft_completion_source",
        lambda shell_name: "#compdef ft\n",
    )

    result = runner.invoke(app, ["completion", "install", "zsh"])

    output_path = tmp_path / "dev-container-fortress" / "completions" / "zsh" / "_ft"
    assert result.exit_code == 0
    assert output_path.read_text(encoding="utf-8") == "#compdef ft\n"


def test_doctor_accepts_wildcard_target(monkeypatch: object) -> None:
    """Doctor should resolve wildcard selectors before running checks."""
    calls: list[list[str]] = []

    def fake_run_doctor(targets: list[str], *, json_output: bool = False) -> bool:
        calls.append(targets + (["--json"] if json_output else []))
        return True

    monkeypatch.setattr("ft.containers.run_doctor", fake_run_doctor)

    result = runner.invoke(app, ["doctor", "alp*"])

    assert result.exit_code == 0
    assert calls == [["alpine"]]


def test_doctor_supports_json_output(monkeypatch: object) -> None:
    """Doctor should pass the JSON renderer flag through to the shared helper."""
    calls: list[tuple[list[str], bool]] = []

    def fake_run_doctor(targets: list[str], *, json_output: bool = False) -> bool:
        calls.append((targets, json_output))
        return True

    monkeypatch.setattr("ft.containers.run_doctor", fake_run_doctor)

    result = runner.invoke(app, ["doctor", "--json", "ubuntu"])

    assert result.exit_code == 0
    assert calls == [(["ubuntu"], True)]


def test_last_non_empty_line_prefers_the_final_meaningful_line() -> None:
    """Validation helpers should tolerate extra startup lines before the real value."""
    assert common.last_non_empty_line("warning line\nvscode\n") == "vscode"
