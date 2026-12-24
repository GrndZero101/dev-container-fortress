"""Tests for the ft workspace commands."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from command_helpers import fake_workspace_up_run, runner, write_host_config
from ft.cli import app
from ft.models import (
    WorkspaceProfileManifest,
)

from ft import workspaces


def test_workspace_group_uses_help_when_no_args_are_passed() -> None:
    """Workspace subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["workspace"])

    assert result.exit_code == 0
    assert "mounted Dev Fortress daily-driver workspace containers" in result.stdout
    assert "build" in result.stdout
    assert "status" in result.stdout
    assert "up" in result.stdout
    assert "down" in result.stdout
    assert "reset" in result.stdout
    assert "enter" in result.stdout
    assert "doctor" in result.stdout


def test_workspace_auth_group_uses_help_when_no_args_are_passed() -> None:
    """Workspace auth subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["workspace", "auth"])

    assert result.exit_code == 0
    assert "Inspect auth and persisted-state handoff points" in result.stdout
    assert "doctor" in result.stdout


def test_workspace_secrets_group_uses_help_when_no_args_are_passed() -> None:
    """Workspace secrets subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["workspace", "secrets"])

    assert result.exit_code == 0
    assert "Bootstrap and inspect disposable secrets state" in result.stdout
    assert "init-test" in result.stdout


def test_deploy_init_supports_workspace_parent_override(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Deploy init should support a custom remote workspace parent."""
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
            "--workspace-parent",
            "~/workspaces/custom",
            "--skip-shell-config",
        ],
    )

    assert result.exit_code == 0
    assert len(calls) == 2
    assert calls[0][-1] == "mkdir -p -- ~/workspaces/custom"
    assert "~/workspaces/custom/dev-container-fortress" in calls[1][-1]
    assert "shell-config" not in calls[1][-1]


def test_workspace_status_defaults_to_all_profiles(monkeypatch: object) -> None:
    """Workspace status should render every repo-owned profile when omitted."""
    calls: list[list[str]] = []

    monkeypatch.setattr(
        "ft.workspaces.workspace_profile_names", lambda: ["ubuntu-base"]
    )
    monkeypatch.setattr(
        "ft.workspaces.render_workspace_status",
        lambda profiles: calls.append(profiles),
    )

    result = runner.invoke(app, ["workspace", "status"])

    assert result.exit_code == 0
    assert calls == [["ubuntu-base"]]


def test_workspace_profile_manifest_includes_named_profiles() -> None:
    """The repo-owned workspace manifest should expose the initial profile set."""

    assert workspaces.workspace_profile_names() == [
        "ubuntu-base",
        "ubuntu-cloud-aws",
        "ubuntu-cloud-azure",
        "ubuntu-full",
        "ubuntu-full-rolling",
        "ubuntu-gitforge",
        "ubuntu-secrets",
    ]
    manifest = workspaces.load_workspace_profile_manifest()
    assert manifest.profiles["ubuntu-full-rolling"].os_release == "rolling"
    assert manifest.profiles["ubuntu-full"].os_release is None
    assert sorted(manifest.tool_layers) == ["aws", "azure", "gitforge", "secrets"]
    assert manifest.tool_layers["gitforge"].mode == "image_build"
    assert manifest.tool_layers["gitforge"].build_arg == "WORKSPACE_TOOL_LAYER_GITFORGE"
    assert manifest.tool_layers["secrets"].mode == "image_build"
    assert manifest.tool_layers["secrets"].build_arg == "WORKSPACE_TOOL_LAYER_SECRETS"
    assert manifest.profiles["ubuntu-secrets"].persisted_mounts == [
        "cache",
        "state",
        "zoxide",
        "atuin",
        "gnupg",
        "password-store",
    ]


def test_workspace_persisted_mounts_never_hide_the_image_data_root() -> None:
    """No profile mount may cover the image-owned XDG data root wholesale."""

    manifest = workspaces.load_workspace_profile_manifest()
    for profile in manifest.profiles.values():
        for mount_name in profile.persisted_mounts:
            container_path = workspaces.workspace_persisted_container_path(mount_name)
            assert container_path.rstrip("/") != "/home/vscode/.local/share"
            assert container_path.rstrip("/") != "/home/vscode/.local"


def test_workspace_forge_mounts_target_the_cli_config_dirs() -> None:
    """The gh and glab mounts cover the directories the CLIs actually use."""

    assert (
        workspaces.workspace_persisted_container_path("gh") == "/home/vscode/.config/gh"
    )
    assert (
        workspaces.workspace_persisted_container_path("glab")
        == "/home/vscode/.config/glab-cli"
    )


def test_validate_workspace_profile_fails_when_ft_does_not_run(
    monkeypatch: object,
) -> None:
    """Workspace validation should fail when the image toolchain is broken."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(command, 0, stdout="", stderr=""),
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_shell_config_resolution",
        lambda checkout: {"available": False, "detail": "not mounted"},
    )
    shell_outputs = {
        "whoami": "vscode",
        "pwd": "/workspace/dev-container-fortress",
        "SHELL_CONFIG_PROFILE": "zsh-tll-citadel-dev-fortress",
        "PATH": "/home/vscode/.local/bin:/usr/bin",
        "test -d /workspace/dev-container-fortress": "mounted",
    }

    def fake_shell_text(container_name: str, command: str) -> tuple[bool, str]:
        if command.startswith("ft "):
            return False, "zsh:1: no such file or directory: /home/vscode/.local/bin/ft"
        for marker, output in shell_outputs.items():
            if marker in command:
                return True, output
        return True, "ok"

    monkeypatch.setattr("ft.containers.shell_text", fake_shell_text)

    report = workspaces.validate_workspace_profile(
        "ubuntu-base",
        WorkspaceProfileDefinition(
            description="base",
            working_directory="/workspace/dev-container-fortress",
        ),
    )
    check_map = {check["check"]: check for check in report["checks"]}

    assert report["success"] is False
    assert check_map["ft"]["stat"] == "FAIL"
    assert "no such file" in check_map["ft"]["detail"]
    assert check_map["uv"]["stat"] == "OK"
    assert check_map["nvim"]["stat"] == "OK"


def test_workspace_build_uses_resolved_profile(monkeypatch: object) -> None:
    """Workspace build should resolve the named profile before building."""
    calls: list[tuple[str, str, bool]] = []

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )

    def fake_build(profile_name: str, profile: object, **kwargs: object) -> bool:
        calls.append((profile_name, kwargs["shell_config_source"], kwargs["no_cache"]))
        return True

    monkeypatch.setattr("ft.workspaces.build_workspace_profile", fake_build)

    result = runner.invoke(
        app,
        [
            "workspace",
            "build",
            "ubuntu-base",
            "--shell-config-source",
            "local",
            "--no-cache",
        ],
    )

    assert result.exit_code == 0
    assert calls == [("ubuntu-base", "local", True)]


def test_workspace_pull_tags_published_image_for_host_architecture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pull fetches the published image for this architecture and tags it locally."""
    streamed: list[list[str]] = []
    captured: list[list[str]] = []

    def fake_stream(command: list[str]) -> subprocess.CompletedProcess[str]:
        streamed.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        captured.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(app, ["workspace", "pull", "ubuntu-full"])

    published = "ghcr.io/grndzero101/dev-container-fortress:ubuntu-full"
    assert result.exit_code == 0
    assert streamed == [["docker", "pull", "--platform", "linux/amd64", published]]
    assert captured == [
        [
            "docker",
            "tag",
            published,
            "dev-container-fortress:workspace-ubuntu-full",
        ]
    ]


def test_workspace_pull_fails_without_published_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A profile CI does not publish points to a local build instead."""
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: pytest.fail("docker should not run"),
    )

    result = runner.invoke(app, ["workspace", "pull", "ubuntu-secrets"])

    assert result.exit_code == 1
    # Rich wraps long lines, so compare with the whitespace collapsed.
    assert "ft workspace build ubuntu-secrets" in " ".join(result.output.split())


def test_workspace_pull_hints_local_build_when_pull_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed pull, such as a missing architecture, suggests the local build."""
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: subprocess.CompletedProcess(command, 1, stdout="", stderr=""),
    )
    monkeypatch.setattr(
        "ft.common.run_command", lambda command: pytest.fail("tag should not run")
    )

    result = runner.invoke(app, ["workspace", "pull", "ubuntu-full"])

    assert result.exit_code == 1
    # Rich wraps long lines, so compare with the whitespace collapsed.
    assert "ft workspace build ubuntu-full" in " ".join(result.output.split())


def test_build_workspace_profile_forwards_image_build_layer_args(
    monkeypatch: object,
) -> None:
    """Workspace build should pass image-build layer args through to Docker."""
    from ft.models import WorkspaceProfileDefinition

    calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "tool_layers": {
                    "gitforge": {
                        "description": "forge",
                        "mode": "image_build",
                        "build_arg": "WORKSPACE_TOOL_LAYER_GITFORGE",
                    }
                },
                "profiles": {
                    "ubuntu-gitforge": {
                        "description": "gitforge",
                        "container_target": "ubuntu",
                        "tool_layers": ["gitforge"],
                    }
                },
            }
        ),
    )

    def fake_build(target: str, **kwargs: object) -> bool:
        calls.append({"target": target, **kwargs})
        return True

    monkeypatch.setattr("ft.containers.build_single_container_target", fake_build)

    profile = WorkspaceProfileDefinition(
        description="gitforge",
        container_target="ubuntu",
        tool_layers=["gitforge"],
    )

    assert (
        workspaces.build_workspace_profile(
            "ubuntu-gitforge",
            profile,
            shell_config_source="github",
            shell_config_repo_url="https://github.com/GrndZero101/shell-config.git",
            shell_config_branch="main",
            shell_config_local_dir=None,
            shell_config_stage_from=None,
            no_cache=False,
        )
        is True
    )
    assert calls[0]["extra_build_args"] == ["WORKSPACE_TOOL_LAYER_GITFORGE=1"]


def test_build_workspace_profile_forwards_os_release(monkeypatch: object) -> None:
    """A profile os_release should select the base image release at build time."""
    from ft.models import WorkspaceProfileDefinition

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "profiles": {
                    "ubuntu-rolling": {
                        "description": "rolling",
                        "os_release": "rolling",
                    }
                }
            }
        ),
    )

    def fake_build(target: str, **kwargs: object) -> bool:
        calls.append({"target": target, **kwargs})
        return True

    monkeypatch.setattr("ft.containers.build_single_container_target", fake_build)

    profile = WorkspaceProfileDefinition(
        description="rolling", container_target="ubuntu", os_release="rolling"
    )

    assert (
        workspaces.build_workspace_profile(
            "ubuntu-rolling",
            profile,
            shell_config_source="github",
            shell_config_repo_url="https://github.com/GrndZero101/shell-config.git",
            shell_config_branch="main",
            shell_config_local_dir=None,
            shell_config_stage_from=None,
            no_cache=False,
        )
        is True
    )
    assert calls[0]["extra_build_args"] == ["UBUNTU_RELEASE=rolling"]
    assert calls[0]["image_tag"] == "dev-container-fortress:workspace-ubuntu-rolling"


def test_workspace_profile_rejects_os_release_without_release_support() -> None:
    """Targets without a release build arg should refuse an os_release."""
    from ft.models import WorkspaceProfileDefinition
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="does not support os_release"):
        WorkspaceProfileDefinition(
            description="alpine", container_target="alpine", os_release="3.22"
        )


def test_workspace_up_passes_shell_config_checkout(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace up should forward the live shell-config checkout path."""
    shell_config_checkout = tmp_path / "shell-config"
    shell_config_checkout.mkdir()
    calls: list[tuple[str, Path | None]] = []

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )

    def fake_up(profile_name: str, profile: object, **kwargs: object) -> bool:
        calls.append((profile_name, kwargs["shell_config_checkout"]))
        return True

    monkeypatch.setattr("ft.workspaces.up_workspace_profile", fake_up)

    result = runner.invoke(
        app,
        [
            "workspace",
            "up",
            "ubuntu-base",
            "--shell-config-checkout",
            str(shell_config_checkout),
        ],
    )

    assert result.exit_code == 0
    assert calls == [("ubuntu-base", shell_config_checkout)]


def test_workspace_exec_runs_command(monkeypatch: object) -> None:
    """Workspace exec should pass the command vector through unchanged."""
    calls: list[tuple[str, list[str]]] = []

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )
    monkeypatch.setattr(
        "ft.workspaces.exec_workspace_profile",
        lambda profile_name, command: calls.append((profile_name, command)) or 0,
    )

    result = runner.invoke(
        app,
        ["workspace", "exec", "ubuntu-base", "--", "zsh", "-lc", "pwd"],
    )

    assert result.exit_code == 0
    assert calls == [("ubuntu-base", ["zsh", "-lc", "pwd"])]


def test_workspace_doctor_supports_json_output(monkeypatch: object) -> None:
    """Workspace doctor should pass the JSON renderer flag through."""
    calls: list[tuple[str, bool]] = []

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )

    def fake_doctor(
        profile_name: str,
        profile: object,
        *,
        shell_config_checkout: Path | None = None,
        json_output: bool = False,
    ) -> bool:
        calls.append((profile_name, json_output))
        return True

    monkeypatch.setattr("ft.workspaces.run_workspace_doctor", fake_doctor)

    result = runner.invoke(app, ["workspace", "doctor", "--json", "ubuntu-base"])

    assert result.exit_code == 0
    assert calls == [("ubuntu-base", True)]


def test_workspace_validate_supports_json_output(monkeypatch: object) -> None:
    """Workspace validate should emit structured JSON when requested."""
    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )
    monkeypatch.setattr(
        "ft.workspaces.validate_workspace_profile",
        lambda profile_name, profile, **kwargs: {
            "profile": profile_name,
            "container": f"dev-fortress-workspace-{profile_name}",
            "success": True,
            "checks": [{"stat": "OK", "check": "runtime_user", "detail": "vscode"}],
        },
    )

    result = runner.invoke(app, ["workspace", "validate", "--json", "ubuntu-base"])

    assert result.exit_code == 0
    assert '"profile": "ubuntu-base"' in result.stdout
    assert '"success": true' in result.stdout.lower()


def test_workspace_auth_doctor_supports_json_output(monkeypatch: object) -> None:
    """Workspace auth doctor should pass the JSON renderer flag through."""
    calls: list[tuple[str, bool]] = []

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )

    def fake_auth_doctor(
        profile_name: str,
        profile: object,
        *,
        json_output: bool = False,
    ) -> bool:
        calls.append((profile_name, json_output))
        return True

    monkeypatch.setattr("ft.workspaces.run_workspace_auth_doctor", fake_auth_doctor)

    result = runner.invoke(
        app, ["workspace", "auth", "doctor", "--json", "ubuntu-base"]
    )

    assert result.exit_code == 0
    assert calls == [("ubuntu-base", True)]


def test_workspace_auth_validate_supports_json_output(monkeypatch: object) -> None:
    """Workspace auth validate should emit structured JSON when requested."""
    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )
    monkeypatch.setattr(
        "ft.workspaces.validate_workspace_auth_runtime",
        lambda profile_name, profile: {
            "profile": profile_name,
            "container": f"dev-fortress-workspace-{profile_name}",
            "success": True,
            "checks": [{"stat": "OK", "check": "browser_helper", "detail": "ready"}],
        },
    )

    result = runner.invoke(
        app,
        ["workspace", "auth", "validate", "--json", "ubuntu-base"],
    )

    assert result.exit_code == 0
    assert '"profile": "ubuntu-base"' in result.stdout
    assert '"success": true' in result.stdout.lower()


def test_validate_workspace_auth_runtime_reports_secrets_readiness(
    monkeypatch: object,
) -> None:
    """Secrets auth validation should distinguish mounted and initialized state."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(command, 0, stdout="", stderr=""),
    )

    outputs = {
        "browser_helper": "ready\n",
        "browser_env": "unset\n",
        "host_browser_socket": "unset\n",
        "gpg_command": "/usr/bin/gpg\n",
        "pass_command": "/usr/bin/pass\n",
        "gpg_home_present": "present\n",
        "gpg_secret_key_present": "missing\n",
        "password_store_present": "present\n",
        "password_store_initialized": "missing\n",
    }

    def fake_shell_text(container_name: str, command: str) -> tuple[bool, str]:
        if "ft-host-browser-open" in command:
            return True, outputs["browser_helper"]
        if "BROWSER" in command:
            return True, outputs["browser_env"]
        if "DEV_FORTRESS_HOST_BROWSER_SOCKET" in command:
            return True, outputs["host_browser_socket"]
        if "command -v -- 'gpg'" in command:
            return True, outputs["gpg_command"]
        if "command -v -- 'pass'" in command:
            return True, outputs["pass_command"]
        if '[ -d "${HOME}/.gnupg" ]' in command:
            return True, outputs["gpg_home_present"]
        if "gpg --batch --list-secret-keys" in command:
            return True, outputs["gpg_secret_key_present"]
        if '[ -d "${HOME}/.password-store" ]' in command:
            return True, outputs["password_store_present"]
        if '[ -f "${HOME}/.password-store/.gpg-id" ]' in command:
            return True, outputs["password_store_initialized"]
        raise AssertionError(f"unexpected shell check: {command}")

    monkeypatch.setattr("ft.containers.shell_text", fake_shell_text)
    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "tool_layers": {
                    "secrets": {
                        "description": "secrets",
                        "mode": "image_build",
                        "build_arg": "WORKSPACE_TOOL_LAYER_SECRETS",
                    }
                },
                "profiles": {
                    "ubuntu-secrets": {
                        "description": "secrets",
                        "container_target": "ubuntu",
                        "tool_layers": ["secrets"],
                    }
                },
            }
        ),
    )

    profile = WorkspaceProfileDefinition(
        description="secrets",
        container_target="ubuntu",
        tool_layers=["secrets"],
    )

    report = workspaces.validate_workspace_auth_runtime("ubuntu-secrets", profile)
    check_map = {check["check"]: check for check in report["checks"]}

    assert report["success"] is True
    assert check_map["gpg_home_present"]["stat"] == "OK"
    assert check_map["gpg_secret_key_present"]["stat"] == "INFO"
    assert check_map["password_store_present"]["stat"] == "OK"
    assert check_map["password_store_initialized"]["stat"] == "INFO"


def test_workspace_secrets_init_test_creates_disposable_state(
    monkeypatch: object,
) -> None:
    """Disposable secrets bootstrap should initialize missing test state."""
    from ft.models import WorkspaceProfileDefinition

    reports = [
        {
            "success": True,
            "checks": [
                {
                    "stat": "INFO",
                    "check": "gpg_secret_key_present",
                    "detail": "missing",
                },
                {
                    "stat": "INFO",
                    "check": "password_store_initialized",
                    "detail": "missing",
                },
            ],
        },
        {
            "success": True,
            "checks": [
                {
                    "stat": "OK",
                    "check": "gpg_secret_key_present",
                    "detail": "present",
                },
                {
                    "stat": "OK",
                    "check": "password_store_initialized",
                    "detail": "initialized",
                },
            ],
        },
    ]
    shell_commands: list[str] = []

    monkeypatch.setattr("ft.workspaces.workspace_exists", lambda profile_name: True)
    monkeypatch.setattr(
        "ft.workspaces.validate_workspace_auth_runtime",
        lambda profile_name, profile: reports.pop(0),
    )

    def fake_shell_text(container_name: str, command: str) -> tuple[bool, str]:
        shell_commands.append(command)
        return True, "initialized disposable secrets with key ABC123\n"

    monkeypatch.setattr("ft.containers.shell_text", fake_shell_text)

    profile = WorkspaceProfileDefinition(
        description="secrets",
        container_target="ubuntu",
        tool_layers=["secrets"],
    )

    report = workspaces.init_test_workspace_secrets("ubuntu-secrets", profile)
    check_map = {check["check"]: check for check in report["checks"]}

    assert report["success"] is True
    assert report["disposable"] is True
    assert len(shell_commands) == 1
    assert "gpg --batch --generate-key" in shell_commands[0]
    assert check_map["init_test"]["stat"] == "OK"
    assert check_map["gpg_secret_key_present"]["stat"] == "OK"
    assert check_map["password_store_initialized"]["stat"] == "OK"


def test_workspace_secrets_init_test_refuses_existing_state(
    monkeypatch: object,
) -> None:
    """Disposable secrets bootstrap should not overwrite existing state by default."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.setattr("ft.workspaces.workspace_exists", lambda profile_name: True)
    monkeypatch.setattr(
        "ft.workspaces.validate_workspace_auth_runtime",
        lambda profile_name, profile: {
            "success": True,
            "checks": [
                {
                    "stat": "OK",
                    "check": "gpg_secret_key_present",
                    "detail": "present",
                },
                {
                    "stat": "OK",
                    "check": "password_store_initialized",
                    "detail": "initialized",
                },
            ],
        },
    )

    profile = WorkspaceProfileDefinition(
        description="secrets",
        container_target="ubuntu",
        tool_layers=["secrets"],
    )

    report = workspaces.init_test_workspace_secrets("ubuntu-secrets", profile)
    check_map = {check["check"]: check for check in report["checks"]}

    assert report["success"] is False
    assert check_map["existing_secrets_state"]["stat"] == "FAIL"


def test_workspace_secrets_init_test_force_uses_alias_safe_cleanup(
    monkeypatch: object,
) -> None:
    """Forced disposable bootstrap should bypass shell aliases during cleanup."""
    from ft.models import WorkspaceProfileDefinition

    reports = [
        {
            "success": True,
            "checks": [
                {
                    "stat": "OK",
                    "check": "gpg_secret_key_present",
                    "detail": "present",
                },
                {
                    "stat": "OK",
                    "check": "password_store_initialized",
                    "detail": "initialized",
                },
            ],
        },
        {
            "success": True,
            "checks": [
                {
                    "stat": "OK",
                    "check": "gpg_secret_key_present",
                    "detail": "present",
                },
                {
                    "stat": "OK",
                    "check": "password_store_initialized",
                    "detail": "initialized",
                },
            ],
        },
    ]
    shell_commands: list[str] = []

    monkeypatch.setattr("ft.workspaces.workspace_exists", lambda profile_name: True)
    monkeypatch.setattr(
        "ft.workspaces.validate_workspace_auth_runtime",
        lambda profile_name, profile: reports.pop(0),
    )

    def fake_shell_text(container_name: str, command: str) -> tuple[bool, str]:
        shell_commands.append(command)
        return True, "initialized disposable secrets with key ABC123\n"

    monkeypatch.setattr("ft.containers.shell_text", fake_shell_text)

    profile = WorkspaceProfileDefinition(
        description="secrets",
        container_target="ubuntu",
        tool_layers=["secrets"],
    )

    report = workspaces.init_test_workspace_secrets(
        "ubuntu-secrets", profile, force=True
    )

    assert report["success"] is True
    assert shell_commands[0].startswith("command find ")
    assert shell_commands[1].startswith("command find ")
    assert "gpg --batch --generate-key" in shell_commands[2]


def test_workspace_mount_plan_supports_json_output(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace mount-plan should render structured JSON."""
    shell_config_checkout = tmp_path / "shell-config"
    shell_config_checkout.mkdir()

    monkeypatch.setattr(
        "ft.workspaces.resolve_workspace_profile",
        lambda profile_name: (
            profile_name,
            object(),
        ),
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_mount_plan_payload",
        lambda profile_name, profile, **kwargs: {
            "profile": profile_name,
            "target": "ubuntu",
            "working_directory": "/workspace/dev-container-fortress",
            "tool_layers": [
                {
                    "name": "gitforge",
                    "mode": "image_build",
                    "description": "forge state",
                    "build_arg": "WORKSPACE_TOOL_LAYER_GITFORGE",
                }
            ],
            "image_build_layers": ["gitforge"],
            "state_only_layers": [],
            "shell_config": {
                "requested_path": str(kwargs["shell_config_checkout"]),
                "resolved_path": str(kwargs["shell_config_checkout"]),
                "source": "explicit",
                "available": True,
                "detail": "using --shell-config-checkout",
            },
            "shell_config_checkout": str(kwargs["shell_config_checkout"]),
            "mounts": [
                {
                    "host_path": "/host/dev-container-fortress",
                    "container_path": "/workspace/dev-container-fortress",
                }
            ],
        },
    )

    result = runner.invoke(
        app,
        [
            "workspace",
            "mount-plan",
            "--json",
            "ubuntu-base",
            "--shell-config-checkout",
            str(shell_config_checkout),
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["profile"] == "ubuntu-base"
    assert payload["tool_layers"][0]["name"] == "gitforge"
    assert payload["tool_layers"][0]["mode"] == "image_build"
    assert payload["image_build_layers"] == ["gitforge"]
    assert payload["shell_config"]["source"] == "explicit"


def test_workspace_shell_config_resolution_explicit(tmp_path: Path) -> None:
    """Explicit shell-config checkouts should resolve with clear provenance."""

    shell_config_checkout = tmp_path / "shell-config"
    shell_config_checkout.mkdir()

    resolution = workspaces.workspace_shell_config_resolution(shell_config_checkout)

    assert resolution["source"] == "explicit"
    assert resolution["available"] is True
    assert resolution["resolved_path"] == str(shell_config_checkout)


def test_workspace_shell_config_resolution_missing_default(monkeypatch: object) -> None:
    """Missing default shell-config checkouts should produce actionable detail."""

    monkeypatch.setattr(
        "ft.workspaces.workspace_default_shell_config_checkout", lambda: None
    )

    resolution = workspaces.workspace_shell_config_resolution(None)

    assert resolution["source"] == "none"
    assert resolution["available"] is False
    assert "pass --shell-config-checkout" in str(resolution["detail"])


def test_workspace_auth_checks_reflect_profile_mounts(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace auth checks should reflect the profile's persisted mount policy."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    # Workspace images export BROWSER for the host browser bridge.
    monkeypatch.delenv("BROWSER", raising=False)
    monkeypatch.delenv("GH_BROWSER", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "home")
    gh_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "workspaces"
        / "ubuntu-gitforge"
        / "config-gh"
    )
    gh_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / ".aws").mkdir(parents=True, exist_ok=True)

    profile = WorkspaceProfileDefinition(
        description="mixed",
        persisted_mounts=["gh", "glab", "aws"],
        tool_layers=["gitforge", "aws"],
    )

    checks = workspaces.workspace_auth_checks("ubuntu-gitforge", profile)
    check_map = {check["check"]: check for check in checks}

    assert check_map["ssh_agent"]["stat"] == "WARN"
    assert check_map["browser_env"]["stat"] == "INFO"
    assert check_map["github_cli_state"]["stat"] == "OK"
    assert check_map["gitlab_cli_state"]["stat"] == "WARN"
    assert check_map["aws_cli_state"]["stat"] == "OK"
    assert check_map["secrets_baseline"]["stat"] == "INFO"


def test_workspace_auth_checks_honor_browser_env(monkeypatch: object) -> None:
    """Workspace auth checks should report explicit browser env overrides."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.setenv("GH_BROWSER", "wslview")

    profile = WorkspaceProfileDefinition(
        description="gitforge",
        persisted_mounts=["gh"],
        tool_layers=["gitforge"],
    )

    checks = workspaces.workspace_auth_checks("ubuntu-gitforge", profile)
    check_map = {check["check"]: check for check in checks}

    assert check_map["gh_browser_env"]["stat"] == "OK"
    assert check_map["gh_browser_env"]["detail"] == "wslview"


def test_workspace_auth_checks_report_wsl_browser_strategy(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace auth checks should describe the WSL browser-launch strategy."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.delenv("BROWSER", raising=False)
    monkeypatch.delenv("GH_BROWSER", raising=False)
    monkeypatch.setenv("WSL_DISTRO_NAME", "dev-fortress")
    monkeypatch.setattr(
        "ft.workspaces.workspace_wsl_windows_system_path",
        lambda: tmp_path / "System32",
    )
    (tmp_path / "System32").mkdir()

    profile = WorkspaceProfileDefinition(
        description="gitforge",
        persisted_mounts=["gh"],
        tool_layers=["gitforge"],
    )

    checks = workspaces.workspace_auth_checks("ubuntu-gitforge", profile)
    check_map = {check["check"]: check for check in checks}

    assert check_map["browser_strategy"]["stat"] == "OK"
    assert (
        "/usr/local/bin/ft-host-browser-open" in check_map["browser_strategy"]["detail"]
    )


def test_workspace_auth_checks_report_secrets_baseline(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace auth checks should report the first-pass secrets baseline."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    profile = WorkspaceProfileDefinition(
        description="secrets",
        persisted_mounts=["cache", "state", "gnupg", "password-store"],
        tool_layers=["secrets"],
    )

    checks = workspaces.workspace_auth_checks("ubuntu-secrets", profile)
    check_map = {check["check"]: check for check in checks}

    assert check_map["gpg_state"]["stat"] == "WARN"
    assert check_map["password_store_state"]["stat"] == "WARN"
    assert check_map["secrets_baseline"]["stat"] == "OK"


def test_workspace_auth_checks_warn_when_secrets_mounts_are_missing(
    monkeypatch: object,
) -> None:
    """Secrets profiles should warn if runtime GPG or pass mounts are omitted."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)

    profile = WorkspaceProfileDefinition(
        description="secrets",
        persisted_mounts=["cache", "state"],
        tool_layers=["secrets"],
    )

    checks = workspaces.workspace_auth_checks("ubuntu-secrets", profile)
    check_map = {check["check"]: check for check in checks}

    assert check_map["secrets_baseline"]["stat"] == "WARN"
    assert "gnupg" in check_map["secrets_baseline"]["detail"]
    assert "password-store" in check_map["secrets_baseline"]["detail"]


def test_workspace_layer_command_checks_include_gitforge_commands(
    monkeypatch: object,
) -> None:
    """Gitforge image-build layers should require forge CLIs and xdg-open at validation time."""
    from ft.models import WorkspaceProfileDefinition, WorkspaceProfileManifest

    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "tool_layers": {
                    "gitforge": {
                        "description": "forge",
                        "mode": "image_build",
                        "build_arg": "WORKSPACE_TOOL_LAYER_GITFORGE",
                    }
                },
                "profiles": {
                    "ubuntu-gitforge": {
                        "description": "gitforge",
                        "container_target": "ubuntu",
                        "tool_layers": ["gitforge"],
                    }
                },
            }
        ),
    )

    profile = WorkspaceProfileDefinition(
        description="gitforge",
        container_target="ubuntu",
        tool_layers=["gitforge"],
    )

    assert workspaces.workspace_layer_command_checks(profile) == [
        "gh",
        "glab",
        "xdg-open",
    ]


def test_workspace_layer_command_checks_include_aws_command(
    monkeypatch: object,
) -> None:
    """AWS image-build layers should require the AWS CLI at validation time."""
    from ft.models import WorkspaceProfileDefinition, WorkspaceProfileManifest

    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "tool_layers": {
                    "aws": {
                        "description": "aws",
                        "mode": "image_build",
                        "build_arg": "WORKSPACE_TOOL_LAYER_AWS",
                    }
                },
                "profiles": {
                    "ubuntu-cloud-aws": {
                        "description": "aws",
                        "container_target": "ubuntu",
                        "tool_layers": ["aws"],
                    }
                },
            }
        ),
    )

    profile = WorkspaceProfileDefinition(
        description="aws",
        container_target="ubuntu",
        tool_layers=["aws"],
    )

    assert workspaces.workspace_layer_command_checks(profile) == ["aws"]


def test_workspace_layer_command_checks_include_secrets_commands(
    monkeypatch: object,
) -> None:
    """Secrets image-build layers should require GPG and pass at validation time."""
    from ft.models import WorkspaceProfileDefinition, WorkspaceProfileManifest

    monkeypatch.setattr(
        "ft.workspaces.load_workspace_profile_manifest",
        lambda: WorkspaceProfileManifest.model_validate(
            {
                "tool_layers": {
                    "secrets": {
                        "description": "secrets",
                        "mode": "image_build",
                        "build_arg": "WORKSPACE_TOOL_LAYER_SECRETS",
                    }
                },
                "profiles": {
                    "ubuntu-secrets": {
                        "description": "secrets",
                        "container_target": "ubuntu",
                        "tool_layers": ["secrets"],
                    }
                },
            }
        ),
    )

    profile = WorkspaceProfileDefinition(
        description="secrets",
        container_target="ubuntu",
        tool_layers=["secrets"],
    )

    assert workspaces.workspace_layer_command_checks(profile) == ["gpg", "pass"]


def test_workspace_up_configures_wsl_browser_bridge(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Workspace up should mount Windows interop and default browser envs on WSL hosts."""
    from ft.models import WorkspaceProfileDefinition

    commands: list[list[str]] = []
    windows_system_path = tmp_path / "mnt" / "c" / "Windows" / "System32"
    wsl_interop_root = tmp_path / "run" / "WSL"
    wsl_init_path = tmp_path / "init"
    browser_bridge_dir = tmp_path / "host-browser"
    browser_bridge_socket = browser_bridge_dir / "browser-open.sock"
    windows_system_path.mkdir(parents=True)
    wsl_interop_root.mkdir(parents=True)
    browser_bridge_dir.mkdir(parents=True)
    (wsl_interop_root / "622_interop").write_text("", encoding="utf-8")
    wsl_init_path.write_text("init\n", encoding="utf-8")

    monkeypatch.delenv("BROWSER", raising=False)
    monkeypatch.delenv("GH_BROWSER", raising=False)
    monkeypatch.setenv("DEV_CONTAINER_FORTRESS_OPTIONS", "none")
    monkeypatch.setenv("WSL_DISTRO_NAME", "dev-fortress")
    monkeypatch.setenv("WSL_INTEROP", str(wsl_interop_root / "622_interop"))
    monkeypatch.setattr(
        "ft.workspaces.workspace_wsl_windows_system_path",
        lambda: windows_system_path,
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_wsl_interop_root",
        lambda: wsl_interop_root,
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_wsl_init_path",
        lambda: wsl_init_path,
    )
    monkeypatch.setattr(
        "ft.workspaces.ensure_workspace_host_browser_bridge",
        lambda profile_name: browser_bridge_socket,
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_mount_plan", lambda *args, **kwargs: []
    )
    monkeypatch.setattr(
        "ft.workspaces.build_workspace_profile", lambda *args, **kwargs: True
    )

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:4] == [
            "docker",
            "image",
            "inspect",
            "dev-container-fortress:workspace-ubuntu-gitforge",
        ]:
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        if command[:4] == [
            "docker",
            "container",
            "inspect",
            "dev-fortress-workspace-ubuntu-gitforge",
        ]:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
        if command[:3] == ["docker", "run", "--detach"]:
            return subprocess.CompletedProcess(command, 0, stdout="cid\n", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: subprocess.CompletedProcess(command, 0),
    )

    profile = WorkspaceProfileDefinition(
        description="gitforge",
        container_target="ubuntu",
        tool_layers=["gitforge"],
    )

    assert workspaces.up_workspace_profile("ubuntu-gitforge", profile) is True
    run_command = commands[-1]
    assert "--volume" in run_command
    assert f"{browser_bridge_dir}:/tmp/dev-fortress-host-services" in run_command
    assert f"{windows_system_path}:{windows_system_path}:ro" in run_command
    assert f"{wsl_init_path}:{wsl_init_path}:ro" in run_command
    assert f"{wsl_interop_root}:{wsl_interop_root}" in run_command
    assert "--env" in run_command
    assert (
        "DEV_FORTRESS_HOST_BROWSER_SOCKET="
        "/tmp/dev-fortress-host-services/browser-open.sock" in run_command
    )
    assert "DEV_FORTRESS_WORKSPACE=1" in run_command
    assert "DEV_FORTRESS_AWS_LOGIN_MODE=device-code" in run_command
    assert "BROWSER=/usr/local/bin/ft-host-browser-open" in run_command
    assert "GH_BROWSER=/usr/local/bin/ft-host-browser-open" in run_command
    assert "WSL_DISTRO_NAME=dev-fortress" in run_command
    assert f"WSL_INTEROP={wsl_interop_root / '622_interop'}" in run_command


@pytest.mark.parametrize(
    ("names", "installs"),
    [(("claude-code", "tmux-full"), True), (("tmux-full",), False), ((), False)],
)
def test_workspace_up_installs_selected_claude_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    names: tuple[str, ...],
    installs: bool,
) -> None:
    """Workspace up should persist and install Claude Code only when selected."""
    from ft.models import WorkspaceProfileDefinition
    from ft.options import OptionSelection

    commands: list[list[str]] = []
    streamed: list[list[str]] = []
    monkeypatch.setattr(
        "ft.workspaces.workspace_state_root", lambda: tmp_path / "state"
    )
    monkeypatch.setattr("ft.common.host_runs_under_wsl", lambda: False)
    monkeypatch.setattr(
        "ft.workspaces.ensure_workspace_host_browser_bridge", lambda profile_name: None
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_host_checkout_mounts",
        lambda checkout: [(tmp_path / "repo", "/workspace/dev-container-fortress")],
    )
    monkeypatch.setattr("ft.common.run_command", fake_workspace_up_run(commands))
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: (
            streamed.append(command) or subprocess.CompletedProcess(command, 0)
        ),
    )

    profile = WorkspaceProfileDefinition(
        description="base", container_target="ubuntu", persisted_mounts=["cache"]
    )
    assert workspaces.up_workspace_profile(
        "ubuntu-base", profile, options=OptionSelection(names, "flag")
    )

    run_command = next(c for c in commands if c[:3] == ["docker", "run", "--detach"])
    claude_mounts = [
        f"{tmp_path / 'state' / 'ubuntu-base' / 'claude'}:/home/vscode/.claude",
        (
            f"{tmp_path / 'state' / 'ubuntu-base' / 'claude-versions'}:"
            "/home/vscode/.local/share/claude"
        ),
    ]
    selected = "claude-code" if installs else ""
    assert f"DEV_CONTAINER_FORTRESS_OPTIONS={selected}" in run_command
    for mount in claude_mounts:
        assert (mount in run_command) is installs
    assert ("CLAUDE_CONFIG_DIR=/home/vscode/.claude" in run_command) is installs
    floor = ["docker", "exec", "dev-fortress-workspace-ubuntu-base", "ft-brew-floor"]
    claude = [
        "docker",
        "exec",
        "dev-fortress-workspace-ubuntu-base",
        "ft-ensure-claude-code",
    ]
    assert streamed == ([floor, claude] if installs else [floor])
    output = capsys.readouterr().out
    assert ("skipping host-only tmux-full" in output) is ("tmux-full" in names)


def test_workspace_up_fails_when_claude_code_install_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed Claude Code install should fail workspace up."""
    from ft.models import WorkspaceProfileDefinition
    from ft.options import OptionSelection

    monkeypatch.setattr(
        "ft.workspaces.workspace_state_root", lambda: tmp_path / "state"
    )
    monkeypatch.setattr("ft.common.host_runs_under_wsl", lambda: False)
    monkeypatch.setattr(
        "ft.workspaces.ensure_workspace_host_browser_bridge", lambda profile_name: None
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_host_checkout_mounts", lambda checkout: []
    )
    monkeypatch.setattr("ft.common.run_command", fake_workspace_up_run([]))
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: subprocess.CompletedProcess(
            command, 1 if command[-1] == "ft-ensure-claude-code" else 0
        ),
    )

    profile = WorkspaceProfileDefinition(description="base")
    assert not workspaces.up_workspace_profile(
        "ubuntu-base", profile, options=OptionSelection(("claude-code",), "flag")
    )


@pytest.mark.parametrize(
    ("target", "floor_rc", "started"),
    [("ubuntu", 0, True), ("ubuntu", 1, False), ("alpine", 0, True)],
)
def test_workspace_up_mounts_brew_volume_and_runs_floor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    floor_rc: int,
    started: bool,
) -> None:
    """Homebrew targets get a per-profile brew volume and a floor run at start."""
    from ft.models import WorkspaceProfileDefinition
    from ft.options import OptionSelection

    commands: list[list[str]] = []
    streamed: list[list[str]] = []
    monkeypatch.setattr(
        "ft.workspaces.workspace_state_root", lambda: tmp_path / "state"
    )
    monkeypatch.setattr("ft.common.host_runs_under_wsl", lambda: False)
    monkeypatch.setattr(
        "ft.workspaces.ensure_workspace_host_browser_bridge", lambda profile_name: None
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_host_checkout_mounts", lambda checkout: []
    )
    monkeypatch.setattr("ft.common.run_command", fake_workspace_up_run(commands))
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command: (
            streamed.append(command) or subprocess.CompletedProcess(command, floor_rc)
        ),
    )

    profile = WorkspaceProfileDefinition(description="base", container_target=target)
    assert (
        workspaces.up_workspace_profile(
            "p", profile, options=OptionSelection((), "flag")
        )
        is started
    )

    run_command = next(c for c in commands if c[:3] == ["docker", "run", "--detach"])
    homebrew = target != "alpine"
    volume = "dev-fortress-brew-p:/home/linuxbrew/.linuxbrew"
    assert (volume in run_command) is homebrew
    expected = [["docker", "exec", "dev-fortress-workspace-p", "ft-brew-floor"]]
    assert streamed == (expected if homebrew else [])


@pytest.mark.parametrize(("args", "volume_removed"), [(["--brew"], True), ([], False)])
def test_workspace_reset_removes_brew_volume_only_when_asked(
    monkeypatch: pytest.MonkeyPatch, args: list[str], volume_removed: bool
) -> None:
    """`ft workspace reset --brew` should also remove the Homebrew volume."""
    commands: list[list[str]] = []

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)
    result = runner.invoke(app, ["workspace", "reset", "ubuntu-base", *args])

    assert result.exit_code == 0
    assert (
        ["docker", "volume", "rm", "dev-fortress-brew-ubuntu-base"] in commands
    ) is volume_removed


@pytest.mark.parametrize(("selected", "checked"), [("claude-code", True), ("", False)])
def test_validate_workspace_profile_checks_selected_claude_code(
    monkeypatch: pytest.MonkeyPatch, selected: str, checked: bool
) -> None:
    """Validation should run Claude Code only when the workspace selected it."""
    from ft.models import WorkspaceProfileDefinition

    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(command, 0, stdout="", stderr=""),
    )
    monkeypatch.setattr(
        "ft.workspaces.workspace_shell_config_resolution",
        lambda checkout: {"available": False, "detail": "not mounted"},
    )
    shell_outputs = {
        "whoami": "vscode",
        "pwd": "/workspace/dev-container-fortress",
        "SHELL_CONFIG_PROFILE": "zsh-tll-citadel-dev-fortress",
        "PATH": "/home/vscode/.local/bin:/usr/bin",
        "test -d /workspace/dev-container-fortress": "mounted",
        "DEV_CONTAINER_FORTRESS_OPTIONS": selected,
        "claude --version": "2.1.0 (Claude Code)",
    }

    def fake_shell_text(container_name: str, command: str) -> tuple[bool, str]:
        for marker, output in shell_outputs.items():
            if marker in command:
                return True, output
        return True, "ok"

    monkeypatch.setattr("ft.containers.shell_text", fake_shell_text)

    report = workspaces.validate_workspace_profile(
        "ubuntu-base", WorkspaceProfileDefinition(description="base")
    )
    check_map = {check["check"]: check for check in report["checks"]}

    assert report["success"] is True
    assert ("claude_code" in check_map) is checked


@pytest.mark.parametrize(
    ("args", "mode", "claude_code"),
    [
        (["--options", "claude-code"], "host", "true"),
        (["--options", "claude-code", "--mode", "workspace"], "workspace", "false"),
    ],
)
def test_host_bootstrap_renders_mode_and_skips_options_for_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    mode: str,
    claude_code: str,
) -> None:
    """Workspace mode reaches Ansible and turns the optional components off."""
    config_path = write_host_config(tmp_path)
    inventories: list[str] = []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("DEV_CONTAINER_FORTRESS_OPTIONS", raising=False)

    def fake_stream(
        command: list[str], *, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        inventories.append(Path(command[2]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ansible-playbook")

    result = runner.invoke(
        app,
        ["host", "bootstrap", "localhost", "--config", str(config_path), *args],
    )

    assert result.exit_code == 0
    assert f'dev_container_fortress_host_mode: "{mode}"' in inventories[0]
    assert f"dev_container_fortress_claude_code_manage: {claude_code}" in inventories[0]
    assert ("skipping claude-code in workspace mode" in result.output) == (
        mode == "workspace"
    )
