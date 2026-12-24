"""Process, path, prompt, and output helpers that every area uses."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from rich.console import Console

console = Console()


# Identity output echoes user-supplied values, so it skips Rich's auto-highlighting.
identity_console = Console(highlight=False)


DEFAULT_DEV_CONTAINER_FORTRESS_REPO_URL = (
    "https://github.com/GrndZero101/dev-container-fortress.git"
)


DEFAULT_SHELL_CONFIG_REPO_URL = "https://github.com/GrndZero101/shell-config.git"


def is_writable_directory(path: Path) -> bool:
    """Return whether the directory exists or can be created by the current user."""
    if path.exists():
        return os.access(path, os.W_OK)
    return os.access(path.parent, os.W_OK)


def repo_root() -> Path:
    """Return the repository root that contains the ft package directory."""
    return Path(__file__).resolve().parents[3]


def dev_fortress_state_root() -> Path:
    """Return the XDG-aligned Dev Fortress state root."""
    xdg_state_home = Path(
        os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")
    )
    return xdg_state_home / "dev-container-fortress"


def host_proc_version_text() -> str:
    """Return the host kernel version text when readable."""
    try:
        return Path("/proc/version").read_text(encoding="utf-8")
    except OSError:
        return ""


def host_runs_under_wsl() -> bool:
    """Return whether the current host runtime appears to be WSL-backed."""
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    return "microsoft" in host_proc_version_text().lower()


def toml_quote(value: str) -> str:
    """Return one TOML-safe quoted string."""
    return json.dumps(value)


def toml_inline_list(values: list[str]) -> str:
    """Render one simple TOML inline string list."""
    return "[" + ", ".join(toml_quote(value) for value in values) + "]"


def interactive_terminal() -> bool:
    """Return whether stdin and stdout are both attached to a terminal."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def remote_shell_quote(path: str) -> str:
    """Quote one remote shell path while preserving a leading ``~/``."""
    if path.startswith("~/"):
        return "~/" + shlex.quote(path[2:])
    return shlex.quote(path)


def yaml_scalar(value: object) -> str:
    """Render one YAML-safe scalar for simple inventory output."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value))


def yaml_lines(value: object, *, indent: int = 0) -> list[str]:
    """Render a small YAML subset for dict and list inventory structures."""
    prefix = " " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, nested_value in value.items():
            if isinstance(nested_value, (dict, list)):
                lines.append(f"{prefix}{key}:")
                lines.extend(yaml_lines(nested_value, indent=indent + 2))
            else:
                lines.append(f"{prefix}{key}: {yaml_scalar(nested_value)}")
        return lines
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{prefix}-")
                lines.extend(yaml_lines(item, indent=indent + 2))
            else:
                lines.append(f"{prefix}- {yaml_scalar(item)}")
        return lines
    return [f"{prefix}{yaml_scalar(value)}"]


def yaml_dump(value: object) -> str:
    """Render one small YAML document string."""
    return "\n".join(yaml_lines(value)) + "\n"


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one external command and capture text output."""
    return subprocess.run(command, check=False, capture_output=True, text=True)


def run_command_with_input(
    command: list[str], input_text: str
) -> subprocess.CompletedProcess[str]:
    """Run one external command with stdin text and capture output."""
    return subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        input=input_text,
    )


def run_streaming_command(
    command: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run one external command while inheriting the current terminal streams."""
    return subprocess.run(command, check=False, text=True, env=env)


def last_non_empty_line(output: str) -> str:
    """Return the last non-empty text line from command output."""
    for line in reversed(output.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def emit_validation_result(
    *,
    stat: str,
    check: str,
    detail: str,
) -> None:
    """Print one validation result row."""
    console.print(f"{stat:<4} {check:<24} {detail}")


def json_dump(payload: dict[str, object]) -> None:
    """Render one JSON payload with stable formatting."""
    console.print_json(json.dumps(payload, sort_keys=True))


def docker_available() -> tuple[bool, str]:
    """Return whether Docker is callable plus a short status detail."""
    result = run_command(["docker", "version", "--format", "{{.Server.Version}}"])
    if result.returncode == 0:
        return True, last_non_empty_line(result.stdout) or "available"

    detail = last_non_empty_line(result.stderr or result.stdout) or "docker unavailable"
    return False, detail


def stdin_is_interactive() -> bool:
    """Return whether stdin is a terminal that can answer prompts."""
    return sys.stdin.isatty()
