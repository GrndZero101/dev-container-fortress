"""Tests for the ft deploy commands."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

from command_helpers import runner, write_host_config
from ft.cli import app
from ft.commands.deploy import _deploy_rsync_command
from ft.models import (
    HostTargetManifest,
)


def test_deploy_group_uses_help_when_no_args_are_passed() -> None:
    """Deploy subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["deploy"])

    assert result.exit_code == 0
    assert "Prepare remote Dev Fortress development hosts" in result.stdout
    assert "init" in result.stdout
    assert "sync" in result.stdout
    assert "exec" in result.stdout


def test_deploy_rsync_command_excludes_state_and_uses_managed_ssh(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy rsync command should avoid local state and reuse managed SSH."""
    config_path = write_host_config(tmp_path)
    manifest = HostTargetManifest.model_validate(
        tomllib.loads(config_path.read_text(encoding="utf-8"))
    )
    target = next(
        item for item in manifest.targets if item.name == "dev-fortress-ec2-dev"
    )
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )

    command = _deploy_rsync_command(
        source=tmp_path / "dev-container-fortress",
        target=target,
        remote_path="~/workspaces/dev-fortress/dev-container-fortress",
        dry_run=True,
        delete=True,
    )

    assert command[:4] == ["rsync", "-az", "--human-readable", "--itemize-changes"]
    assert "--dry-run" in command
    assert "--delete" in command
    assert ".git" in command
    assert ".venv" in command
    assert ".terraform" in command
    assert "-e" in command
    assert str(private_key_path) in command[command.index("-e") + 1]
    assert command[-1] == (
        "ubuntu@ec2.example.internal:~/workspaces/dev-fortress/dev-container-fortress/"
    )


def test_deploy_init_clones_dev_and_shell_config(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy init should clone or update remote Git checkouts."""
    config_path = write_host_config(tmp_path)
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")
    calls: list[list[str]] = []

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready", lambda target: True
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "deploy",
            "init",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    assert len(calls) == 3
    assert calls[0][0] == "ssh"
    assert calls[0][-1] == "mkdir -p -- ~/workspaces/tboss"
    assert calls[1][0] == "ssh"
    assert "git clone --branch main" in calls[1][-1]
    assert "dev-container-fortress.git" in calls[1][-1]
    assert "~/workspaces/tboss/dev-container-fortress" in calls[1][-1]
    assert calls[2][0] == "ssh"
    assert "git clone --branch main" in calls[2][-1]
    assert "shell-config.git" in calls[2][-1]
    assert "~/workspaces/tboss/shell-config" in calls[2][-1]
    assert "initialized dev-fortress-ec2-dev -> ~/workspaces/tboss" in result.stdout


def test_deploy_sync_mirrors_dev_and_shell_config(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy sync should mirror both local authoritative checkouts."""
    config_path = write_host_config(tmp_path)
    shell_config_checkout = tmp_path / "shell-config"
    shell_config_checkout.mkdir()
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")
    calls: list[list[str]] = []

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready", lambda target: True
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "deploy",
            "sync",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
            "--remote-root",
            "~/workspaces/dev-fortress",
            "--shell-config-checkout",
            str(shell_config_checkout),
            "--dry-run",
        ],
    )

    assert result.exit_code == 0
    assert len(calls) == 3
    assert calls[0][0] == "ssh"
    assert calls[0][-1] == (
        "mkdir -p -- "
        "~/workspaces/dev-fortress/dev-container-fortress "
        "~/workspaces/dev-fortress/shell-config"
    )
    assert calls[1][0] == "rsync"
    assert calls[2][0] == "rsync"
    assert calls[1][-1].endswith(":~/workspaces/dev-fortress/dev-container-fortress/")
    assert calls[2][-1].endswith(":~/workspaces/dev-fortress/shell-config/")
    assert "synced dev-fortress-ec2-dev -> ~/workspaces/dev-fortress" in result.stdout


def test_deploy_sync_requires_shell_config_checkout_by_default(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy sync should make shell-config drift explicit by default."""
    config_path = write_host_config(tmp_path)
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready", lambda target: True
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_default_shell_config_checkout", lambda: None
    )

    result = runner.invoke(
        app,
        [
            "deploy",
            "sync",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code != 0
    assert "no shell-config checkout found" in result.output


def test_deploy_exec_runs_from_remote_dev_checkout(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy exec should run commands from the mirrored remote repo."""
    config_path = write_host_config(tmp_path)
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")
    calls: list[list[str]] = []

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready", lambda target: True
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "deploy",
            "exec",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
            "--remote-root",
            "~/workspaces/dev-fortress",
            "--",
            "uv",
            "run",
            "ft",
            "doctor",
        ],
    )

    assert result.exit_code == 0
    assert calls
    assert calls[0][0] == "ssh"
    assert calls[0][-1] == (
        "cd ~/workspaces/dev-fortress/dev-container-fortress && uv run ft doctor"
    )
