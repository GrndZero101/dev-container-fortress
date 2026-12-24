"""Tests for macOS host mode: the installer path and the host playbook."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from ft.tool_pool import load_tool_pool_manifest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAYBOOK = REPO_ROOT / "ansible" / "playbooks" / "host.yml"
MACOS_ROLES = {"dev_fortress_docker_macos", "dev_fortress_homebrew_macos"}
LINUX_ROLES = {
    "dev_fortress_ubuntu_base_packages",
    "dev_fortress_alpine_base_packages",
    "dev_fortress_arch_base_packages",
    "dev_fortress_docker",
    "dev_fortress_linuxbrew",
}


def _stub(directory: Path, name: str, body: str) -> None:
    """Write an executable sh stub that logs its call to ``$STUB_LOG``.

    Args:
        directory: The directory to write to.
        name: The command name.
        body: Shell commands that run after the log line.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        f'#!/bin/sh\necho "{name} $*" >>"$STUB_LOG"\n{body}\n', encoding="utf-8"
    )
    path.chmod(0o755)


def _run_installer(
    tmp_path: Path,
    *args: str,
    clt: bool = True,
    brew: bool = True,
    shell: str = "/bin/zsh",
    uid: str = "501",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run install.sh on a pretend Mac.

    Args:
        tmp_path: Scratch directory.
        *args: Installer arguments.
        clt: Whether the Command Line Tools are installed at the start.
        brew: Whether Homebrew is installed at the start.
        shell: The user's login shell.
        uid: The user ID that `id -u` reports.

    Returns:
        The finished process and the logged stub calls.
    """
    stubs, prefix, marker = tmp_path / "stubs", tmp_path / "brew", tmp_path / "clt"
    log = tmp_path / "calls.log"
    log.touch()
    if clt:
        marker.touch()
    if brew:
        _stub(prefix / "bin", "brew", "")
    _stub(stubs, "uname", 'case "$1" in -m) echo arm64 ;; *) echo Darwin ;; esac')
    _stub(stubs, "id", f'case "$1" in -u) echo {uid} ;; *) echo tester ;; esac')
    _stub(stubs, "xcode-select", f'test -e "{marker}"')
    _stub(stubs, "dscl", f'echo "UserShell: {shell}"')
    _stub(stubs, "sudo", "")
    _stub(stubs, "git", '[ "$1" = clone ] && mkdir -p "$3/.git"; exit 0')
    _stub(stubs, "zsh", "")
    _stub(
        stubs,
        "uv",
        'case "$*" in *"ft identity") '
        'echo "login=$DEV_CONTAINER_FORTRESS_FORGE_LOGIN PATH=$PATH" >>"$STUB_LOG" ;; esac',
    )
    # The pretend Homebrew installer adds both, as the real one does.
    installer = (
        f'touch "{marker}"; mkdir -p "{prefix}/bin"; '
        f'printf "#!/bin/sh\\n" >"{prefix}/bin/brew"; chmod +x "{prefix}/bin/brew"; '
        'echo "homebrew-installer NONINTERACTIVE=$NONINTERACTIVE" >>"$STUB_LOG"'
    )
    (tmp_path / "installer").write_text(installer, encoding="utf-8")
    _stub(
        stubs,
        "curl",
        f'while [ "$1" != -o ]; do shift; done; cp "{tmp_path}/installer" "$2"',
    )
    result = subprocess.run(
        ["/bin/sh", str(REPO_ROOT / "install.sh"), *args],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "HOMEBREW_PREFIX": str(prefix),
            "DEV_CONTAINER_FORTRESS_DIR": str(tmp_path / "checkout"),
            "STUB_LOG": str(log),
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    ("clt", "brew"), [(False, False), (True, False), (False, True)]
)
def test_macos_host_mode_installs_missing_prerequisites(
    tmp_path: Path, clt: bool, brew: bool
) -> None:
    """Homebrew's installer runs unattended, before the clone and bootstrap."""
    result, calls = _run_installer(tmp_path, "--mode", "host", clt=clt, brew=brew)
    assert result.returncode == 0, result.stderr
    installer = calls.index("homebrew-installer NONINTERACTIVE=1")
    clone = next(i for i, call in enumerate(calls) if call.startswith("git clone"))
    bootstrap = calls.index("uv run ft host bootstrap localhost --mode host")
    assert installer < clone < bootstrap
    assert any(call.startswith("sudo ") for call in calls[:installer])


def test_macos_host_mode_changes_nothing_native_on_a_ready_mac(tmp_path: Path) -> None:
    """With both prerequisites and zsh, no download and no password."""
    result, calls = _run_installer(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "uv run ft host bootstrap localhost --mode host" in calls
    assert not [call for call in calls if call.startswith(("curl", "sudo"))]


def test_macos_host_mode_asks_for_sudo_to_change_the_login_shell(
    tmp_path: Path,
) -> None:
    """A bash login shell is the one other change that needs root."""
    result, calls = _run_installer(tmp_path, shell="/bin/bash")
    assert result.returncode == 0, result.stderr
    assert any(call.startswith("sudo ") for call in calls)


@pytest.mark.parametrize(
    ("args", "uid", "message"),
    [
        (("--mode", "workspace"), "501", "workspace mode does not support macOS"),
        (("--mode", "host"), "0", "as your normal user"),
    ],
)
def test_macos_host_refusals_come_before_any_change(
    tmp_path: Path, args: tuple[str, ...], uid: str, message: str
) -> None:
    """Unsupported runs stop before they download or clone anything."""
    result, calls = _run_installer(tmp_path, *args, uid=uid, brew=False)
    assert result.returncode == 1
    assert message in result.stderr
    assert not [call for call in calls if call.startswith(("curl", "git", "sudo"))]


def test_macos_host_roles_are_selected_by_condition() -> None:
    """Every platform-specific role carries a condition on the OS family."""
    roles = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["roles"]
    conditions = {role["role"]: str(role.get("when", "")) for role in roles}
    for role in MACOS_ROLES:
        assert "ansible_facts['os_family'] == 'Darwin'" in conditions[role]
    for role in LINUX_ROLES:
        assert "ansible_facts['os_family']" in conditions[role], role


def test_macos_host_formulae_match_the_tool_pool() -> None:
    """The playbook's macOS overlay follows the canonical tool pool."""
    play_vars = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]["vars"]
    pool = load_tool_pool_manifest(REPO_ROOT / "ft" / "tools" / "tool-pool.toml")
    assert (
        play_vars["dev_container_fortress_homebrew_macos_packages"]
        == pool.homebrew.macos.formulae
    )


# A pretend Homebrew: `install` records formulae and creates the two commands
# the Docker role calls, so nothing is installed on the developer's Mac.
FAKE_BREW = """
state="{state}"; mkdir -p "$state"
cmd=$1; shift
case "$cmd" in
  info)
    printf '{{"casks": [], "formulae": ['; sep=
    for name in "$@"; do
      case "$name" in -*) continue ;; esac
      installed='[]'; [ -e "$state/$name" ] && installed='[{{"version": "1"}}]'
      printf '%s{{"name": "%s", "full_name": "%s", "tap": "homebrew/core", "aliases": [], "oldnames": [], "installed": %s, "outdated": false}}' "$sep" "$name" "$name" "$installed"
      sep=,
    done
    printf ']}}'
    ;;
  install)
    for name in "$@"; do case "$name" in -*) ;; *) touch "$state/$name" ;; esac; done
    ;;
esac
"""


@pytest.mark.skipif(platform.system() != "Darwin", reason="needs macOS facts")
@pytest.mark.skipif(shutil.which("zsh") is None, reason="the roles run zsh")
@pytest.mark.parametrize("runtime_app", [False, True])
def test_macos_host_playbook_converges(tmp_path: Path, runtime_app: bool) -> None:
    """The real playbook converges a scratch home, then changes nothing.

    A Mac without a runtime gets Colima; one with a runtime app keeps it.
    """
    home, prefix, origin = tmp_path / "home", tmp_path / "brew", tmp_path / "origin"
    home.mkdir()
    log = tmp_path / "calls.log"
    log.touch()
    _stub(prefix / "bin", "brew", FAKE_BREW.format(state=tmp_path / "formulae"))
    running = tmp_path / "running"
    _stub(prefix / "bin", "docker", f'test -e "{running}"')
    _stub(prefix / "bin", "colima", f'touch "{running}"')
    for plugin in ("docker-buildx", "docker-compose"):
        _stub(prefix / "lib" / "docker" / "cli-plugins", plugin, "")
    app = tmp_path / "Docker.app"
    if runtime_app:
        app.mkdir()

    (origin / "scripts").mkdir(parents=True)
    (origin / "scripts" / "csm").write_text("print -r -- ok\n", encoding="utf-8")
    (origin / "scripts" / "csm").chmod(0o755)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run([*git, *args], cwd=origin, check=True)

    settings = {
        "dev_fortress_target_kind": "workstation",
        "dev_fortress_target_tags": [],
        "dev_container_fortress_homebrew_prefix": str(prefix),
        "dev_container_fortress_docker_macos_apps": [str(app)],
        "dev_container_fortress_shell_config_repo": str(origin),
        "dev_container_fortress_neovim_kickstart_repo": str(origin),
        "dev_container_fortress_neovim_kickstart_branch": "main",
    }

    def converge() -> str:
        """Run the playbook and return Ansible's output."""
        result = subprocess.run(
            [
                *("ansible-playbook", "-i", "localhost,", "-c", "local"),
                *("-e", json.dumps(settings), str(PLAYBOOK)),
            ],
            env={
                "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
                "HOME": str(home),
                "LANG": "en_US.UTF-8",
                "STUB_LOG": str(log),
                "ANSIBLE_ROLES_PATH": str(REPO_ROOT / "ansible" / "roles"),
                # As install.sh sets it; an existing zsh user needs no root.
                "DEV_CONTAINER_FORTRESS_MANAGE_LOGIN_SHELL": "1",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    first = converge()
    calls = log.read_text(encoding="utf-8")
    pool = load_tool_pool_manifest(REPO_ROOT / "ft" / "tools" / "tool-pool.toml")
    installed = {path.name for path in (tmp_path / "formulae").iterdir()}
    assert set(pool.homebrew.host_formulae_for("macos")) <= installed
    assert ("colima start --cpus" in calls) is not runtime_app
    assert ("colima" in installed) is not runtime_app
    assert (home / ".docker" / "cli-plugins" / "docker-buildx").is_symlink() is (
        not runtime_app
    )
    assert ("is installed but its Docker engine" in first) is runtime_app
    assert "changed=0 " in converge()
