"""Tests for the workbench Claude Code policy: bypass mode and the deny list."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMON = REPO_ROOT / "containers" / "common"
POLICY_DIR = COMMON / "claude-policy"
HOOK = POLICY_DIR / "deny_list_hook.py"
IMAGE_POLICY_DIR = "/usr/local/share/dev-fortress/claude-policy"
RULES = json.loads((POLICY_DIR / "deny-list.json").read_text(encoding="utf-8"))["rules"]


def _run_hook(payload: str, hook: Path = HOOK) -> subprocess.CompletedProcess[str]:
    """Run the hook as Claude Code does, with the call on stdin.

    Args:
        payload: The raw stdin text.
        hook: The hook script.

    Returns:
        The finished process.
    """
    return subprocess.run(
        [sys.executable, "-I", str(hook)],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )


def _call(command: str, cwd: str = "/workspaces/wb") -> str:
    """Return a PreToolUse payload for one Bash command.

    Args:
        command: The shell command.
        cwd: The session's working directory.

    Returns:
        The JSON text.
    """
    return json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "permission_mode": "bypassPermissions",
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    )


@pytest.mark.parametrize("rule", RULES, ids=lambda rule: rule["name"])
def test_deny_list_rule_matches_its_own_examples(rule: dict[str, object]) -> None:
    """Every rule blocks its blocked examples, by name, and no allowed one."""
    assert rule["blocked"] and rule["allowed"]
    for command in rule["blocked"]:
        result = _run_hook(_call(command))
        assert result.returncode == 2, f"not blocked: {command}"
        assert rule["name"] in result.stderr, f"{command}: {result.stderr}"
    for command in rule["allowed"]:
        result = _run_hook(_call(command))
        assert result.returncode == 0, f"blocked: {command}: {result.stderr}"


@pytest.mark.parametrize(
    ("command", "code"),
    [
        ("echo ok\ngit push --force origin main", 2),
        ("# don't worry\ngit push --force origin main", 2),
        ("git push \\\n  --force origin main", 2),
        ("true || /usr/bin/git push --force origin main", 2),
        ("cat <<EOF\nit's fine\nEOF\ngit push --force origin main", 2),
        ("eval 'git push --force origin main'", 2),
        ("ls -la && uv run pytest -q", 0),
        ("", 0),
    ],
)
def test_deny_list_reads_shell_structure(command: str, code: int) -> None:
    """Lines, comments, continuations, paths, and heredocs are all judged."""
    result = _run_hook(_call(command))
    assert result.returncode == code, result.stderr


def test_deny_list_allows_destroy_from_the_fleet_directory() -> None:
    """The session's own directory counts, not only a cd in the command."""
    fleet = "/workspaces/wb/repos/dev-container-fortress/infra/aws-test-fleet"
    assert _run_hook(_call("terraform destroy", cwd=fleet)).returncode == 0
    assert _run_hook(_call("cd .. && terraform destroy", cwd=fleet)).returncode == 2


def test_deny_list_hook_blocks_when_it_cannot_judge(tmp_path: Path) -> None:
    """Bad input or a missing list blocks, because other exit codes allow."""
    assert _run_hook("not json").returncode == 2
    orphan = tmp_path / "hook.py"
    orphan.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    assert _run_hook(_call("ls"), hook=orphan).returncode == 2


def test_deny_list_policy_bypasses_prompts_and_runs_the_hook() -> None:
    """The managed settings set bypass mode and point at the shipped hook."""
    text = (POLICY_DIR / "managed-settings.json").read_text(encoding="utf-8")
    settings = json.loads(text)
    assert settings["permissions"]["defaultMode"] == "bypassPermissions"
    assert settings["skipDangerousModePermissionPrompt"] is True
    entry = settings["hooks"]["PreToolUse"][0]
    assert re.fullmatch(entry["matcher"], "Bash")
    command = entry["hooks"][0]["command"]
    assert f"{IMAGE_POLICY_DIR}/{HOOK.name}" in command
    # Not a bare python3, which could be the one Homebrew installs.
    assert command.startswith('"$HOME/.local/bin/python3" -I ')
    dockerfile = (REPO_ROOT / "containers/ubuntu/Dockerfile").read_text("utf-8")
    assert f"containers/common/claude-policy {IMAGE_POLICY_DIR}" in dockerfile


def test_deny_list_policy_step_installs_the_managed_settings(tmp_path: Path) -> None:
    """The start step copies the policy, and a second run is harmless."""
    sudo = tmp_path / "bin" / "sudo"
    sudo.parent.mkdir()
    sudo.write_text('#!/bin/sh\nexec "$@"\n', encoding="utf-8")
    sudo.chmod(0o755)
    target = tmp_path / "managed-settings.d"
    for _ in range(2):
        subprocess.run(
            ["sh", str(COMMON / "claude-policy.sh")],
            env={
                "PATH": f"{sudo.parent}:{os.environ['PATH']}",
                "DEV_FORTRESS_CLAUDE_POLICY_DIR": str(POLICY_DIR),
                "DEV_FORTRESS_CLAUDE_MANAGED_DIR": str(target),
            },
            check=True,
        )
    installed = target / "50-dev-fortress.json"
    assert installed.read_text() == (POLICY_DIR / "managed-settings.json").read_text()
