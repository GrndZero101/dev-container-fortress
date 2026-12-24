"""Tests for the ft container commands."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import typer
from command_helpers import fake_container_state, runner
from ft.cli import app
from ft.reports import ContainerValidationReport

from ft import common, containers, workspaces


def test_container_group_uses_help_when_no_args_are_passed() -> None:
    """Container subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["container"])

    assert result.exit_code == 0
    assert (
        "Operate and validate Dev Fortress disposable container targets"
        in result.stdout
    )
    assert "validate" in result.stdout
    assert "build" in result.stdout
    assert "status" in result.stdout
    assert "up" in result.stdout
    assert "down" in result.stdout
    assert "reset" in result.stdout
    assert "refresh" in result.stdout
    assert "enter" in result.stdout


def test_container_target_resolution_supports_all_and_wildcards() -> None:
    """Container target selectors should support exact, all, and wildcard input."""
    assert containers.resolve_container_targets("ubuntu") == ["ubuntu"]
    assert containers.resolve_container_targets("all") == ["ubuntu", "alpine", "arch"]
    assert containers.resolve_container_targets("alp*") == ["alpine"]
    assert containers.resolve_container_targets("arch") == ["arch"]


def test_container_target_resolution_skips_unsupported_architectures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fan-out selectors should skip amd64-only targets on arm64 hosts."""
    monkeypatch.setattr("ft.platforms.detect_architecture", lambda: "arm64")

    assert containers.resolve_container_targets("all") == ["ubuntu", "alpine"]
    assert containers.resolve_container_targets("a*") == ["alpine"]
    assert containers.resolve_container_targets("arch") == ["arch"]


def test_container_build_refuses_arch_on_arm64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arch builds should stop before invoking Docker on unsupported hosts."""
    commands: list[list[str]] = []
    monkeypatch.setattr("ft.platforms.detect_architecture", lambda: "arm64")
    monkeypatch.setattr(
        "ft.common.run_command", lambda command: commands.append(command)
    )

    result = runner.invoke(app, ["container", "build", "arch"])

    assert result.exit_code != 0
    assert "unsupported architecture for arch" in result.stdout
    assert commands == []
    assert containers.require_supported_container_architecture("ubuntu") is True


def test_single_target_resolution_rejects_multi_match() -> None:
    """Interactive container commands should reject selectors that fan out."""
    with pytest.raises(typer.BadParameter):
        containers.resolve_single_container_target("*", command_name="shell")


def test_container_validate_runs_for_wildcard_target(monkeypatch: object) -> None:
    """Validation should iterate the targets matched by the selector."""
    calls: list[str] = []

    def fake_validate(target: str) -> ContainerValidationReport:
        calls.append(target)
        return ContainerValidationReport(
            target=target, container=f"{target}-container", success=True, checks=[]
        )

    monkeypatch.setattr("ft.containers.validate_single_container_target", fake_validate)

    result = runner.invoke(app, ["container", "validate", "*"])

    assert result.exit_code == 0
    assert calls == ["ubuntu", "alpine", "arch"]


def test_container_validate_supports_json_output(monkeypatch: object) -> None:
    """Validation should emit structured JSON when requested."""

    def fake_validate(target: str) -> ContainerValidationReport:
        return ContainerValidationReport(
            target=target,
            container=f"{target}-container",
            success=True,
            checks=[{"stat": "OK", "check": "runtime_user", "detail": "vscode"}],
        )

    monkeypatch.setattr("ft.containers.validate_single_container_target", fake_validate)

    result = runner.invoke(app, ["container", "validate", "--json", "ubuntu"])

    assert result.exit_code == 0
    assert '"success": true' in result.stdout.lower()
    assert '"target": "ubuntu"' in result.stdout


def test_container_build_runs_for_all_targets(monkeypatch: object) -> None:
    """Build should iterate every target selected by the wildcard-aware resolver."""
    calls: list[str] = []

    def fake_build(target: str, **kwargs: object) -> bool:
        calls.append(target)
        return True

    monkeypatch.setattr("ft.containers.build_single_container_target", fake_build)

    result = runner.invoke(app, ["container", "build", "all"])

    assert result.exit_code == 0
    assert calls == ["ubuntu", "alpine", "arch"]


def test_container_build_forwards_shell_config_options(monkeypatch: object) -> None:
    """Build should forward shell-config source controls into the shared helper."""
    calls: list[dict[str, object]] = []

    def fake_build(target: str, **kwargs: object) -> bool:
        calls.append({"target": target, **kwargs})
        return True

    monkeypatch.setattr("ft.containers.build_single_container_target", fake_build)

    result = runner.invoke(
        app,
        [
            "container",
            "build",
            "ubuntu",
            "--shell-config-source",
            "local",
            "--shell-config-local-dir",
            ".local/sources/custom-shell-config",
            "--no-cache",
        ],
    )

    assert result.exit_code == 0
    assert calls == [
        {
            "target": "ubuntu",
            "shell_config_source": "local",
            "shell_config_repo_url": "https://github.com/GrndZero101/shell-config.git",
            "shell_config_branch": "main",
            "shell_config_local_dir": ".local/sources/custom-shell-config",
            "shell_config_stage_from": None,
            "no_cache": True,
        }
    ]


def test_build_context_path_must_live_under_local() -> None:
    """Staged build inputs must sit under .local/, which .dockerignore admits."""
    import typer

    staged = common.repo_root() / ".local" / "sources" / "shell-config"
    assert (
        containers.relative_build_context_path(staged) == ".local/sources/shell-config"
    )
    with pytest.raises(typer.BadParameter, match=r"\.local/"):
        containers.relative_build_context_path(
            common.repo_root() / "sources" / "shell-config"
        )


def test_container_status_defaults_to_all_targets(monkeypatch: object) -> None:
    """Status should render both known targets when no selector is provided."""
    calls: list[list[str]] = []

    def fake_render(targets: list[str]) -> None:
        calls.append(targets)

    monkeypatch.setattr("ft.containers.render_container_status", fake_render)

    result = runner.invoke(app, ["container", "status"])

    assert result.exit_code == 0
    assert calls == [["ubuntu", "alpine", "arch"]]


def test_stage_local_shell_config_excludes_runtime_junk(tmp_path: Path) -> None:
    """Local shell-config staging should avoid copying host runtime state."""
    source = tmp_path / "shell-config"
    (source / "scripts").mkdir(parents=True)
    (source / "scripts" / "csm").write_text("#!/bin/sh\n", encoding="utf-8")
    (source / ".zsh_history").write_text("echo nope\n", encoding="utf-8")
    (source / ".cache").mkdir()
    (source / ".cache" / "temp").write_text("cache\n", encoding="utf-8")
    (source / "README.md").write_text("hello\n", encoding="utf-8")
    destination = tmp_path / "staged"

    staged_path = containers.stage_local_shell_config(source, destination)

    assert staged_path == destination
    assert (destination / "README.md").is_file()
    assert not (destination / ".zsh_history").exists()
    assert not (destination / ".cache").exists()


def test_container_up_runs_for_wildcard_target(monkeypatch: object) -> None:
    """Up should iterate every target selected by the resolver."""
    calls: list[str] = []

    def fake_up(target: str) -> bool:
        calls.append(target)
        return True

    monkeypatch.setattr("ft.containers.up_single_container_target", fake_up)

    result = runner.invoke(app, ["container", "up", "*"])

    assert result.exit_code == 0
    assert calls == ["ubuntu", "alpine", "arch"]


def test_ensure_container_running_reuses_running_container(
    monkeypatch: object,
) -> None:
    """A running target container should be reused, not replaced."""
    commands: list[list[str]] = []
    monkeypatch.setattr("ft.common.run_command", fake_container_state(commands, "true"))
    monkeypatch.setattr(
        "ft.containers.up_single_container_target",
        lambda target: pytest.fail("running container must not be replaced"),
    )

    assert containers.ensure_container_target_running("ubuntu") is True
    assert len(commands) == 1


def test_ensure_container_running_starts_stopped_container(
    monkeypatch: object,
) -> None:
    """A stopped target container should be restarted with its state intact."""
    commands: list[list[str]] = []
    monkeypatch.setattr(
        "ft.common.run_command", fake_container_state(commands, "false")
    )
    monkeypatch.setattr(
        "ft.containers.up_single_container_target",
        lambda target: pytest.fail("stopped container must not be replaced"),
    )

    assert containers.ensure_container_target_running("ubuntu") is True
    assert commands[-1] == ["docker", "start", "dev-fortress-ubuntu-test"]


def test_ensure_container_running_creates_missing_container(
    monkeypatch: object,
) -> None:
    """A missing target container should be created through the normal up path."""
    commands: list[list[str]] = []
    created: list[str] = []
    monkeypatch.setattr("ft.common.run_command", fake_container_state(commands, None))
    monkeypatch.setattr(
        "ft.containers.up_single_container_target",
        lambda target: created.append(target) or True,
    )

    assert containers.ensure_container_target_running("ubuntu") is True
    assert created == ["ubuntu"]


def test_container_up_ubuntu_enables_ssh_with_managed_key_mount(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Ubuntu disposable targets should publish SSH and mount the managed key."""
    commands: list[list[str]] = []
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    public_key_path = containers.container_host_ssh_public_key_path("ubuntu")
    assert public_key_path is not None
    public_key_path.parent.mkdir(parents=True, exist_ok=True)
    public_key_path.write_text(
        "ssh-ed25519 AAAATEST dev-fortress-ubuntu\n", encoding="utf-8"
    )

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:4] == [
            "docker",
            "image",
            "inspect",
            "dev-container-fortress:ubuntu-test",
        ]:
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        if command[:4] == [
            "docker",
            "container",
            "inspect",
            "dev-fortress-ubuntu-test",
        ]:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
        if command[:3] == ["docker", "run", "--detach"]:
            return subprocess.CompletedProcess(command, 0, stdout="cid\n", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    assert containers.up_single_container_target("ubuntu") is True
    run_command = commands[-1]
    assert "--publish" in run_command
    assert "127.0.0.1:2222:2222" in run_command
    assert "--volume" in run_command
    assert f"{public_key_path}:/tmp/dev-fortress-authorized-key:ro" in run_command
    assert run_command[-4:] == [
        "sudo",
        "/usr/local/bin/start-test-target",
        "sshd",
        "/tmp/dev-fortress-authorized-key",
    ]


def test_container_up_arch_publishes_dedicated_ssh_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arch disposable targets should forward their own loopback SSH port."""
    commands: list[list[str]] = []

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:3] == ["docker", "container", "inspect"]:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    assert containers.up_single_container_target("arch") is True
    run_command = commands[-1]
    assert "127.0.0.1:2224:2222" in run_command
    assert "dev-container-fortress:arch-test" in run_command


def test_container_up_alpine_enables_ssh_entrypoint(monkeypatch: object) -> None:
    """Alpine disposable targets should now use the SSH-oriented entrypoint."""
    commands: list[list[str]] = []

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:4] == [
            "docker",
            "image",
            "inspect",
            "dev-container-fortress:alpine-test",
        ]:
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        if command[:4] == [
            "docker",
            "container",
            "inspect",
            "dev-fortress-alpine-test",
        ]:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
        if command[:3] == ["docker", "run", "--detach"]:
            return subprocess.CompletedProcess(command, 0, stdout="cid\n", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    assert containers.up_single_container_target("alpine") is True
    run_command = commands[-1]
    assert run_command[-4:] == [
        "sudo",
        "/usr/local/bin/start-test-target",
        "sshd",
        "/tmp/dev-fortress-authorized-key",
    ]


def test_container_down_runs_for_all_targets(monkeypatch: object) -> None:
    """Down should iterate every target selected by the resolver."""
    calls: list[str] = []

    def fake_down(target: str) -> bool:
        calls.append(target)
        return True

    monkeypatch.setattr("ft.containers.down_single_container_target", fake_down)

    result = runner.invoke(app, ["container", "down", "all"])

    assert result.exit_code == 0
    assert calls == ["ubuntu", "alpine", "arch"]


def test_container_reset_runs_for_wildcard_target(monkeypatch: object) -> None:
    """Reset should iterate every target selected by the resolver."""
    calls: list[str] = []

    def fake_reset(target: str) -> bool:
        calls.append(target)
        return True

    monkeypatch.setattr("ft.containers.reset_single_container_target", fake_reset)

    result = runner.invoke(app, ["container", "reset", "*"])

    assert result.exit_code == 0
    assert calls == ["ubuntu", "alpine", "arch"]


def test_container_logs_runs_for_single_target(monkeypatch: object) -> None:
    """Logs should resolve one target and delegate to the interactive helper."""
    calls: list[str] = []

    def fake_logs(target: str) -> int:
        calls.append(target)
        return 0

    monkeypatch.setattr("ft.containers.logs_single_container_target", fake_logs)

    result = runner.invoke(app, ["container", "logs", "ubuntu"])

    assert result.exit_code == 0
    assert calls == ["ubuntu"]


def test_container_exec_passes_command_arguments(monkeypatch: object) -> None:
    """Exec should pass through the requested command arguments unchanged."""
    calls: list[tuple[str, list[str]]] = []

    def fake_exec(target: str, command: list[str]) -> int:
        calls.append((target, command))
        return 0

    monkeypatch.setattr("ft.containers.exec_single_container_target", fake_exec)

    result = runner.invoke(app, ["container", "exec", "ubuntu", "env", "TERM"])

    assert result.exit_code == 0
    assert calls == [("ubuntu", ["env", "TERM"])]


@pytest.mark.parametrize(
    ("stdin_is_tty", "expected_flags"),
    [(True, ["-it"]), (False, ["-i"])],
)
def test_exec_helpers_allocate_tty_only_for_terminals(
    monkeypatch: object, stdin_is_tty: bool, expected_flags: list[str]
) -> None:
    """Exec helpers should request a TTY only when stdin is a terminal."""
    calls: list[list[str]] = []

    def fake_stream(command: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("sys.stdin.isatty", lambda: stdin_is_tty)
    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("ft.containers.container_exists", lambda target: True)
    monkeypatch.setattr("ft.workspaces.workspace_exists", lambda profile: True)

    assert containers.exec_single_container_target("ubuntu", ["true"]) == 0
    assert workspaces.exec_workspace_profile("ubuntu-base", ["true"]) == 0

    assert [command[2:-2] for command in calls] == [expected_flags, expected_flags]


def test_container_shell_runs_for_single_target(monkeypatch: object) -> None:
    """Shell should resolve one target and delegate to the interactive helper."""
    calls: list[str] = []

    def fake_shell(target: str) -> int:
        calls.append(target)
        return 0

    monkeypatch.setattr("ft.containers.shell_single_container_target", fake_shell)

    result = runner.invoke(app, ["container", "shell", "alpine"])

    assert result.exit_code == 0
    assert calls == ["alpine"]


def test_container_refresh_runs_for_single_target(monkeypatch: object) -> None:
    """Refresh should resolve one target and delegate to the chained helper."""
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_refresh(target: str, **kwargs: object) -> bool:
        calls.append((target, kwargs))
        return True

    monkeypatch.setattr("ft.containers.refresh_single_container_target", fake_refresh)

    result = runner.invoke(app, ["container", "refresh", "ubuntu"])

    assert result.exit_code == 0
    assert calls == [
        (
            "ubuntu",
            {
                "shell_config_source": "github",
                "shell_config_repo_url": "https://github.com/GrndZero101/shell-config.git",
                "shell_config_branch": "main",
                "shell_config_local_dir": None,
                "shell_config_stage_from": None,
                "no_cache": False,
            },
        )
    ]


def test_container_enter_runs_for_single_target(monkeypatch: object) -> None:
    """Enter should resolve one target and delegate to the chained helper."""
    calls: list[str] = []

    def fake_enter(target: str) -> int:
        calls.append(target)
        return 0

    monkeypatch.setattr("ft.containers.enter_single_container_target", fake_enter)

    result = runner.invoke(app, ["container", "enter", "alpine"])

    assert result.exit_code == 0
    assert calls == ["alpine"]
