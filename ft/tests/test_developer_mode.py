"""Tests for developer mode: a shell-config clone the user owns."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from ft.cli import _workspace_default_shell_config_checkout
from ft.options import DEVELOPER_MODE_OPTION, parse_option_names

from ft import common, hosts

REPO_ROOT = Path(__file__).resolve().parents[2]
DIR_VAR = "dev_container_fortress_shell_config_developer_dir"
PLAYBOOK = REPO_ROOT / "ansible" / "playbooks" / "host.yml"


def _git(cwd: Path, *args: str) -> str:
    """Run git with a test identity and return its output.

    Args:
        cwd: The directory to run in.
        *args: The git arguments.

    Returns:
        Standard output, stripped.
    """
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    result = subprocess.run(
        ["git", *identity, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def test_developer_mode_passes_the_sibling_clone_to_ansible() -> None:
    """Ansible gets the clone path only when the option is selected."""
    assert parse_option_names(DEVELOPER_MODE_OPTION) == (DEVELOPER_MODE_OPTION,)
    assert DIR_VAR not in hosts.host_option_vars(())
    variables = hosts.host_option_vars((DEVELOPER_MODE_OPTION,))
    assert variables[DIR_VAR] == str(common.repo_root().parent / "shell-config")


def test_developer_mode_uses_the_clone_that_workspaces_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The login shell and `ft workspace` share one clone."""
    (tmp_path / "fortress").mkdir()
    (tmp_path / "shell-config").mkdir()
    monkeypatch.setattr("ft.common.repo_root", lambda: tmp_path / "fortress")
    checkout = _workspace_default_shell_config_checkout()
    assert hosts.host_option_vars((DEVELOPER_MODE_OPTION,))[DIR_VAR] == str(checkout)


@pytest.mark.skipif(shutil.which("zsh") is None, reason="the role runs csm with zsh")
@pytest.mark.parametrize(
    ("developer", "connection", "owned"),
    [(True, "local", True), (False, "local", False), (True, "ssh", False)],
)
def test_developer_mode_role_leaves_the_clone_alone(
    tmp_path: Path, developer: bool, connection: str, owned: bool
) -> None:
    """The real role clones once, then keeps a branch and uncommitted edits.

    Without developer mode, or for another machine, the managed checkout is
    used and the developer's path is never created.
    """
    origin = tmp_path / "origin"
    (origin / "scripts").mkdir(parents=True)
    csm = origin / "scripts" / "csm"
    csm.write_text("print -r -- ok\n", encoding="utf-8")
    csm.chmod(0o755)
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "one")

    clone = tmp_path / "shell-config"
    home = tmp_path / "home"
    home.mkdir()
    # The real play's variables with one role; connection stays local so that
    # only the variable's own rule for other machines is under test.
    play_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    play = {
        "hosts": "localhost",
        "gather_facts": True,
        "vars": {
            **play_vars,
            "dev_container_fortress_shell_config_repo": str(origin),
            "dev_container_fortress_shell_config_developer": developer,
            DIR_VAR: str(clone),
        },
        "roles": ["dev_fortress_shell_config_bootstrap"],
    }
    if connection != "local":
        effective = "dev_container_fortress_shell_config_developer_effective"
        rule = play["vars"][effective]
        assert "ansible_connection" in rule
        play["vars"][effective] = rule.replace("ansible_connection", "test_connection")
        play["vars"]["test_connection"] = connection
    playbook = tmp_path / "play.yml"
    playbook.write_text(json.dumps([play]), encoding="utf-8")

    def converge() -> None:
        """Run the role and fail with Ansible's output."""
        environment = {
            "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
            "HOME": str(home),
            "LANG": "C.UTF-8",
            "ANSIBLE_ROLES_PATH": str(REPO_ROOT / "ansible" / "roles"),
        }
        command = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(playbook)]
        result = subprocess.run(
            command, env=environment, capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stdout + result.stderr

    converge()
    managed = home / ".config" / "shell-config"
    assert clone.is_dir() is owned
    assert managed.is_dir() is not owned
    if not owned:
        return

    _git(clone, "switch", "-q", "-c", "feat/mine")
    (clone / "scripts" / "csm").write_text("print -r -- mine\n", encoding="utf-8")
    (origin / "new").write_text("upstream\n", encoding="utf-8")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "two")
    converge()
    assert _git(clone, "branch", "--show-current") == "feat/mine"
    assert (clone / "scripts" / "csm").read_text() == "print -r -- mine\n"
    assert not (clone / "new").exists()
