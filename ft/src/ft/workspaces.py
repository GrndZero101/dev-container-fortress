"""Daily-driver workspaces: profiles, mounts, auth, lifecycle, and reports."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import typer
from rich.table import Table

from ft import browser_bridge, common, containers, hosts, platforms
from ft.container_runtime import (
    HOMEBREW_PREFIX,
    OPTION_ENV,
    OPTION_MOUNTS,
    PERSISTED_MOUNT_PATHS,
    START_STEPS,
)
from ft.container_targets import CONTAINER_TARGETS
from ft.models import (
    WorkspaceProfileDefinition,
    WorkspaceProfileManifest,
    WorkspaceToolLayerDefinition,
)
from ft.options import (
    OPTIONS_ENV,
    OptionSelection,
)
from ft.secrets import run_secret_readiness_checks

# Core image toolchain commands that must run inside a workspace. Running them,
# rather than only resolving them on PATH, catches links left dangling when a
# mount hides the image-owned install roots under XDG_DATA_HOME.
WORKSPACE_TOOLCHAIN_CHECKS = (
    ("ft", "ft --help >/dev/null && print -r -- ok"),
    ("uv", "uv --version"),
    ("python", f"python{sys.version_info.major}.{sys.version_info.minor} --version"),
    ("nvim", "setopt pipefail; nvim --version | head -n 1"),
)


def workspace_profile_manifest_path() -> Path:
    """Return the repo-local workspace-profile manifest path."""
    return common.repo_root() / "ft" / "workspaces" / "profiles.toml"


def workspace_state_root() -> Path:
    """Return the XDG-aligned state root for workspace containers."""
    return common.dev_fortress_state_root() / "workspaces"


def load_workspace_profile_manifest() -> WorkspaceProfileManifest:
    """Load and validate the repo-local workspace-profile manifest."""
    manifest_path = workspace_profile_manifest_path()
    with manifest_path.open("rb") as handle:
        return WorkspaceProfileManifest.model_validate(tomllib.load(handle))


def resolve_workspace_profile(
    profile_name: str,
) -> tuple[str, WorkspaceProfileDefinition]:
    """Resolve exactly one named workspace profile from the repo manifest."""
    manifest = load_workspace_profile_manifest()
    if profile_name not in manifest.profiles:
        available = ", ".join(sorted(manifest.profiles))
        raise typer.BadParameter(
            f"unknown workspace profile: {profile_name!r} (available: {available})",
            param_hint="profile",
        )
    return profile_name, manifest.profiles[profile_name]


def workspace_profile_names() -> list[str]:
    """Return workspace profile names in deterministic order."""
    return sorted(load_workspace_profile_manifest().profiles)


def workspace_tool_layer_definitions(
    profile: WorkspaceProfileDefinition,
) -> list[tuple[str, WorkspaceToolLayerDefinition]]:
    """Return resolved tool-layer definitions for one workspace profile."""
    manifest = load_workspace_profile_manifest()
    return [
        (layer_name, manifest.tool_layers[layer_name])
        for layer_name in profile.tool_layers
    ]


def workspace_image_build_layers(
    profile: WorkspaceProfileDefinition,
) -> list[tuple[str, WorkspaceToolLayerDefinition]]:
    """Return workspace layers that would change image build behavior."""
    return [
        (layer_name, layer_definition)
        for layer_name, layer_definition in workspace_tool_layer_definitions(profile)
        if layer_definition.mode == "image_build"
    ]


def workspace_state_only_layers(
    profile: WorkspaceProfileDefinition,
) -> list[tuple[str, WorkspaceToolLayerDefinition]]:
    """Return workspace layers that are state and contract markers only."""
    return [
        (layer_name, layer_definition)
        for layer_name, layer_definition in workspace_tool_layer_definitions(profile)
        if layer_definition.mode == "state_only"
    ]


def workspace_container_name(profile_name: str) -> str:
    """Return the deterministic Docker container name for one workspace profile."""
    return f"dev-fortress-workspace-{profile_name}"


def workspace_image_tag(profile_name: str) -> str:
    """Return the deterministic Docker image tag for one workspace profile."""
    return f"dev-container-fortress:workspace-{profile_name}"


def workspace_default_shell_config_checkout() -> Path | None:
    """Return the default sibling shell-config checkout path when present."""
    candidate = common.repo_root().parent / "shell-config"
    return candidate if candidate.is_dir() else None


def workspace_runtime_shell_config_checkout(
    shell_config_checkout: Path | None,
) -> Path | None:
    """Resolve the optional shell-config checkout used for live bind mounts."""
    if shell_config_checkout is not None:
        return shell_config_checkout
    return workspace_default_shell_config_checkout()


def workspace_shell_config_resolution(
    shell_config_checkout: Path | None,
) -> dict[str, object]:
    """Describe how the workspace shell-config checkout was resolved."""
    if shell_config_checkout is not None:
        return {
            "requested_path": str(shell_config_checkout),
            "resolved_path": str(shell_config_checkout),
            "source": "explicit",
            "available": True,
            "detail": "using --shell-config-checkout",
        }

    default_checkout = workspace_default_shell_config_checkout()
    if default_checkout is not None:
        return {
            "requested_path": None,
            "resolved_path": str(default_checkout),
            "source": "sibling_default",
            "available": True,
            "detail": "using sibling ../shell-config checkout",
        }

    return {
        "requested_path": None,
        "resolved_path": None,
        "source": "none",
        "available": False,
        "detail": "no sibling ../shell-config checkout found; pass --shell-config-checkout /absolute/path/to/shell-config to mount it live",
    }


def workspace_persisted_host_path(profile_name: str, mount_name: str) -> Path:
    """Return the host-side persisted path for one named workspace mount."""
    mapping = {
        "cache": workspace_state_root() / profile_name / "cache",
        "state": workspace_state_root() / profile_name / "state",
        "zoxide": workspace_state_root() / profile_name / "zoxide",
        "atuin": workspace_state_root() / profile_name / "atuin",
        "gh": workspace_state_root() / profile_name / "config-gh",
        "glab": workspace_state_root() / profile_name / "config-glab",
        "aws": Path.home() / ".aws",
        "azure": workspace_state_root() / profile_name / "azure",
        "gnupg": workspace_state_root() / profile_name / "gnupg",
        "password-store": workspace_state_root() / profile_name / "password-store",
        "claude": workspace_state_root() / profile_name / "claude",
        "claude-versions": workspace_state_root() / profile_name / "claude-versions",
    }
    if mount_name not in mapping:
        raise ValueError(f"unsupported workspace persisted mount: {mount_name}")
    return mapping[mount_name]


def workspace_persisted_container_path(mount_name: str) -> str:
    """Return the in-container path for one named workspace persisted mount.

    The paths live in :data:`ft.container_runtime.PERSISTED_MOUNT_PATHS`,
    shared with the rendered devcontainers.
    """
    if mount_name not in PERSISTED_MOUNT_PATHS:
        raise ValueError(f"unsupported workspace persisted mount: {mount_name}")
    return PERSISTED_MOUNT_PATHS[mount_name]


def workspace_wsl_windows_system_path() -> Path:
    """Return the host-side Windows System32 path used for WSL browser interop."""
    return Path("/mnt/c/Windows/System32")


def workspace_wsl_interop_root() -> Path:
    """Return the host-side WSL interop runtime directory."""
    return Path("/run/WSL")


def workspace_wsl_init_path() -> Path:
    """Return the host-side WSL init binary used by Windows interop."""
    return Path("/init")


def workspace_host_browser_open_command() -> str:
    """Return the in-container helper used to reach the host browser."""
    return browser_bridge.CONTAINER_OPEN_COMMAND


def workspace_host_browser_bridge_dir(profile_name: str) -> Path:
    """Return the host-side directory used for browser bridge runtime state."""
    return workspace_state_root() / profile_name / "host-browser"


def workspace_container_host_browser_bridge_dir() -> str:
    """Return the in-container directory used for host browser bridge mounts."""
    return browser_bridge.CONTAINER_BRIDGE_DIR


def workspace_container_host_browser_socket() -> str:
    """Return the in-container Unix socket path for host browser bridge traffic."""
    return browser_bridge.CONTAINER_SOCKET


def workspace_host_browser_opener_command() -> list[str] | None:
    """Resolve the preferred host-side browser opener command."""
    override = os.environ.get("DEV_FORTRESS_HOST_BROWSER_OPENER")
    if override:
        return shlex.split(override)
    if common.host_runs_under_wsl() and shutil.which("wslview"):
        return ["wslview"]
    browser = os.environ.get("BROWSER")
    if browser:
        return shlex.split(browser)
    if shutil.which("xdg-open"):
        return ["xdg-open"]
    return None


def workspace_pid_is_alive(pid: int) -> bool:
    """Return whether one process id is currently alive."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def ensure_workspace_host_browser_bridge(profile_name: str) -> Path | None:
    """Ensure the host-side browser bridge broker is running and return its socket."""
    return ensure_host_browser_bridge(workspace_host_browser_bridge_dir(profile_name))


def ensure_host_browser_bridge(bridge_dir: Path) -> Path | None:
    """Ensure a browser bridge broker serves ``bridge_dir`` and return its socket.

    Args:
        bridge_dir: The host directory that holds the socket and the broker's
            pid and command files; containers bind-mount it.

    Returns:
        The socket path, or None when the host has no browser opener or the
        broker did not start.
    """
    opener_command = workspace_host_browser_opener_command()
    if opener_command is None:
        return None

    bridge_dir.mkdir(parents=True, exist_ok=True)
    socket_path = bridge_dir / browser_bridge.SOCKET_NAME
    pid_path = bridge_dir / "browser-open.pid"
    command_path = bridge_dir / "browser-open.command"
    opener_signature = json.dumps(
        {"bridge": browser_bridge.BRIDGE_VERSION, "opener": opener_command}
    )

    if pid_path.is_file():
        try:
            existing_pid = int(pid_path.read_text(encoding="utf-8").strip())
        except ValueError:
            existing_pid = 0
        existing_signature = ""
        if command_path.is_file():
            existing_signature = command_path.read_text(encoding="utf-8").strip()
        if (
            existing_pid > 0
            and socket_path.exists()
            and workspace_pid_is_alive(existing_pid)
            and existing_signature == opener_signature
        ):
            return socket_path
        if existing_pid > 0 and workspace_pid_is_alive(existing_pid):
            with contextlib.suppress(OSError):
                os.kill(existing_pid, signal.SIGTERM)

    if socket_path.exists():
        socket_path.unlink()

    command = [
        sys.executable,
        "-m",
        "ft.browser_bridge",
        str(socket_path),
        *opener_command,
    ]
    process = subprocess.Popen(
        command,
        cwd=str(common.repo_root() / "ft"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    pid_path.write_text(f"{process.pid}\n", encoding="utf-8")
    command_path.write_text(f"{opener_signature}\n", encoding="utf-8")

    deadline = time.time() + 2.0
    while time.time() < deadline:
        if socket_path.exists():
            return socket_path
        if process.poll() is not None:
            break
        time.sleep(0.05)
    return None


def workspace_host_checkout_mounts(
    shell_config_checkout: Path | None,
) -> list[tuple[Path, str]]:
    """Return required and optional host checkout mounts for one workspace."""
    mounts: list[tuple[Path, str]] = [
        (common.repo_root(), "/workspace/dev-container-fortress"),
    ]
    resolved_shell_config = workspace_runtime_shell_config_checkout(
        shell_config_checkout
    )
    if resolved_shell_config is not None:
        mounts.append((resolved_shell_config, "/workspace/shell-config"))
    return mounts


def workspace_mount_plan(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
    option_names: tuple[str, ...] = (),
) -> list[tuple[Path, str]]:
    """Return the complete host-to-container mount plan for one workspace profile.

    Args:
        profile_name: The workspace profile name.
        profile: The workspace profile definition.
        shell_config_checkout: An optional live shell-config checkout.
        option_names: Selected workspace options, whose persisted mounts are
            added after the profile's own.

    Returns:
        Host path and container path pairs.
    """
    mounts = workspace_host_checkout_mounts(shell_config_checkout)
    mount_names = list(profile.persisted_mounts)
    for option_name in option_names:
        mount_names.extend(
            mount_name
            for mount_name in OPTION_MOUNTS[option_name]
            if mount_name not in mount_names
        )
    for mount_name in mount_names:
        mounts.append(
            (
                workspace_persisted_host_path(profile_name, mount_name),
                workspace_persisted_container_path(mount_name),
            )
        )
    return mounts


def workspace_brew_volume(profile_name: str) -> str:
    """Return the named Docker volume that holds one workspace's Homebrew prefix.

    A named volume, unlike the bind mounts used for other persisted state, is
    seeded from the image on first use, so a warm image's floor arrives in
    seconds. Each profile gets its own, never shared between workspaces.

    Args:
        profile_name: The workspace profile name.

    Returns:
        The volume name, for example ``dev-fortress-brew-ubuntu-base``.
    """
    return f"dev-fortress-brew-{profile_name}"


def workspace_mount_plan_payload(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
) -> dict[str, object]:
    """Return a machine-readable mount plan payload for one workspace profile."""
    mounts = workspace_mount_plan(
        profile_name,
        profile,
        shell_config_checkout=shell_config_checkout,
    )
    shell_config = workspace_shell_config_resolution(shell_config_checkout)
    return {
        "profile": profile_name,
        "target": profile.container_target,
        "os_release": profile.os_release or "image default",
        "working_directory": profile.working_directory,
        "tool_layers": [
            {
                "name": layer_name,
                "mode": layer_definition.mode,
                "description": layer_definition.description,
                "build_arg": layer_definition.build_arg,
            }
            for layer_name, layer_definition in workspace_tool_layer_definitions(
                profile
            )
        ],
        "image_build_layers": [
            layer_name for layer_name, _ in workspace_image_build_layers(profile)
        ],
        "state_only_layers": [
            layer_name for layer_name, _ in workspace_state_only_layers(profile)
        ],
        "shell_config": shell_config,
        "shell_config_checkout": shell_config["resolved_path"],
        "named_volumes": (
            [
                {
                    "volume": workspace_brew_volume(profile_name),
                    "container_path": HOMEBREW_PREFIX,
                }
            ]
            if CONTAINER_TARGETS[profile.container_target].homebrew
            else []
        ),
        "mounts": [
            {
                "host_path": str(host_path),
                "container_path": container_path,
            }
            for host_path, container_path in mounts
        ],
    }


def workspace_auth_checks(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
) -> list[dict[str, str]]:
    """Return structured auth and persisted-state checks for one workspace profile."""
    checks: list[dict[str, str]] = []

    def add_check(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    ssh_auth_sock = os.environ.get("SSH_AUTH_SOCK")
    if ssh_auth_sock:
        ssh_auth_sock_path = Path(ssh_auth_sock)
        passed = ssh_auth_sock_path.exists()
        add_check(
            stat="OK" if passed else "WARN",
            check="ssh_agent",
            detail=str(ssh_auth_sock_path)
            if passed
            else f"missing {ssh_auth_sock_path}",
        )
    else:
        add_check(
            stat="WARN",
            check="ssh_agent",
            detail="SSH_AUTH_SOCK not set; SSH agent forwarding will be unavailable",
        )

    gh_browser = os.environ.get("GH_BROWSER")
    browser = os.environ.get("BROWSER")
    if gh_browser:
        add_check(
            stat="OK",
            check="gh_browser_env",
            detail=gh_browser,
        )
    elif browser:
        add_check(
            stat="OK",
            check="browser_env",
            detail=browser,
        )
    else:
        add_check(
            stat="INFO",
            check="browser_env",
            detail=(
                "BROWSER and GH_BROWSER are not set; gh will rely on in-container "
                "browser opener discovery and may fall back to device code"
            ),
        )

    if common.host_runs_under_wsl():
        windows_system_path = workspace_wsl_windows_system_path()
        if windows_system_path.is_dir():
            add_check(
                stat="OK",
                check="browser_strategy",
                detail=(
                    "WSL host detected; workspace will mount "
                    f"{windows_system_path} and forward WSL interop runtime paths; "
                    "default browser launch will go through "
                    f"{workspace_host_browser_open_command()} when no explicit "
                    "browser env is set"
                ),
            )
        else:
            add_check(
                stat="WARN",
                check="browser_strategy",
                detail=(
                    "WSL host detected but /mnt/c/Windows/System32 is unavailable; "
                    "container browser launch may fall back to device code"
                ),
            )
    else:
        add_check(
            stat="INFO",
            check="browser_strategy",
            detail="standard Linux browser opener flow",
        )

    browser_bridge_opener = workspace_host_browser_opener_command()
    if browser_bridge_opener is not None:
        add_check(
            stat="OK",
            check="host_browser_bridge",
            detail="host browser opener available",
        )
    else:
        add_check(
            stat="INFO",
            check="host_browser_bridge",
            detail="not available; container will rely on in-container opener behavior",
        )

    mount_checks: list[tuple[str, str]] = [
        ("gh", "github_cli_state"),
        ("glab", "gitlab_cli_state"),
        ("aws", "aws_cli_state"),
        ("azure", "azure_cli_state"),
        ("gnupg", "gpg_state"),
        ("password-store", "password_store_state"),
    ]
    for mount_name, check_name in mount_checks:
        if mount_name not in profile.persisted_mounts:
            add_check(
                stat="INFO",
                check=check_name,
                detail=f"not part of profile {profile_name}",
            )
            continue
        host_path = workspace_persisted_host_path(profile_name, mount_name)
        add_check(
            stat="OK" if host_path.is_dir() else "WARN",
            check=check_name,
            detail=str(host_path) if host_path.is_dir() else f"missing {host_path}",
        )

    if "secrets" in profile.tool_layers:
        missing_mounts = [
            mount_name
            for mount_name in ("gnupg", "password-store")
            if mount_name not in profile.persisted_mounts
        ]
        if missing_mounts:
            add_check(
                stat="WARN",
                check="secrets_baseline",
                detail=(
                    "secrets layer selected but profile is missing persisted mounts: "
                    + ", ".join(missing_mounts)
                ),
            )
        else:
            add_check(
                stat="OK",
                check="secrets_baseline",
                detail=(
                    "first-pass baseline: runtime-mounted ~/.gnupg and "
                    "~/.password-store for GPG-backed pass"
                ),
            )
    else:
        add_check(
            stat="INFO",
            check="secrets_baseline",
            detail=f"not part of profile {profile_name}",
        )

    return checks


def workspace_layer_command_checks(
    profile: WorkspaceProfileDefinition,
) -> list[str]:
    """Return runtime command checks implied by the workspace image-build layers."""
    checks: list[str] = []
    for layer_name, _ in workspace_image_build_layers(profile):
        if layer_name == "gitforge":
            checks.extend(["gh", "glab", "xdg-open"])
        if layer_name == "secrets":
            checks.extend(["gpg", "pass"])
        if layer_name == "aws":
            checks.append("aws")
    return checks


def build_workspace_auth_doctor_report(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
) -> dict[str, object]:
    """Build a structured auth-handoff report for one workspace profile."""
    checks = workspace_auth_checks(profile_name, profile)
    overall_success = all(check["stat"] not in {"FAIL", "WARN"} for check in checks)
    next_step = (
        "start the workspace with `ft workspace up "
        f"{profile_name}` after any missing auth or state paths are addressed."
    )
    return {
        "success": overall_success,
        "profile": profile_name,
        "target": profile.container_target,
        "tool_layers": [
            {
                "name": layer_name,
                "mode": layer_definition.mode,
                "description": layer_definition.description,
            }
            for layer_name, layer_definition in workspace_tool_layer_definitions(
                profile
            )
        ],
        "checks": checks,
        "next_step": next_step,
    }


def render_workspace_auth_doctor_report(report: dict[str, object]) -> None:
    """Render one workspace auth-doctor report in the standard human-readable format."""
    common.console.print("[bold]workspace auth checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report["checks"]:
        common.emit_validation_result(
            stat=str(check["stat"]),
            check=str(check["check"]),
            detail=str(check["detail"]),
        )
    common.console.print(f"next: {report['next_step']}")


def run_workspace_auth_doctor(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    json_output: bool = False,
) -> bool:
    """Render an auth-handoff report for one workspace profile."""
    report = build_workspace_auth_doctor_report(profile_name, profile)
    if json_output:
        common.json_dump(report)
    else:
        render_workspace_auth_doctor_report(report)
    return bool(report["success"])


def validate_workspace_auth_runtime(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
) -> dict[str, object]:
    """Validate runtime auth helpers and selected auth-oriented CLIs in one workspace."""
    container_name = workspace_container_name(profile_name)
    checks: list[dict[str, str]] = []
    success = True

    def add_result(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    inspect_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if inspect_result.returncode != 0:
        add_result(
            stat="FAIL",
            check="workspace",
            detail=f"workspace not found: {container_name}",
        )
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    runtime_checks = [
        (
            "browser_helper",
            "test -x /usr/local/bin/ft-host-browser-open && print -r -- ready",
        ),
        (
            "browser_env",
            (
                'if [ -n "${BROWSER:-}" ]; then print -r -- "${BROWSER}"; '
                'elif [ -n "${GH_BROWSER:-}" ]; then print -r -- "${GH_BROWSER}"; '
                "else print -r -- unset; fi"
            ),
        ),
        (
            "host_browser_socket",
            (
                'socket_path="${DEV_FORTRESS_HOST_BROWSER_SOCKET:-}"; '
                'if [ -z "${socket_path}" ]; then print -r -- unset; '
                'elif [ -S "${socket_path}" ]; then print -r -- "${socket_path}"; '
                'else print -r -- "missing ${socket_path}"; exit 1; fi'
            ),
        ),
    ]

    for check_name, command in runtime_checks:
        ok, output = containers.shell_text(container_name, command)
        normalized_output = common.last_non_empty_line(output)
        if check_name == "browser_helper":
            passed = ok and normalized_output == "ready"
            if passed:
                add_result(stat="OK", check=check_name, detail=normalized_output)
                continue
            add_result(
                stat="FAIL",
                check=check_name,
                detail=normalized_output or output or "check failed",
            )
            success = False
            continue
        if check_name == "browser_env":
            add_result(
                stat="OK" if normalized_output != "unset" else "INFO",
                check=check_name,
                detail=(
                    normalized_output
                    if normalized_output != "unset"
                    else "not configured in running workspace"
                ),
            )
            continue
        if check_name == "host_browser_socket":
            if ok and normalized_output:
                add_result(stat="OK", check=check_name, detail=normalized_output)
                continue
            if normalized_output == "unset":
                add_result(
                    stat="INFO",
                    check=check_name,
                    detail="not configured in running workspace",
                )
                continue
            add_result(
                stat="FAIL",
                check=check_name,
                detail=normalized_output or output or "check failed",
            )
            success = False

    for command_name in workspace_layer_command_checks(profile):
        ok, output = containers.shell_text(
            container_name, f"command -v -- '{command_name}'"
        )
        normalized_output = common.last_non_empty_line(output)
        add_result(
            stat="OK" if ok else "FAIL",
            check=f"{command_name}_command",
            detail=normalized_output or "command not found",
        )
        success = success and ok

    if "gitforge" in profile.tool_layers:
        for check_name, command in (
            (
                "gh_login_state",
                "gh auth status >/dev/null 2>&1 && print -r -- logged-in || print -r -- not-logged-in",
            ),
            (
                "glab_login_state",
                "glab auth status >/dev/null 2>&1 && print -r -- logged-in || print -r -- not-logged-in",
            ),
        ):
            ok, output = containers.shell_text(container_name, command)
            normalized_output = common.last_non_empty_line(output)
            add_result(
                stat="OK" if ok and normalized_output == "logged-in" else "INFO",
                check=check_name,
                detail=normalized_output or "unknown",
            )

    if "aws" in profile.tool_layers:
        add_result(
            stat="INFO",
            check="aws_login_mode",
            detail=(
                "browser launch is supported in workspace containers, but "
                "localhost callback OAuth is not guaranteed; prefer "
                "`aws sso login --use-device-code` for plain Docker workspaces"
            ),
        )
        for check_name, command, expected in (
            (
                "aws_state",
                (
                    'if [ -f "${HOME}/.aws/config" ] || [ -f "${HOME}/.aws/credentials" ]; '
                    "then print -r -- configured; else print -r -- missing; fi"
                ),
                "configured",
            ),
            (
                "aws_sso_cache",
                (
                    'if [ -d "${HOME}/.aws/sso/cache" ]; '
                    "then print -r -- present; else print -r -- missing; fi"
                ),
                "present",
            ),
        ):
            ok, output = containers.shell_text(container_name, command)
            normalized_output = common.last_non_empty_line(output)
            add_result(
                stat="OK" if ok and normalized_output == expected else "INFO",
                check=check_name,
                detail=normalized_output or "unknown",
            )

    if "azure" in profile.tool_layers:
        add_result(
            stat="INFO",
            check="azure_login_mode",
            detail=(
                "browser launch is supported in workspace containers, but "
                "localhost callback OAuth is not guaranteed; prefer device-code "
                "or equivalent non-localhost flows when available"
            ),
        )
        ok, output = containers.shell_text(
            container_name,
            (
                'if [ -d "${HOME}/.azure" ] && [ "$(ls -A "${HOME}/.azure" 2>/dev/null)" ]; '
                "then print -r -- configured; else print -r -- missing; fi"
            ),
        )
        normalized_output = common.last_non_empty_line(output)
        add_result(
            stat="OK" if ok and normalized_output == "configured" else "INFO",
            check="azure_state",
            detail=normalized_output or "unknown",
        )

    if "secrets" in profile.tool_layers:
        for check in run_secret_readiness_checks(
            lambda command: containers.shell_text(container_name, command)
        ):
            add_result(
                stat=check["stat"],
                check=check["check"],
                detail=check["detail"],
            )

    return {
        "profile": profile_name,
        "container": container_name,
        "success": success,
        "checks": checks,
    }


def workspace_check_map(report: dict[str, object]) -> dict[str, dict[str, str]]:
    """Return validation checks keyed by check name."""
    return {
        str(check["check"]): {
            "stat": str(check["stat"]),
            "detail": str(check["detail"]),
        }
        for check in report["checks"]
    }


def workspace_secrets_disposable_bootstrap_command() -> str:
    """Return the shell command that creates disposable GPG/pass test state."""
    return r"""
set -eu
test_identity='Dev Fortress Disposable Test <dev-fortress-test@example.invalid>'
key_batch="$(mktemp)"
cleanup() {
  rm -f "${key_batch}"
}
trap cleanup EXIT
umask 077
{
  print -r -- '%no-protection'
  print -r -- 'Key-Type: eddsa'
  print -r -- 'Key-Curve: ed25519'
  print -r -- 'Key-Usage: sign'
  print -r -- 'Subkey-Type: ecdh'
  print -r -- 'Subkey-Curve: cv25519'
  print -r -- 'Subkey-Usage: encrypt'
  print -r -- 'Name-Real: Dev Fortress Disposable Test'
  print -r -- 'Name-Email: dev-fortress-test@example.invalid'
  print -r -- 'Expire-Date: 7d'
  print -r -- '%commit'
} > "${key_batch}"
gpg --batch --generate-key "${key_batch}"
key_id="$(
  gpg --batch --list-secret-keys --with-colons dev-fortress-test@example.invalid \
    | awk -F: '$1 == "sec" { print $5; exit }'
)"
if [ -z "${key_id}" ]; then
  print -u2 -- 'failed to resolve disposable test GPG key id'
  exit 1
fi
pass init "${key_id}"
printf '%s\n' 'dev-fortress disposable smoke secret' \
  | pass insert -m -f dev-fortress/smoke-test >/dev/null
pass show dev-fortress/smoke-test >/dev/null
print -r -- "initialized disposable secrets with key ${key_id}"
""".strip()


def init_test_workspace_secrets(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    force: bool = False,
) -> dict[str, object]:
    """Initialize disposable GPG/pass state inside a running workspace."""
    container_name = workspace_container_name(profile_name)
    checks: list[dict[str, str]] = []

    def add_result(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    if "secrets" not in profile.tool_layers:
        add_result(
            stat="FAIL",
            check="profile",
            detail=f"profile {profile_name} does not include the secrets layer",
        )
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    if not workspace_exists(profile_name):
        add_result(
            stat="FAIL",
            check="workspace",
            detail=f"workspace not found: {container_name}",
        )
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    before_report = validate_workspace_auth_runtime(profile_name, profile)
    before_checks = workspace_check_map(before_report)
    has_secret_key = before_checks.get("gpg_secret_key_present", {}).get("stat") == "OK"
    has_initialized_store = (
        before_checks.get("password_store_initialized", {}).get("stat") == "OK"
    )
    if (has_secret_key or has_initialized_store) and not force:
        add_result(
            stat="FAIL",
            check="existing_secrets_state",
            detail=(
                "secret key or initialized password store already exists; "
                "rerun with --force only for disposable test state"
            ),
        )
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    if force:
        for cleanup_command in (
            'command find "${HOME}/.gnupg" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +',
            'command find "${HOME}/.password-store" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +',
        ):
            ok, output = containers.shell_text(container_name, cleanup_command)
            if not ok:
                add_result(
                    stat="FAIL",
                    check="cleanup",
                    detail=output or "failed to remove disposable test state",
                )
                return {
                    "profile": profile_name,
                    "container": container_name,
                    "success": False,
                    "checks": checks,
                }

    ok, output = containers.shell_text(
        container_name,
        workspace_secrets_disposable_bootstrap_command(),
    )
    add_result(
        stat="OK" if ok else "FAIL",
        check="init_test",
        detail=common.last_non_empty_line(output) or output or "bootstrap failed",
    )
    if not ok:
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    after_report = validate_workspace_auth_runtime(profile_name, profile)
    after_checks = workspace_check_map(after_report)
    for check_name in (
        "gpg_secret_key_present",
        "password_store_initialized",
    ):
        check = after_checks.get(check_name, {"stat": "FAIL", "detail": "missing"})
        add_result(
            stat=check["stat"],
            check=check_name,
            detail=check["detail"],
        )

    success = all(check["stat"] != "FAIL" for check in checks)
    return {
        "profile": profile_name,
        "container": container_name,
        "success": success,
        "checks": checks,
        "disposable": True,
    }


def validate_workspace_profile(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
) -> dict[str, object]:
    """Validate one mounted workspace container profile and return structured results."""
    container_name = workspace_container_name(profile_name)
    checks: list[dict[str, str]] = []
    success = True

    def add_result(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    inspect_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if inspect_result.returncode != 0:
        add_result(
            stat="FAIL",
            check="workspace",
            detail=f"workspace not found: {container_name}",
        )
        return {
            "profile": profile_name,
            "container": container_name,
            "success": False,
            "checks": checks,
        }

    shell_checks = [
        ("runtime_user", "whoami", "vscode"),
        ("working_directory", "pwd", profile.working_directory),
        (
            "active_profile",
            'print -r -- "${SHELL_CONFIG_PROFILE:-}"',
            "zsh-tll-citadel-dev-fortress",
        ),
        ("path_local_bin", 'print -r -- "$PATH"', "/home/vscode/.local/bin"),
        (
            "workspace_repo_mount",
            "test -d /workspace/dev-container-fortress && print -r -- mounted",
            "mounted",
        ),
    ]

    shell_config = workspace_shell_config_resolution(shell_config_checkout)
    if bool(shell_config["available"]):
        shell_checks.append(
            (
                "shell_config_mount",
                "test -d /workspace/shell-config && print -r -- mounted",
                "mounted",
            )
        )
    else:
        add_result(
            stat="INFO",
            check="shell_config_mount",
            detail=str(shell_config["detail"]),
        )

    for check_name, command, expected in shell_checks:
        ok, output = containers.shell_text(container_name, command)
        if not ok:
            add_result(stat="FAIL", check=check_name, detail=output)
            success = False
            continue
        if check_name == "path_local_bin":
            passed = f":{expected}:" in f":{output}:"
            detail = expected if passed else f"missing {expected}"
        else:
            normalized_output = common.last_non_empty_line(output)
            passed = normalized_output == expected
            detail = (
                normalized_output
                if passed
                else f"expected {expected}, got {normalized_output or output}"
            )
        add_result(
            stat="OK" if passed else "FAIL",
            check=check_name,
            detail=detail,
        )
        success = success and passed

    for check_name, command in WORKSPACE_TOOLCHAIN_CHECKS:
        ok, output = containers.shell_text(container_name, command)
        add_result(
            stat="OK" if ok else "FAIL",
            check=check_name,
            detail=common.last_non_empty_line(output)
            if ok
            else output or "command failed",
        )
        success = success and ok

    for command_name in workspace_layer_command_checks(profile):
        ok, output = containers.shell_text(
            container_name, f"command -v -- '{command_name}'"
        )
        normalized_output = common.last_non_empty_line(output)
        add_result(
            stat="OK" if ok else "FAIL",
            check=command_name,
            detail=normalized_output or "command not found",
        )
        success = success and ok

    # `ft workspace up` records the options it installed in the container.
    _, output = containers.shell_text(
        container_name, f'print -r -- "${{{OPTIONS_ENV}:-}}"'
    )
    if "claude-code" in common.last_non_empty_line(output).split(","):
        ok, output = containers.shell_text(container_name, "claude --version")
        add_result(
            stat="OK" if ok else "FAIL",
            check="claude_code",
            detail=common.last_non_empty_line(output)
            if ok
            else output or "command failed",
        )
        success = success and ok

    return {
        "profile": profile_name,
        "container": container_name,
        "success": success,
        "checks": checks,
    }


def workspace_status_value(profile_name: str) -> str:
    """Return the current Docker status value for one managed workspace container."""
    result = common.run_command(
        [
            "docker",
            "inspect",
            "-f",
            "{{.State.Status}}",
            workspace_container_name(profile_name),
        ]
    )
    if result.returncode == 0:
        return result.stdout.strip()
    return "missing"


def workspace_exists(profile_name: str) -> bool:
    """Return whether the managed workspace container currently exists."""
    result = common.run_command(
        ["docker", "container", "inspect", workspace_container_name(profile_name)]
    )
    return result.returncode == 0


def render_workspace_status(profile_names: list[str]) -> None:
    """Render a simple status table for one or more managed workspace profiles."""
    manifest = load_workspace_profile_manifest()
    table = Table(title="dev-container-fortress workspaces")
    table.add_column("profile", style="cyan")
    table.add_column("target", style="white")
    table.add_column("container", style="white")
    table.add_column("image", style="white")
    table.add_column("status", style="white")

    for profile_name in profile_names:
        profile = manifest.profiles[profile_name]
        table.add_row(
            profile_name,
            profile.container_target,
            workspace_container_name(profile_name),
            workspace_image_tag(profile_name),
            workspace_status_value(profile_name),
        )

    common.console.print(table)


def build_workspace_profile(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_source: str,
    shell_config_repo_url: str,
    shell_config_branch: str,
    shell_config_local_dir: str | None,
    shell_config_stage_from: Path | None,
    no_cache: bool,
) -> bool:
    """Build one workspace image from the profile's underlying container target."""
    image_build_layers = workspace_image_build_layers(profile)
    state_only_layers = workspace_state_only_layers(profile)

    if state_only_layers:
        common.console.print(
            "workspace layer markers that do not currently change the image: "
            + ", ".join(layer_name for layer_name, _ in state_only_layers)
        )
    if image_build_layers:
        common.console.print(
            "workspace layers that change image build behavior: "
            + ", ".join(layer_name for layer_name, _ in image_build_layers)
        )
    extra_build_args = [
        f"{layer_definition.build_arg}=1"
        for _, layer_definition in image_build_layers
        if layer_definition.build_arg is not None
    ]
    release_build_arg = CONTAINER_TARGETS[profile.container_target].release_build_arg
    if profile.os_release is not None and release_build_arg is not None:
        common.console.print(f"workspace OS release: {profile.os_release}")
        extra_build_args.append(f"{release_build_arg}={profile.os_release}")

    return containers.build_single_container_target(
        profile.container_target,
        image_tag=workspace_image_tag(profile_name),
        extra_build_args=extra_build_args or None,
        shell_config_source=shell_config_source,
        shell_config_repo_url=shell_config_repo_url,
        shell_config_branch=shell_config_branch,
        shell_config_local_dir=shell_config_local_dir,
        shell_config_stage_from=shell_config_stage_from,
        no_cache=no_cache,
    )


def pull_workspace_profile(
    profile_name: str, profile: WorkspaceProfileDefinition
) -> bool:
    """Pull a profile's published image and tag it as the local workspace image.

    Args:
        profile_name: Workspace profile name.
        profile: Workspace profile definition.

    Returns:
        True when the local workspace image tag now points at the published
        image, otherwise False after printing an actionable error.
    """
    if profile.published_image is None:
        common.console.print(
            f"[red]workspace profile {profile_name} has no published image;[/red] "
            f"build it with `ft workspace build {profile_name}`"
        )
        return False

    # An explicit platform makes a missing architecture fail at pull time
    # instead of when the workspace starts under emulation.
    pull_result = common.run_streaming_command(
        [
            "docker",
            "pull",
            "--platform",
            f"linux/{platforms.detect_architecture()}",
            profile.published_image,
        ]
    )
    if pull_result.returncode != 0:
        common.console.print(
            f"[red]failed to pull {profile.published_image}.[/red] CI publishes "
            f"amd64 images only today; build locally with `ft workspace build "
            f"{profile_name}`"
        )
        return False

    image_tag = workspace_image_tag(profile_name)
    tag_result = common.run_command(
        ["docker", "tag", profile.published_image, image_tag]
    )
    if tag_result.returncode != 0:
        common.console.print(
            (
                tag_result.stderr or tag_result.stdout or f"failed to tag {image_tag}"
            ).strip()
        )
        return False
    common.console.print(f"tagged {profile.published_image} as {image_tag}")
    return True


def build_workspace_doctor_report(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
) -> dict[str, object]:
    """Build a structured health report for one workspace profile."""
    overall_success = True
    checks: list[dict[str, str]] = []

    def add_check(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    docker_ok, docker_detail = common.docker_available()
    add_check(
        stat="OK" if docker_ok else "FAIL",
        check="docker",
        detail=docker_detail,
    )
    overall_success = overall_success and docker_ok

    image_tag = workspace_image_tag(profile_name)
    image_present = (
        common.run_command(["docker", "image", "inspect", image_tag]).returncode == 0
    )
    add_check(
        stat="OK" if image_present else "WARN",
        check="image",
        detail=image_tag if image_present else f"missing {image_tag}",
    )

    container_name = workspace_container_name(profile_name)
    container_status = workspace_status_value(profile_name)
    add_check(
        stat="OK" if container_status != "missing" else "WARN",
        check="container",
        detail=f"{container_name} ({container_status})",
    )

    dev_repo_path = common.repo_root()
    add_check(
        stat="OK" if dev_repo_path.is_dir() else "FAIL",
        check="dev_repo_checkout",
        detail=str(dev_repo_path)
        if dev_repo_path.is_dir()
        else f"missing {dev_repo_path}",
    )
    overall_success = overall_success and dev_repo_path.is_dir()

    shell_config = workspace_shell_config_resolution(shell_config_checkout)
    if not bool(shell_config["available"]):
        add_check(
            stat="WARN",
            check="shell_config_checkout",
            detail=str(shell_config["detail"]),
        )
    else:
        add_check(
            stat="OK",
            check="shell_config_checkout",
            detail=str(shell_config["resolved_path"]),
        )
        overall_success = overall_success and True

    if not docker_ok:
        next_step = (
            "install Docker or start the Docker daemon, then rerun "
            f"`ft workspace doctor {profile_name}`."
        )
    elif not image_present:
        next_step = (
            f"build the workspace image with `ft workspace build {profile_name}`."
        )
    elif container_status == "missing":
        next_step = f"start the workspace with `ft workspace up {profile_name}`."
    else:
        next_step = f"enter the workspace with `ft workspace enter {profile_name}`."

    return {
        "success": overall_success,
        "profile": profile_name,
        "target": profile.container_target,
        "checks": checks,
        "next_step": next_step,
    }


def render_workspace_doctor_report(report: dict[str, object]) -> None:
    """Render one workspace doctor report in the standard human-readable format."""
    common.console.print("[bold]workspace checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report["checks"]:
        common.emit_validation_result(
            stat=str(check["stat"]),
            check=str(check["check"]),
            detail=str(check["detail"]),
        )
    common.console.print(f"next: {report['next_step']}")


def run_workspace_doctor(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
    json_output: bool = False,
) -> bool:
    """Render a small health report for one workspace profile."""
    report = build_workspace_doctor_report(
        profile_name,
        profile,
        shell_config_checkout=shell_config_checkout,
    )
    if json_output:
        common.json_dump(report)
    else:
        render_workspace_doctor_report(report)
    return bool(report["success"])


def workspace_option_names(selection: OptionSelection) -> tuple[str, ...]:
    """Report the option selection and return the part workspaces support.

    Args:
        selection: The resolved option selection.

    Returns:
        The selected names that a workspace installs, in catalog order.
    """
    supported = tuple(name for name in selection.names if name in OPTION_MOUNTS)
    skipped = [name for name in selection.names if name not in OPTION_MOUNTS]
    common.console.print(
        f"options: {', '.join(supported) or 'none'} ({selection.source})",
        highlight=False,
    )
    if skipped:
        common.console.print(
            f"options: skipping host-only {', '.join(skipped)}", highlight=False
        )
    return supported


def up_workspace_profile(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
    options: OptionSelection | None = None,
) -> bool:
    """Start or replace one managed workspace container profile.

    Args:
        profile_name: The workspace profile name.
        profile: The workspace profile definition.
        shell_config_checkout: An optional live shell-config checkout.
        options: The option selection; resolved from the environment and the
            saved selection when ``None``.

    Returns:
        Whether the workspace started and its selected options installed.
    """
    selection = (
        options if options is not None else hosts.resolve_bootstrap_options(None)
    )
    option_names = workspace_option_names(selection)
    image_tag = workspace_image_tag(profile_name)
    container_name = workspace_container_name(profile_name)

    image_result = common.run_command(["docker", "image", "inspect", image_tag])
    if image_result.returncode != 0 and not build_workspace_profile(
        profile_name,
        profile,
        shell_config_source="github",
        shell_config_repo_url="https://github.com/GrndZero101/shell-config.git",
        shell_config_branch="main",
        shell_config_local_dir=None,
        shell_config_stage_from=None,
        no_cache=False,
    ):
        return False

    container_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if container_result.returncode == 0:
        common.console.print(f"replacing existing workspace {container_name}")
        remove_result = common.run_command(["docker", "rm", "-f", container_name])
        if remove_result.returncode != 0:
            common.console.print(
                f"[red]failed to remove existing workspace:[/red] {container_name}"
            )
            return False

    mount_plan = workspace_mount_plan(
        profile_name,
        profile,
        shell_config_checkout=shell_config_checkout,
        option_names=option_names,
    )
    browser_bridge_socket = ensure_workspace_host_browser_bridge(profile_name)
    for host_path, _ in mount_plan:
        host_path.mkdir(parents=True, exist_ok=True)
    for mount_name in profile.persisted_mounts:
        if mount_name == "gnupg":
            workspace_persisted_host_path(profile_name, mount_name).chmod(0o700)

    run_command = [
        "docker",
        "run",
        "--detach",
        "--init",
        "--name",
        container_name,
        "--hostname",
        container_name,
        "--workdir",
        profile.working_directory,
    ]
    run_command.extend(["--env", "DEV_FORTRESS_WORKSPACE=1"])
    run_command.extend(["--env", "DEV_FORTRESS_AWS_LOGIN_MODE=device-code"])
    # Record the selection in the container, where validation reads it back.
    run_command.extend(["--env", f"{OPTIONS_ENV}={','.join(option_names)}"])
    for option_name in option_names:
        for env_name, env_value in OPTION_ENV.get(option_name, {}).items():
            run_command.extend(["--env", f"{env_name}={env_value}"])

    ssh_auth_sock = os.environ.get("SSH_AUTH_SOCK")
    if ssh_auth_sock:
        ssh_auth_sock_path = Path(ssh_auth_sock)
        if ssh_auth_sock_path.exists():
            run_command.extend(
                [
                    "--volume",
                    f"{ssh_auth_sock_path}:{ssh_auth_sock_path}",
                    "--env",
                    f"SSH_AUTH_SOCK={ssh_auth_sock_path}",
                ]
            )

    if browser_bridge_socket is not None:
        host_bridge_dir = browser_bridge_socket.parent
        run_command.extend(
            [
                "--volume",
                (f"{host_bridge_dir}:{workspace_container_host_browser_bridge_dir()}"),
                "--env",
                (
                    "DEV_FORTRESS_HOST_BROWSER_SOCKET="
                    f"{workspace_container_host_browser_socket()}"
                ),
            ]
        )

    if common.host_runs_under_wsl():
        windows_system_path = workspace_wsl_windows_system_path()
        if windows_system_path.is_dir():
            run_command.extend(
                [
                    "--volume",
                    f"{windows_system_path}:{windows_system_path}:ro",
                ]
            )
            wsl_init_path = workspace_wsl_init_path()
            if wsl_init_path.is_file():
                run_command.extend(
                    [
                        "--volume",
                        f"{wsl_init_path}:{wsl_init_path}:ro",
                    ]
                )
            wsl_interop_root = workspace_wsl_interop_root()
            if wsl_interop_root.is_dir():
                run_command.extend(
                    [
                        "--volume",
                        f"{wsl_interop_root}:{wsl_interop_root}",
                    ]
                )
            for env_name in ("WSL_DISTRO_NAME", "WSL_INTEROP"):
                env_value = os.environ.get(env_name)
                if env_value:
                    run_command.extend(["--env", f"{env_name}={env_value}"])
            if browser_bridge_socket is not None or not os.environ.get("BROWSER"):
                run_command.extend(
                    [
                        "--env",
                        f"BROWSER={workspace_host_browser_open_command()}",
                    ]
                )
            if browser_bridge_socket is not None or not os.environ.get("GH_BROWSER"):
                run_command.extend(
                    [
                        "--env",
                        f"GH_BROWSER={workspace_host_browser_open_command()}",
                    ]
                )

    if browser_bridge_socket is not None:
        if not common.host_runs_under_wsl() and not os.environ.get("BROWSER"):
            run_command.extend(
                [
                    "--env",
                    f"BROWSER={workspace_host_browser_open_command()}",
                ]
            )
        if not common.host_runs_under_wsl() and not os.environ.get("GH_BROWSER"):
            run_command.extend(
                [
                    "--env",
                    f"GH_BROWSER={workspace_host_browser_open_command()}",
                ]
            )

    for env_name in ("BROWSER", "GH_BROWSER"):
        env_value = os.environ.get(env_name)
        if env_value:
            run_command.extend(["--env", f"{env_name}={env_value}"])

    for host_path, container_path in mount_plan:
        run_command.extend(
            [
                "--volume",
                f"{host_path}:{container_path}",
            ]
        )
    homebrew = CONTAINER_TARGETS[profile.container_target].homebrew
    if homebrew:
        run_command.extend(
            [
                "--volume",
                f"{workspace_brew_volume(profile_name)}:{HOMEBREW_PREFIX}",
            ]
        )

    run_command.extend([image_tag, "sleep", "infinity"])
    run_result = common.run_command(run_command)
    if run_result.returncode != 0:
        common.console.print(
            (
                run_result.stderr
                or run_result.stdout
                or f"failed to start {container_name}"
            ).strip()
        )
        return False

    common.console.print(f"started {container_name}")
    for step in START_STEPS:
        if not step.applies(homebrew=homebrew):
            continue
        if step.option is not None and step.option not in option_names:
            continue
        step_result = common.run_streaming_command(
            ["docker", "exec", container_name, step.command]
        )
        if step_result.returncode != 0:
            common.console.print(
                f"[red]{step.command} failed[/red] in {container_name}; images "
                f"built before {step.since} lack it, so rebuild or pull the image"
            )
            return False
    return True


def down_workspace_profile(profile_name: str) -> bool:
    """Stop and remove one managed workspace container profile when present."""
    container_name = workspace_container_name(profile_name)
    inspect_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if inspect_result.returncode != 0:
        common.console.print(f"workspace already absent: {container_name}")
        return True

    remove_result = common.run_command(["docker", "rm", "-f", container_name])
    if remove_result.returncode == 0:
        common.console.print(f"removed {container_name}")
        return True

    common.console.print(
        (
            remove_result.stderr
            or remove_result.stdout
            or f"failed to remove {container_name}"
        ).strip()
    )
    return False


def reset_workspace_profile(profile_name: str, *, brew: bool = False) -> bool:
    """Remove one managed workspace container profile and its tagged image.

    Args:
        profile_name: The workspace profile name.
        brew: Also remove the workspace's Homebrew volume, so the next start
            re-seeds it from the image and drops ad hoc installs.

    Returns:
        Whether everything requested was removed or already absent.
    """
    image_tag = workspace_image_tag(profile_name)
    success = down_workspace_profile(profile_name)
    if brew:
        volume = workspace_brew_volume(profile_name)
        if common.run_command(["docker", "volume", "inspect", volume]).returncode != 0:
            common.console.print(f"Homebrew volume already absent: {volume}")
        elif common.run_command(["docker", "volume", "rm", volume]).returncode == 0:
            common.console.print(f"removed Homebrew volume {volume}")
        else:
            common.console.print(
                f"[red]failed to remove Homebrew volume:[/red] {volume}"
            )
            success = False

    image_result = common.run_command(["docker", "image", "inspect", image_tag])
    if image_result.returncode != 0:
        common.console.print(f"image already absent: {image_tag}")
        return success

    remove_result = common.run_command(["docker", "image", "rm", "-f", image_tag])
    if remove_result.returncode == 0:
        common.console.print(f"removed image {image_tag}")
        return success

    common.console.print(
        (
            remove_result.stderr
            or remove_result.stdout
            or f"failed to remove image {image_tag}"
        ).strip()
    )
    return False


def exec_workspace_profile(profile_name: str, command: list[str]) -> int:
    """Run one command inside one managed workspace container profile."""
    container_name = workspace_container_name(profile_name)
    if not workspace_exists(profile_name):
        common.console.print(f"[red]workspace not found:[/red] {container_name}")
        return 1

    effective_command = (
        command
        if command
        else ["zsh", "-lc", "whoami && pwd && printenv SHELL_CONFIG_PROFILE"]
    )
    result = common.run_streaming_command(
        [
            "docker",
            "exec",
            *containers.docker_exec_terminal_flags(),
            container_name,
            *effective_command,
        ]
    )
    return result.returncode


def shell_workspace_profile(profile_name: str) -> int:
    """Open one interactive zsh login shell in one managed workspace container profile."""
    return exec_workspace_profile(profile_name, ["zsh", "-il"])


def enter_workspace_profile(
    profile_name: str,
    profile: WorkspaceProfileDefinition,
    *,
    shell_config_checkout: Path | None = None,
    options: OptionSelection | None = None,
) -> int:
    """Ensure one workspace is ready, then open an interactive shell inside it."""
    if not up_workspace_profile(
        profile_name,
        profile,
        shell_config_checkout=shell_config_checkout,
        options=options,
    ):
        return 1
    return shell_workspace_profile(profile_name)
