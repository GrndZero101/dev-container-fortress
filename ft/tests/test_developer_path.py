"""Tests for the developer path: install.sh --developer and its document."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from ft.cli import app
from ft.options import load_saved_options, save_options
from test_macos_host import _run_installer
from typer.testing import CliRunner

runner = CliRunner()
DEVELOPMENT = Path(__file__).resolve().parents[2] / "DEVELOPMENT.md"
BOOTSTRAP = "uv run ft host bootstrap localhost --mode host"


def test_developer_path_is_four_commands_at_most() -> None:
    """The documented path stays short, and starts with the developer flag."""
    text = DEVELOPMENT.read_text(encoding="utf-8")
    section = text.split("Developer Path\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```sh\n(.*?)```", section, re.DOTALL)
    commands = [
        line
        for block in blocks
        for line in block.replace("\\\n", " ").splitlines()
        if line.strip()
    ]
    assert len(commands) <= 4, commands
    assert "--developer" in commands[0]


def test_developer_path_installer_sets_everything_up_before_the_bootstrap(
    tmp_path: Path,
) -> None:
    """Options are saved and hooks installed first; the identity step follows."""
    result, calls = _run_installer(tmp_path, "--developer", "--options", "claude-code")
    assert result.returncode == 0, result.stderr
    saved = calls.index("uv run ft options add shell-config-dev,claude-code")
    hooks = calls.index("uv run pre-commit install")
    assert saved < hooks < calls.index(BOOTSTRAP) < calls.index("uv run ft identity")


def test_developer_path_login_can_find_the_forge_cli(tmp_path: Path) -> None:
    """The identity step gets the login choice, and Homebrew's folder on PATH."""
    result, calls = _run_installer(tmp_path, "--developer")
    assert result.returncode == 0, result.stderr
    login = next(call for call in calls if call.startswith("login="))
    assert login.startswith("login=github ")
    assert login.endswith(f":{tmp_path / 'brew'}/bin")


def test_developer_path_is_off_by_default(tmp_path: Path) -> None:
    """A plain install saves no options and installs no hooks."""
    result, calls = _run_installer(tmp_path)
    assert result.returncode == 0, result.stderr
    assert not [call for call in calls if "options add" in call or "pre-commit" in call]


def test_developer_path_needs_host_mode(tmp_path: Path) -> None:
    """The flag is refused in modes that do not manage the login shell."""
    result, calls = _run_installer(tmp_path, "--mode", "cli", "--developer")
    assert result.returncode == 1
    assert "--developer needs host mode" in result.stderr
    assert not calls


def test_developer_path_options_add_keeps_the_saved_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding merges with the file, and rejects a bad mix without writing."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    save_options(("tmux-full",))
    assert runner.invoke(app, ["options", "add", "shell-config-dev"]).exit_code == 0
    assert load_saved_options() == ("shell-config-dev", "tmux-full")
    for bad in ("tmux-minimal", "nope"):
        assert runner.invoke(app, ["options", "add", bad]).exit_code == 2
    assert load_saved_options() == ("shell-config-dev", "tmux-full")
