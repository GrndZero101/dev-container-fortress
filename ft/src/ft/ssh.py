"""Managed SSH keys, known hosts, the ssh command, and ssh config blocks."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

import typer

from ft import common
from ft.models import (
    HostTargetDefinition,
)


def managed_ssh_key_basename() -> str:
    """Return the basename used for Dev Fortress-managed SSH keypairs."""
    return "dev_fortress_ed25519"


def host_ssh_private_key_path(target: HostTargetDefinition) -> Path | None:
    """Return the expected private SSH key path for one host target."""
    if target.connection != "ssh" or target.auth_method != "ssh_key":
        return None
    return (
        common.dev_fortress_state_root()
        / "ssh"
        / target.resolved_ssh_key_name()
        / managed_ssh_key_basename()
    )


def host_ssh_public_key_path(target: HostTargetDefinition) -> Path | None:
    """Return the expected public SSH key path for one host target."""
    private_path = host_ssh_private_key_path(target)
    if private_path is None:
        return None
    return private_path.with_name(f"{private_path.name}.pub")


def default_ssh_config_path() -> Path:
    """Return the user's OpenSSH config path."""
    return Path.home() / ".ssh" / "config"


def default_dev_fortress_ssh_include_path() -> Path:
    """Return the managed Dev Fortress OpenSSH include path."""
    return Path.home() / ".ssh" / "config.d" / "dev-container-fortress"


def windows_home_from_userprofile(value: str) -> Path | None:
    """Convert a Windows USERPROFILE value into its WSL-mounted path."""
    value = value.strip()
    match = re.fullmatch(r"([A-Za-z]):[\\/](.*)", value)
    if match is None:
        return None
    drive = match.group(1).lower()
    remainder = match.group(2).replace("\\", "/")
    return Path("/mnt") / drive / remainder


def windows_userprofile_from_interop() -> str | None:
    """Return the Windows USERPROFILE through WSL interop when available."""
    commands = [
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "[Environment]::GetFolderPath('UserProfile')",
        ],
        ["cmd.exe", "/C", "echo %USERPROFILE%"],
    ]
    for command in commands:
        if shutil.which(command[0]) is None:
            continue
        try:
            result = subprocess.run(
                command, check=False, capture_output=True, text=True
            )
        except OSError:
            continue
        if result.returncode == 0:
            output = common.last_non_empty_line(result.stdout)
            if output:
                return output
    return None


def default_windows_ssh_dir() -> Path:
    """Return the likely Windows-side OpenSSH directory from WSL."""
    userprofile = os.environ.get("USERPROFILE") or windows_userprofile_from_interop()
    if userprofile:
        converted = windows_home_from_userprofile(userprofile)
        if converted is not None:
            return converted / ".ssh"
    raise typer.BadParameter(
        (
            "could not determine the Windows user profile from WSL; pass "
            "--windows-ssh-dir /mnt/c/Users/<windows-user>/.ssh"
        ),
        param_hint="--windows-ssh-dir",
    )


def windows_openssh_path(path: Path) -> str:
    """Return a Windows OpenSSH-friendly path for one WSL-mounted path."""
    parts = path.resolve().parts
    if len(parts) >= 4 and parts[0] == "/" and parts[1] == "mnt":
        drive = parts[2].upper()
        remainder = "/".join(parts[3:])
        return f"{drive}:/{remainder}"
    return path.as_posix()


def render_host_ssh_config(
    target: HostTargetDefinition,
    *,
    host_alias: str | None = None,
    identity_file: str | None = None,
    known_hosts_file: str | None = None,
) -> str:
    """Render one OpenSSH host config block for a managed host target."""
    if target.connection != "ssh":
        raise typer.BadParameter(
            f"target {target.name!r} does not use ssh transport",
            param_hint="target",
        )
    if target.host is None or target.user is None:
        raise typer.BadParameter(
            f"target {target.name!r} is missing ssh host or user",
            param_hint="target",
        )
    private_key_path = host_ssh_private_key_path(target)
    if private_key_path is None:
        raise typer.BadParameter(
            f"target {target.name!r} does not use a managed ssh key",
            param_hint="target",
        )
    known_hosts_path = host_known_hosts_path(target)
    lines = [
        "# Managed by Dev Fortress. Do not edit manually.",
        f"Host {host_alias or target.name}",
        f"  HostName {target.host}",
        f"  User {target.user}",
        f"  Port {target.port}",
        f"  IdentityFile {identity_file or str(private_key_path)}",
        "  IdentitiesOnly yes",
    ]
    if known_hosts_path is not None and uses_managed_known_hosts(target):
        lines.extend(
            [
                f"  UserKnownHostsFile {known_hosts_file or str(known_hosts_path)}",
                "  StrictHostKeyChecking yes",
            ]
        )
    return "\n".join(lines) + "\n"


def install_host_ssh_config(
    target: HostTargetDefinition,
    *,
    host_alias: str | None,
    include_path: Path,
    identity_file: str | None = None,
    known_hosts_file: str | None = None,
) -> Path:
    """Write the managed OpenSSH config include for one host target."""
    include_path.parent.mkdir(parents=True, exist_ok=True)
    include_path.write_text(
        render_host_ssh_config(
            target,
            host_alias=host_alias,
            identity_file=identity_file,
            known_hosts_file=known_hosts_file,
        ),
        encoding="utf-8",
    )
    return include_path


def ensure_ssh_config_include(
    *,
    config_path: Path,
    include_path: Path,
    include_target: str | None = None,
) -> Path:
    """Ensure the user's SSH config includes the managed Dev Fortress file."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    include_line = f"Include {include_target or str(include_path)}\n"
    if config_path.exists():
        text = config_path.read_text(encoding="utf-8")
        existing_lines = {line.strip() for line in text.splitlines()}
        if include_line.strip() in existing_lines:
            return config_path
        separator = "" if not text or text.startswith("\n") else "\n"
        text = f"{include_line}{separator}{text}"
    else:
        text = include_line
    config_path.write_text(text, encoding="utf-8")
    return config_path


def export_host_ssh_material_for_windows(
    target: HostTargetDefinition,
    *,
    windows_ssh_dir: Path,
) -> tuple[Path, Path | None]:
    """Copy managed SSH material into a Windows-side OpenSSH directory."""
    private_key_path = host_ssh_private_key_path(target)
    if private_key_path is None or not private_key_path.is_file():
        raise typer.BadParameter(
            f"missing managed ssh key for {target.name}: {private_key_path}",
            param_hint="target",
        )
    windows_target_dir = windows_ssh_dir / "dev-container-fortress" / target.name
    windows_target_dir.mkdir(parents=True, exist_ok=True)
    windows_private_key_path = windows_target_dir / private_key_path.name
    shutil.copy2(private_key_path, windows_private_key_path)
    with contextlib.suppress(PermissionError):
        windows_private_key_path.chmod(stat.S_IRUSR | stat.S_IWUSR)

    public_key_path = host_ssh_public_key_path(target)
    if public_key_path is not None and public_key_path.is_file():
        shutil.copy2(public_key_path, windows_private_key_path.with_suffix(".pub"))

    known_hosts_path = host_known_hosts_path(target)
    windows_known_hosts_path = None
    if known_hosts_path is not None:
        windows_known_hosts_path = (
            windows_ssh_dir / "dev-container-fortress" / "known_hosts" / target.name
        )
        windows_known_hosts_path.parent.mkdir(parents=True, exist_ok=True)
        if known_hosts_path.is_file():
            shutil.copy2(known_hosts_path, windows_known_hosts_path)
        elif not windows_known_hosts_path.exists():
            windows_known_hosts_path.write_text("", encoding="utf-8")
    return windows_private_key_path, windows_known_hosts_path


def host_known_hosts_path(target: HostTargetDefinition) -> Path | None:
    """Return the managed known-hosts path for one SSH host target."""
    if target.connection != "ssh":
        return None
    return common.dev_fortress_state_root() / "known_hosts" / target.name


def uses_managed_known_hosts(target: HostTargetDefinition) -> bool:
    """Return whether the target should use the Dev Fortress managed known-hosts file."""
    return target.kind in {"docker", "cloud"}


def refresh_managed_known_host(target: HostTargetDefinition) -> Path | None:
    """Refresh the managed known-hosts entry for one disposable SSH target."""
    known_hosts_path = host_known_hosts_path(target)
    if known_hosts_path is None:
        return None
    if not uses_managed_known_hosts(target):
        return known_hosts_path
    if shutil.which("ssh-keyscan") is None:
        common.console.print("ssh-keyscan not found in PATH")
        raise typer.Exit(code=1)

    known_hosts_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(PermissionError):
        known_hosts_path.parent.chmod(0o700)

    result = common.run_command(
        [
            "ssh-keyscan",
            "-p",
            str(target.port),
            str(target.host),
        ]
    )
    if result.returncode != 0 or not (result.stdout or "").strip():
        detail = (
            common.last_non_empty_line(result.stderr or result.stdout)
            or "ssh-keyscan failed"
        )
        common.console.print(detail)
        raise typer.Exit(code=1)

    known_hosts_path.write_text(result.stdout, encoding="utf-8")
    return known_hosts_path


def host_ansible_ssh_common_args(target: HostTargetDefinition) -> str | None:
    """Return extra Ansible SSH args for ephemeral or disposable targets."""
    known_hosts_path = host_known_hosts_path(target)
    if target.connection != "ssh" or known_hosts_path is None:
        return None
    if uses_managed_known_hosts(target):
        return f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={known_hosts_path}"
    return None


def host_ssh_command(target: HostTargetDefinition) -> list[str]:
    """Return the interactive SSH command for one configured SSH host target."""
    if target.connection != "ssh":
        raise typer.BadParameter(
            f"target {target.name!r} does not use ssh transport",
            param_hint="target",
        )
    if shutil.which("ssh") is None:
        common.console.print("ssh not found in PATH")
        raise typer.Exit(code=1)

    private_key_path = host_ssh_private_key_path(target)
    if target.auth_method == "ssh_key" and (
        private_key_path is None or not private_key_path.is_file()
    ):
        common.console.print(
            f"missing managed ssh key for {target.name}: {private_key_path}"
        )
        common.console.print(
            "Run `ft host ssh-key <target>` or rerun with a workflow that "
            "ensures managed keys first."
        )
        raise typer.Exit(code=1)

    known_hosts_path = refresh_managed_known_host(target)

    command = ["ssh", "-p", str(target.port)]
    if target.auth_method == "ssh_key" and private_key_path is not None:
        command.extend(["-i", str(private_key_path)])
    if known_hosts_path is not None and uses_managed_known_hosts(target):
        command.extend(
            [
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"UserKnownHostsFile={known_hosts_path}",
            ]
        )
    command.append(f"{target.user}@{target.host}")
    return command


def host_ssh_base_command(target: HostTargetDefinition) -> list[str]:
    """Return an SSH command without the remote login argument."""
    command = host_ssh_command(target)
    return command[:-1]


def wait_for_target_ssh_service(
    target: HostTargetDefinition,
    *,
    attempts: int = 10,
    delay_seconds: float = 1.0,
) -> bool:
    """Wait for one SSH target to start accepting keyscan connections."""
    if shutil.which("ssh-keyscan") is None:
        return True

    for attempt in range(attempts):
        result = common.run_command(
            [
                "ssh-keyscan",
                "-T",
                "2",
                "-p",
                str(target.port),
                str(target.host),
            ]
        )
        if result.returncode == 0 and (result.stdout or "").strip():
            return True
        if attempt < attempts - 1:
            time.sleep(delay_seconds)
    return False


def ensure_managed_host_ssh_key(target: HostTargetDefinition) -> tuple[bool, Path]:
    """Ensure the expected managed SSH key exists for one SSH host target."""
    key_path = host_ssh_private_key_path(target)
    if key_path is None:
        raise typer.BadParameter(
            f"target {target.name!r} does not use a managed ssh key",
            param_hint="target",
        )
    if key_path.exists():
        return False, key_path

    key_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(PermissionError):
        key_path.parent.chmod(0o700)

    result = common.run_command(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key_path)]
    )
    if result.returncode != 0:
        detail = (
            common.last_non_empty_line(result.stderr or result.stdout)
            or "ssh-keygen failed"
        )
        common.console.print(detail)
        raise typer.Exit(code=1)
    return True, key_path


def enroll_managed_host_ssh_key(target: HostTargetDefinition) -> Path:
    """Enroll one managed public key into the target authorized_keys file."""
    private_key_path = host_ssh_private_key_path(target)
    public_key_path = host_ssh_public_key_path(target)
    if private_key_path is None or public_key_path is None:
        raise typer.BadParameter(
            f"target {target.name!r} does not use a managed ssh key",
            param_hint="target",
        )
    if shutil.which("ssh") is None:
        common.console.print("ssh not found in PATH")
        raise typer.Exit(code=1)

    ensure_managed_host_ssh_key(target)
    known_hosts_path = refresh_managed_known_host(target)
    public_key_text = public_key_path.read_text(encoding="utf-8").strip()
    remote_command = (
        "umask 077 && mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && "
        "chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys && "
        "IFS= read -r key_line && "
        '(grep -qxF "$key_line" ~/.ssh/authorized_keys || '
        "printf '%s\\n' \"$key_line\" >> ~/.ssh/authorized_keys)"
    )
    command = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-i",
        str(private_key_path),
        "-p",
        str(target.port),
        f"{target.user}@{target.host}",
        "sh",
        "-lc",
        remote_command,
    ]
    if known_hosts_path is not None:
        command[5:5] = [
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={known_hosts_path}",
        ]
    result = common.run_command_with_input(command, f"{public_key_text}\n")
    if result.returncode != 0:
        detail = (
            common.last_non_empty_line(result.stderr or result.stdout)
            or "ssh public key enrollment failed"
        )
        common.console.print(detail)
        raise typer.Exit(code=1)
    return public_key_path
