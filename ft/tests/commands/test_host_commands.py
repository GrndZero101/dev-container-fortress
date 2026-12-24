"""Tests for the ft host commands."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
import typer
from command_helpers import runner, write_host_config
from ft.cli import app
from ft.models import (
    HostTargetManifest,
)

from ft import hosts, ssh


def test_host_group_uses_help_when_no_args_are_passed() -> None:
    """Host subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["host"])

    assert result.exit_code == 0
    assert (
        "Model, inspect, and render SSH-oriented Dev Fortress host targets"
        in result.stdout
    )
    assert "list" in result.stdout
    assert "show" in result.stdout
    assert "inventory" in result.stdout
    assert "ssh-key-path" in result.stdout
    assert "ssh-config" in result.stdout
    assert "ssh-key" in result.stdout
    assert "ssh-key-enroll" in result.stdout
    assert "ssh" in result.stdout
    assert "secrets" in result.stdout
    assert "doctor" in result.stdout
    assert "validate" in result.stdout
    assert "bootstrap" in result.stdout


def test_host_secrets_group_uses_help_when_no_args_are_passed() -> None:
    """Host secrets subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["host", "secrets"])

    assert result.exit_code == 0
    assert "Validate host-side GPG and pass readiness" in result.stdout
    assert "validate" in result.stdout


def test_host_target_resolution_supports_all_and_wildcards() -> None:
    """Host target selectors should support exact, all, and wildcard input."""
    manifest = HostTargetManifest.model_validate(
        {
            "targets": [
                {
                    "name": "localhost",
                    "kind": "workstation",
                    "connection": "local",
                    "auth_method": "local",
                },
                {
                    "name": "dev-fortress-ubuntu",
                    "kind": "docker",
                    "connection": "ssh",
                    "host": "127.0.0.1",
                    "user": "vscode",
                },
            ]
        }
    )

    assert [target.name for target in hosts.resolve_host_targets("all", manifest)] == [
        "localhost",
        "dev-fortress-ubuntu",
    ]
    assert [
        target.name for target in hosts.resolve_host_targets("local*", manifest)
    ] == [
        "localhost",
    ]
    assert [
        target.name for target in hosts.resolve_host_targets("dev-*", manifest)
    ] == [
        "dev-fortress-ubuntu",
    ]


def test_host_list_supports_json_output(tmp_path: Path) -> None:
    """Host list should render structured JSON for configured targets."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(
        app, ["host", "list", "--json", "--config", str(config_path)]
    )

    assert result.exit_code == 0
    assert '"targets"' in result.stdout
    assert '"localhost"' in result.stdout
    assert '"dev-fortress-ubuntu"' in result.stdout


def test_host_list_defaults_to_layered_example_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host commands should fall back to the example manifest when no user config exists."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    result = runner.invoke(app, ["host", "list", "--json"])

    assert result.exit_code == 0
    assert '"dev-fortress-ubuntu"' in result.stdout
    assert '"dev-fortress-alpine"' in result.stdout


def test_host_list_merges_user_targets_with_example_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Default host loading should merge built-in example targets with user targets."""
    user_config_dir = tmp_path / "config" / "dev-container-fortress"
    user_config_dir.mkdir(parents=True, exist_ok=True)
    (user_config_dir / "hosts.toml").write_text(
        """[[targets]]
name = "dev-fortress-ec2-dev"
kind = "cloud"
connection = "ssh"
host = "ec2.example.internal"
user = "ubuntu"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-ec2-dev"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["ssh", "ubuntu", "cloud", "disposable"]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    result = runner.invoke(app, ["host", "list", "--json"])

    assert result.exit_code == 0
    assert '"dev-fortress-ubuntu"' in result.stdout
    assert '"dev-fortress-alpine"' in result.stdout
    assert '"dev-fortress-ec2-dev"' in result.stdout


def test_host_show_renders_one_target(tmp_path: Path) -> None:
    """Host show should render detail for exactly one resolved target."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(
        app, ["host", "show", "dev-fortress-ubuntu", "--config", str(config_path)]
    )

    assert result.exit_code == 0
    assert "dev-fortress-ubuntu host target" in result.stdout
    assert "ssh_private_key" in result.stdout


def test_host_ssh_runs_a_remote_command(tmp_path: Path, monkeypatch: object) -> None:
    """Arguments after -- run on the target as one quoted command line."""
    config_path = write_host_config(tmp_path)
    calls: list[list[str]] = []
    monkeypatch.setattr(
        "ft.ssh.host_ssh_command", lambda target: ["ssh", f"{target.user}@host"]
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready", lambda target: True
    )
    monkeypatch.setattr(
        "ft.common.run_streaming_command",
        lambda command, env=None: (
            calls.append(command)
            or subprocess.CompletedProcess(command, 7, stdout="", stderr="")
        ),
    )

    result = runner.invoke(
        app,
        [
            "host",
            "ssh",
            "dev-fortress-ubuntu",
            "--config",
            str(config_path),
            "--",
            "echo",
            "two words",
        ],
    )

    assert result.exit_code == 7
    assert calls == [["ssh", "vscode@host", "echo 'two words'"]]


def test_host_inventory_renders_yaml(tmp_path: Path) -> None:
    """Host inventory should render a minimal YAML inventory by default."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(app, ["host", "inventory", "--config", str(config_path)])

    assert result.exit_code == 0
    assert "all:" in result.stdout
    assert "dev_fortress:" in result.stdout
    assert 'ansible_connection: "ssh"' in result.stdout
    assert 'ansible_python_interpreter: "/usr/bin/python3"' in result.stdout
    assert (
        'ansible_ssh_common_args: "-o StrictHostKeyChecking=yes -o UserKnownHostsFile='
        in result.stdout
    )


def test_host_inventory_keeps_local_workers_on_the_terminal(tmp_path: Path) -> None:
    """Local targets should disable worker session isolation, SSH targets not."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(
        app, ["host", "inventory", "--config", str(config_path), "--json"]
    )

    assert result.exit_code == 0
    hosts = json.loads(result.stdout)["all"]["children"]["dev_fortress"]["hosts"]
    assert hosts["localhost"]["ansible_worker_session_isolation"] is False
    assert "ansible_worker_session_isolation" not in hosts["dev-fortress-ubuntu"]


def test_host_inventory_runs_local_modules_on_the_controller_python(
    tmp_path: Path,
) -> None:
    """Local targets should default to the controller's uv-managed Python."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(
        app, ["host", "inventory", "--config", str(config_path), "--json"]
    )

    assert result.exit_code == 0
    hosts = json.loads(result.stdout)["all"]["children"]["dev_fortress"]["hosts"]
    assert (
        hosts["localhost"]["ansible_python_interpreter"]
        == "{{ ansible_playbook_python }}"
    )
    assert hosts["dev-fortress-ubuntu"]["ansible_python_interpreter"] == (
        "/usr/bin/python3"
    )


def test_host_target_manifest_toml_round_trips() -> None:
    """Host-target TOML rendering should round-trip through the manifest model."""
    manifest = HostTargetManifest.model_validate(
        {
            "targets": [
                {
                    "name": "dev-fortress-ec2-dev",
                    "kind": "cloud",
                    "connection": "ssh",
                    "host": "ec2.example.internal",
                    "user": "ubuntu",
                    "auth_method": "ssh_key",
                    "ssh_key_name": "dev-fortress-ec2-dev",
                    "ansible_python_interpreter": "/usr/bin/python3",
                    "tags": ["ssh", "ubuntu", "cloud", "disposable"],
                }
            ]
        }
    )

    rendered = hosts.host_target_manifest_toml(manifest)
    round_tripped = HostTargetManifest.model_validate(tomllib.loads(rendered))

    assert round_tripped.model_dump() == manifest.model_dump()


def test_upsert_host_targets_replaces_existing_target() -> None:
    """Imported Terraform targets should replace existing targets by name."""
    existing_manifest = HostTargetManifest.model_validate(
        {
            "targets": [
                {
                    "name": "dev-fortress-ec2-dev",
                    "kind": "cloud",
                    "connection": "ssh",
                    "host": "old.example.internal",
                    "user": "ubuntu",
                    "auth_method": "ssh_key",
                    "ssh_key_name": "dev-fortress-ec2-dev",
                    "tags": ["old"],
                },
                {
                    "name": "localhost",
                    "kind": "workstation",
                    "connection": "local",
                    "auth_method": "local",
                    "tags": ["local"],
                },
            ]
        }
    )
    imported_targets = [
        HostTargetManifest.model_validate(
            {
                "targets": [
                    {
                        "name": "dev-fortress-ec2-dev",
                        "kind": "cloud",
                        "connection": "ssh",
                        "host": "new.example.internal",
                        "user": "ubuntu",
                        "auth_method": "ssh_key",
                        "ssh_key_name": "dev-fortress-ec2-dev",
                        "ansible_python_interpreter": "/usr/bin/python3",
                        "tags": ["ssh", "cloud"],
                    }
                ]
            }
        ).targets[0]
    ]

    merged_manifest = hosts.upsert_host_targets(existing_manifest, imported_targets)

    assert [target.name for target in merged_manifest.targets] == [
        "dev-fortress-ec2-dev",
        "localhost",
    ]
    assert merged_manifest.targets[0].host == "new.example.internal"
    assert merged_manifest.targets[1].name == "localhost"


def test_host_import_terraform_creates_config_from_outputs(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Terraform host import should create a host config from Terraform outputs."""
    config_path = tmp_path / "hosts.toml"
    terraform_dir = tmp_path / "terraform"
    terraform_dir.mkdir()

    payload = {
        "host_target_toml_fragment": {
            "sensitive": False,
            "type": "string",
            "value": """[[targets]]
name = "dev-fortress-ec2-dev"
kind = "cloud"
connection = "ssh"
host = "ec2.example.internal"
port = 22
user = "ubuntu"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-ec2-dev"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["ssh", "ubuntu", "cloud", "disposable"]
""",
        }
    }

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(
            command, 0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = runner.invoke(
        app,
        [
            "host",
            "import-terraform",
            "--terraform-dir",
            str(terraform_dir),
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    manifest = HostTargetManifest.model_validate(
        tomllib.loads(config_path.read_text(encoding="utf-8"))
    )
    assert [target.name for target in manifest.targets] == ["dev-fortress-ec2-dev"]
    assert manifest.targets[0].host == "ec2.example.internal"


def test_host_import_terraform_upserts_existing_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Terraform host import should update matching targets instead of duplicating them."""
    config_path = write_host_config(tmp_path)
    terraform_dir = tmp_path / "terraform"
    terraform_dir.mkdir()

    payload = {
        "host_target_toml_fragment": {
            "sensitive": False,
            "type": "string",
            "value": """[[targets]]
name = "dev-fortress-ec2-dev"
kind = "cloud"
connection = "ssh"
host = "fresh-ec2.example.internal"
port = 22
user = "ubuntu"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-ec2-dev"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["ssh", "ubuntu", "cloud", "disposable"]
""",
        }
    }

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(
            command, 0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = runner.invoke(
        app,
        [
            "host",
            "import-terraform",
            "--terraform-dir",
            str(terraform_dir),
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    manifest = HostTargetManifest.model_validate(
        tomllib.loads(config_path.read_text(encoding="utf-8"))
    )
    names = [target.name for target in manifest.targets]
    assert names.count("dev-fortress-ec2-dev") == 1
    imported_target = next(
        target for target in manifest.targets if target.name == "dev-fortress-ec2-dev"
    )
    assert imported_target.host == "fresh-ec2.example.internal"


def test_host_import_terraform_imports_every_fleet_host(
    tmp_path: Path, monkeypatch: object
) -> None:
    """A fleet fragment with several targets should import each one."""
    config_path = tmp_path / "hosts.toml"
    terraform_dir = tmp_path / "terraform"
    terraform_dir.mkdir()
    blocks = [
        f"""[[targets]]
name = "dev-fortress-fleet-{suffix}"
kind = "cloud"
connection = "ssh"
host = "{suffix}.example.internal"
port = 22
user = "{user}"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-fleet"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["ssh", "{os}", "cloud", "disposable"]
"""
        for suffix, user, os in [
            ("alpine", "alpine", "alpine"),
            ("ubuntu-2604", "ubuntu", "ubuntu"),
        ]
    ]
    payload = {
        "host_target_toml_fragment": {
            "sensitive": False,
            "type": "string",
            "value": "\n".join(blocks),
        }
    }

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        "ft.common.run_command",
        lambda command: subprocess.CompletedProcess(
            command, 0, stdout=json.dumps(payload), stderr=""
        ),
    )

    result = runner.invoke(
        app,
        [
            "host",
            "import-terraform",
            "--terraform-dir",
            str(terraform_dir),
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    targets = HostTargetManifest.model_validate(
        tomllib.loads(config_path.read_text(encoding="utf-8"))
    ).by_name()
    assert set(targets) == {
        "dev-fortress-fleet-alpine",
        "dev-fortress-fleet-ubuntu-2604",
    }
    assert {t.resolved_ssh_key_name() for t in targets.values()} == {
        "dev-fortress-fleet"
    }
    assert targets["dev-fortress-fleet-alpine"].user == "alpine"


def test_host_ssh_key_path_uses_xdg_state(tmp_path: Path, monkeypatch: object) -> None:
    """Host ssh-key-path should resolve into the XDG-managed Dev Fortress state root."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    result = runner.invoke(
        app,
        ["host", "ssh-key-path", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert result.stdout.strip() == str(
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ubuntu"
        / "dev_fortress_ed25519"
    )


def test_host_ssh_config_renders_vscode_compatible_block(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh-config should render an OpenSSH block for VS Code Remote SSH."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    result = runner.invoke(
        app,
        [
            "host",
            "ssh-config",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    assert "Host dev-fortress-ec2-dev" in result.stdout
    assert "HostName ec2.example.internal" in result.stdout
    assert "User ubuntu" in result.stdout
    assert "Port 22" in result.stdout
    assert "IdentitiesOnly yes" in result.stdout
    assert (
        str(
            tmp_path
            / "state"
            / "dev-container-fortress"
            / "ssh"
            / "dev-fortress-ec2-dev"
            / "dev_fortress_ed25519"
        )
        in result.stdout
    )
    assert (
        str(
            tmp_path
            / "state"
            / "dev-container-fortress"
            / "known_hosts"
            / "dev-fortress-ec2-dev"
        )
        in result.stdout
    )
    assert "StrictHostKeyChecking yes" in result.stdout


def test_host_ssh_config_installs_include_and_ensures_main_config(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh-config should write one managed include and add one Include line."""
    config_path = write_host_config(tmp_path)
    include_path = tmp_path / ".ssh" / "config.d" / "dev-container-fortress"
    ssh_config_path = tmp_path / ".ssh" / "config"
    ssh_config_path.parent.mkdir(parents=True)
    ssh_config_path.write_text(
        "Host dev-fortress-ec2-dev\n  HostName dev-fortress-ec2-dev\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    args = [
        "host",
        "ssh-config",
        "dev-fortress-ec2-dev",
        "--config",
        str(config_path),
        "--host-alias",
        "tboss-ec2",
        "--install",
        "--ensure-include",
        "--include-path",
        str(include_path),
        "--ssh-config-path",
        str(ssh_config_path),
    ]

    first = runner.invoke(app, args)
    second = runner.invoke(app, args)

    assert first.exit_code == 0
    assert second.exit_code == 0
    include_text = include_path.read_text(encoding="utf-8")
    ssh_config_text = ssh_config_path.read_text(encoding="utf-8")
    assert "Host tboss-ec2" in include_text
    assert "HostName ec2.example.internal" in include_text
    assert ssh_config_text.count(f"Include {include_path}") == 1
    assert ssh_config_text.startswith(f"Include {include_path}\n")


def test_host_ssh_config_windows_exports_material_and_uses_windows_paths(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Windows mode should export SSH material and render Windows OpenSSH paths."""
    config_path = write_host_config(tmp_path)
    state_private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    state_private_key_path.parent.mkdir(parents=True, exist_ok=True)
    state_private_key_path.write_text("private", encoding="utf-8")
    state_private_key_path.with_name("dev_fortress_ed25519.pub").write_text(
        "public", encoding="utf-8"
    )
    state_known_hosts_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "known_hosts"
        / "dev-fortress-ec2-dev"
    )
    state_known_hosts_path.parent.mkdir(parents=True, exist_ok=True)
    state_known_hosts_path.write_text("known-host", encoding="utf-8")
    windows_ssh_dir = tmp_path / "mnt" / "c" / "Users" / "timl" / ".ssh"
    include_path = windows_ssh_dir / "config.d" / "dev-container-fortress"
    ssh_config_path = windows_ssh_dir / "config"
    ssh_config_path.parent.mkdir(parents=True)
    ssh_config_path.write_text(
        "Host dev-fortress-ec2-dev\n  HostName dev-fortress-ec2-dev\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    result = runner.invoke(
        app,
        [
            "host",
            "ssh-config",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
            "--windows",
            "--install",
            "--ensure-include",
            "--windows-ssh-dir",
            str(windows_ssh_dir),
        ],
    )

    assert result.exit_code == 0
    exported_key = (
        windows_ssh_dir
        / "dev-container-fortress"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    exported_known_hosts = (
        windows_ssh_dir
        / "dev-container-fortress"
        / "known_hosts"
        / "dev-fortress-ec2-dev"
    )
    include_text = include_path.read_text(encoding="utf-8")
    ssh_config_text = ssh_config_path.read_text(encoding="utf-8")
    assert exported_key.read_text(encoding="utf-8") == "private"
    assert exported_key.with_suffix(".pub").read_text(encoding="utf-8") == "public"
    assert exported_known_hosts.read_text(encoding="utf-8") == "known-host"
    assert f"IdentityFile {ssh.windows_openssh_path(exported_key)}" in include_text
    assert (
        f"UserKnownHostsFile {ssh.windows_openssh_path(exported_known_hosts)}"
        in include_text
    )
    assert (
        ssh_config_text.count(f"Include {ssh.windows_openssh_path(include_path)}") == 1
    )
    assert ssh_config_text.startswith(
        f"Include {ssh.windows_openssh_path(include_path)}\n"
    )


def test_default_windows_ssh_dir_uses_windows_userprofile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows SSH dir detection should prefer the Windows USERPROFILE value."""
    monkeypatch.setenv("USERPROFILE", r"C:\Users\actual.windows")
    monkeypatch.setenv("USER", "wsl-user")
    monkeypatch.setattr("ft.ssh.windows_userprofile_from_interop", lambda: None)

    assert ssh.default_windows_ssh_dir() == Path("/mnt/c/Users/actual.windows/.ssh")


def test_default_windows_ssh_dir_uses_windows_interop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows SSH dir detection should query Windows when USERPROFILE is absent."""
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.setenv("USER", "wsl-user")
    monkeypatch.setattr(
        "ft.ssh.windows_userprofile_from_interop",
        lambda: r"D:\Users\actual.windows",
    )

    assert ssh.default_windows_ssh_dir() == Path("/mnt/d/Users/actual.windows/.ssh")


def test_default_windows_ssh_dir_does_not_guess_from_wsl_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows SSH dir detection should not guess from a potentially different WSL user."""
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.setenv("USER", "wsl-user")
    monkeypatch.setattr("ft.ssh.windows_userprofile_from_interop", lambda: None)

    with pytest.raises(typer.BadParameter, match="--windows-ssh-dir"):
        ssh.default_windows_ssh_dir()


def test_default_windows_ssh_dir_handles_interop_exec_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows SSH dir detection should tolerate unusable Windows interop commands."""
    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    def fake_run(
        command: list[str],
        *,
        check: bool,
        capture_output: bool,
        text: bool,
    ) -> subprocess.CompletedProcess[str]:
        if command[0] == "powershell.exe":
            raise OSError(8, "Exec format error", command[0])
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=r"C:\Users\actual.windows" + "\n",
            stderr="",
        )

    monkeypatch.setattr("subprocess.run", fake_run)

    assert ssh.default_windows_ssh_dir() == Path("/mnt/c/Users/actual.windows/.ssh")


def test_host_ssh_runs_with_managed_key_and_known_hosts(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh should reuse the managed key and known-hosts policy."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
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

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ssh")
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
        ["host", "ssh", "dev-fortress-ec2-dev", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls
    assert calls[0][0] == "ssh"
    assert "-i" in calls[0]
    assert str(private_key_path) in calls[0]
    assert "StrictHostKeyChecking=yes" in " ".join(calls[0])
    assert "UserKnownHostsFile=" in " ".join(calls[0])
    assert calls[0][-1] == "ubuntu@ec2.example.internal"


def test_host_ssh_fails_when_managed_key_is_missing(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh should fail clearly when the managed SSH key is missing."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ssh")

    result = runner.invoke(
        app,
        ["host", "ssh", "dev-fortress-ec2-dev", "--config", str(config_path)],
    )

    assert result.exit_code == 1
    assert "missing managed ssh key for dev-fortress-ec2-dev" in result.stdout


def test_host_ssh_auto_starts_matching_docker_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh should auto-start the matching disposable container for docker targets."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    private_key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ubuntu"
        / "dev_fortress_ed25519"
    )
    private_key_path.parent.mkdir(parents=True, exist_ok=True)
    private_key_path.write_text("private", encoding="utf-8")
    calls: list[list[str]] = []
    up_calls: list[str] = []

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ssh")
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: tmp_path / "known_hosts",
    )
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready",
        lambda target: up_calls.append(target.name) is None or True,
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
        ["host", "ssh", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert up_calls == ["dev-fortress-ubuntu"]
    assert calls
    assert calls[0][-1] == "vscode@127.0.0.1"


def test_host_ssh_interactive_uses_selected_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh should accept one target from the interactive selector."""
    config_path = write_host_config(tmp_path)
    calls: list[str] = []

    monkeypatch.setattr(
        "ft.interactive.interactive_select_single_host_target",
        lambda targets, command_name: targets[0],
    )

    def fake_ssh_single_host_target(
        target: object, remote_command: list[str] | None = None
    ) -> int:
        calls.append(target.name)
        return 0

    monkeypatch.setattr("ft.hosts.ssh_single_host_target", fake_ssh_single_host_target)

    result = runner.invoke(
        app,
        ["host", "ssh", "--interactive", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls == ["dev-fortress-ubuntu"]


def test_host_show_includes_managed_known_hosts_path(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host show should surface the managed known-hosts file path for SSH targets."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    result = runner.invoke(
        app, ["host", "show", "dev-fortress-ubuntu", "--config", str(config_path)]
    )

    assert result.exit_code == 0
    assert "known_hosts" in result.stdout
    assert "dev-fortress-ubuntu" in result.stdout


def test_host_zsh_text_uses_remote_zsh_for_ssh_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host shell execution should preserve Dev Fortress' zsh-first contract."""
    manifest = HostTargetManifest.model_validate(
        {
            "targets": [
                {
                    "name": "dev-fortress-ec2-dev",
                    "kind": "cloud",
                    "connection": "ssh",
                    "host": "ec2.example.internal",
                    "user": "ubuntu",
                    "auth_method": "ssh_key",
                    "ssh_key_name": "dev-fortress-ec2-dev",
                }
            ]
        }
    )
    target = manifest.targets[0]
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
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ssh")

    def fake_run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="ready\n", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run_command)

    ok, output = hosts.host_zsh_text(
        target,
        "print -r -- ready",
        known_hosts_path=tmp_path / "known_hosts",
    )

    assert ok is True
    assert output == "ready"
    assert calls
    command = calls[0]
    assert command[0] == "ssh"
    assert "-i" in command
    assert str(private_key_path) in command
    assert "StrictHostKeyChecking=yes" in " ".join(command)
    assert command[-1].startswith("zsh -ilc ")
    assert "print -r -- ready" in command[-1]


def test_host_secrets_validate_local_reports_info_as_success(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Fresh local host secrets state should be informational, not failing."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[str, str]] = []

    def fake_host_zsh_text(
        target: object,
        command: str,
        *,
        known_hosts_path: Path | None = None,
    ) -> tuple[bool, str]:
        calls.append((target.name, command))
        if "dev-fortress-zsh-ready" in command:
            return True, "dev-fortress-zsh-ready\n"
        if '[ -d "${HOME}/.gnupg" ]' in command:
            return True, "present\n"
        if "gpg --batch --list-secret-keys" in command:
            return True, "missing\n"
        if '[ -d "${HOME}/.password-store" ]' in command:
            return True, "present\n"
        if '[ -f "${HOME}/.password-store/.gpg-id" ]' in command:
            return True, "missing\n"
        raise AssertionError(f"unexpected host secrets check: {command}")

    monkeypatch.setattr("ft.hosts.host_zsh_text", fake_host_zsh_text)

    result = runner.invoke(
        app,
        ["host", "secrets", "validate", "localhost", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert "validating host secrets for localhost" in result.stdout
    assert "gpg_secret_key_present" in result.stdout
    assert "INFO" in result.stdout
    assert calls[0][0] == "localhost"


def test_host_secrets_validate_ssh_prepares_runtime_and_known_hosts(
    tmp_path: Path, monkeypatch: object
) -> None:
    """SSH host secrets validation should use the host target SSH readiness path."""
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
    runtime_calls: list[str] = []
    known_hosts_path = tmp_path / "known_hosts"
    shell_calls: list[tuple[str, Path | None]] = []

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(
        "ft.hosts.ensure_host_target_runtime_ready",
        lambda target: runtime_calls.append(target.name) is None or True,
    )
    monkeypatch.setattr(
        "ft.ssh.refresh_managed_known_host",
        lambda target: known_hosts_path,
    )

    def fake_host_zsh_text(
        target: object,
        command: str,
        *,
        known_hosts_path: Path | None = None,
    ) -> tuple[bool, str]:
        shell_calls.append((command, known_hosts_path))
        if "dev-fortress-zsh-ready" in command:
            return True, "dev-fortress-zsh-ready\n"
        if '[ -d "${HOME}/.gnupg" ]' in command:
            return True, "present\n"
        if "gpg --batch --list-secret-keys" in command:
            return True, "present\n"
        if '[ -d "${HOME}/.password-store" ]' in command:
            return True, "present\n"
        if '[ -f "${HOME}/.password-store/.gpg-id" ]' in command:
            return True, "initialized\n"
        raise AssertionError(f"unexpected host secrets check: {command}")

    monkeypatch.setattr("ft.hosts.host_zsh_text", fake_host_zsh_text)

    result = runner.invoke(
        app,
        [
            "host",
            "secrets",
            "validate",
            "dev-fortress-ec2-dev",
            "--config",
            str(config_path),
            "--json",
        ],
    )

    assert result.exit_code == 0
    assert '"target": "dev-fortress-ec2-dev"' in result.stdout
    assert runtime_calls == ["dev-fortress-ec2-dev"]
    assert shell_calls
    assert {call[1] for call in shell_calls} == {known_hosts_path}


def test_host_doctor_supports_json_output(tmp_path: Path, monkeypatch: object) -> None:
    """Host doctor should emit structured JSON for configured targets."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    result = runner.invoke(
        app,
        ["host", "doctor", "localhost", "--json", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert '"success": true' in result.stdout.lower()
    assert '"localhost"' in result.stdout


def test_host_doctor_fails_for_missing_ssh_key(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host doctor should fail clearly when an SSH target key is missing."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    result = runner.invoke(
        app,
        ["host", "doctor", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 1
    assert "dev-fortress-ubuntu_ssh_key" in result.stdout
    assert "generate missing keys with `ft host ssh-key <target>`" in result.stdout


def test_host_doctor_probe_checks_ssh_reachability(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host doctor should support optional SSH probing for SSH targets."""
    config_path = write_host_config(tmp_path)
    key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ubuntu"
        / "dev_fortress_ed25519"
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("private\n", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "ssh-keyscan":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="[127.0.0.1]:2222 ssh-ed25519 AAAATEST\n",
                stderr="",
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(
        app,
        [
            "host",
            "doctor",
            "dev-fortress-ubuntu",
            "--probe",
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    assert "ssh probe succeeded" in result.stdout


def test_host_doctor_probe_refreshes_managed_known_hosts(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host probe should refresh the managed known-hosts file for disposable targets."""
    config_path = write_host_config(tmp_path)
    key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ubuntu"
        / "dev_fortress_ed25519"
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("private\n", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "ssh-keyscan":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="[127.0.0.1]:2222 ssh-ed25519 AAAATEST\n",
                stderr="",
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(
        app,
        [
            "host",
            "doctor",
            "dev-fortress-ubuntu",
            "--probe",
            "--config",
            str(config_path),
        ],
    )

    known_hosts_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "known_hosts"
        / "dev-fortress-ubuntu"
    )
    assert result.exit_code == 0
    assert (
        known_hosts_path.read_text(encoding="utf-8")
        == "[127.0.0.1]:2222 ssh-ed25519 AAAATEST\n"
    )


def test_host_doctor_probe_refreshes_managed_known_hosts_for_cloud_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host probe should refresh the managed known-hosts file for cloud disposable targets."""
    config_path = write_host_config(tmp_path)
    key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-ec2-dev"
        / "dev_fortress_ed25519"
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("private\n", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "ssh-keyscan":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="[ec2.example.internal]:22 ssh-ed25519 AAACLOUD\n",
                stderr="",
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(
        app,
        [
            "host",
            "doctor",
            "dev-fortress-ec2-dev",
            "--probe",
            "--config",
            str(config_path),
        ],
    )

    known_hosts_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "known_hosts"
        / "dev-fortress-ec2-dev"
    )
    assert result.exit_code == 0
    assert (
        known_hosts_path.read_text(encoding="utf-8")
        == "[ec2.example.internal]:22 ssh-ed25519 AAACLOUD\n"
    )


def test_host_doctor_probe_auto_starts_matching_docker_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host doctor probe should auto-start the matching docker SSH target."""
    config_path = write_host_config(tmp_path)
    key_path = (
        tmp_path
        / "state"
        / "dev-container-fortress"
        / "ssh"
        / "dev-fortress-alpine"
        / "dev_fortress_ed25519"
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("private\n", encoding="utf-8")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    up_calls: list[str] = []

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "ssh-keyscan":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="[127.0.0.1]:2223 ssh-ed25519 AAAALPINE\n",
                stderr="",
            )
        if command[:3] == ["docker", "container", "inspect"]:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(
        "ft.containers.up_single_container_target",
        lambda target: up_calls.append(target) is None or True,
    )
    monkeypatch.setattr("ft.ssh.wait_for_target_ssh_service", lambda target: True)
    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(
        app,
        [
            "host",
            "doctor",
            "dev-fortress-alpine",
            "--probe",
            "--config",
            str(config_path),
        ],
    )

    assert result.exit_code == 0
    assert up_calls == ["alpine"]
    assert "ssh probe succeeded" in result.stdout


def test_host_doctor_interactive_uses_selected_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host doctor should accept targets returned by the interactive selector."""
    config_path = write_host_config(tmp_path)
    calls: list[str] = []

    monkeypatch.setattr(
        "ft.interactive.interactive_select_host_targets",
        lambda targets: [targets[1], targets[2]],
    )

    def fake_run_host_doctor(
        targets: list[object],
        *,
        config_path: Path,
        probe: bool,
        json_output: bool,
    ) -> bool:
        calls.extend(target.name for target in targets)
        return True

    monkeypatch.setattr("ft.hosts.run_host_doctor", fake_run_host_doctor)

    result = runner.invoke(
        app,
        ["host", "doctor", "--interactive", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls == ["dev-fortress-ubuntu", "dev-fortress-alpine"]


def test_host_ssh_key_generates_managed_key(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh-key should generate the expected managed SSH key when missing."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        key_path = (
            tmp_path
            / "state"
            / "dev-container-fortress"
            / "ssh"
            / "dev-fortress-ubuntu"
            / "dev_fortress_ed25519"
        )
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text("private\n", encoding="utf-8")
        key_path.with_name("dev_fortress_ed25519.pub").write_text(
            "public\n", encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_run)

    result = runner.invoke(
        app,
        ["host", "ssh-key", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert "generated ssh key:" in result.stdout


def test_host_ssh_key_enroll_installs_public_key(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host ssh-key-enroll should install the managed public key on the target."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    calls: list[tuple[list[str], str]] = []

    def fake_keygen(command: list[str]) -> subprocess.CompletedProcess[str]:
        if command[0] == "ssh-keyscan":
            return subprocess.CompletedProcess(
                command,
                0,
                stdout="[127.0.0.1]:2222 ssh-ed25519 AAAATEST\n",
                stderr="",
            )
        key_path = (
            tmp_path
            / "state"
            / "dev-container-fortress"
            / "ssh"
            / "dev-fortress-ubuntu"
            / "dev_fortress_ed25519"
        )
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text("private\n", encoding="utf-8")
        key_path.with_name("dev_fortress_ed25519.pub").write_text(
            "ssh-ed25519 AAAATEST dev-fortress-ubuntu\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def fake_with_input(
        command: list[str], input_text: str
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, input_text))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_command", fake_keygen)
    monkeypatch.setattr("ft.common.run_command_with_input", fake_with_input)

    result = runner.invoke(
        app,
        ["host", "ssh-key-enroll", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls
    assert calls[0][0][0] == "ssh"
    assert calls[0][1] == "ssh-ed25519 AAAATEST dev-fortress-ubuntu\n"
    assert "UserKnownHostsFile=" in " ".join(calls[0][0])
    assert "enrolled public key for dev-fortress-ubuntu" in result.stdout


def test_host_bootstrap_runs_ansible_with_generated_inventory(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host bootstrap should render inventory and invoke ansible-playbook."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[list[str], dict[str, str] | None]] = []
    inventories: list[str] = []

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, env))
        inventory_path = Path(command[2])
        inventories.append(inventory_path.read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ansible-playbook")

    result = runner.invoke(
        app,
        ["host", "bootstrap", "localhost", "--config", str(config_path), "--check"],
    )

    assert result.exit_code == 0
    assert calls
    assert calls[0][0][-1] == "--check"
    assert calls[0][1] is not None
    assert calls[0][1]["ANSIBLE_CONFIG"].endswith("ansible/ansible.cfg")
    assert "localhost:" in inventories[0]
    assert 'ansible_connection: "local"' in inventories[0]


def test_host_bootstrap_passes_ask_become_pass_to_ansible(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host bootstrap should pass -K through to ansible-playbook when requested."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, env))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ansible-playbook")

    result = runner.invoke(
        app,
        [
            "host",
            "bootstrap",
            "localhost",
            "--config",
            str(config_path),
            "--ask-become-pass",
        ],
    )

    assert result.exit_code == 0
    assert calls
    assert "-K" in calls[0][0]


def test_host_bootstrap_rejects_unknown_mode(tmp_path: Path) -> None:
    """An unknown mode fails before Ansible runs."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(
        app,
        [
            "host",
            "bootstrap",
            "localhost",
            "--config",
            str(config_path),
            "--mode",
            "thin",
        ],
    )

    assert result.exit_code == 2
    assert "unknown mode" in result.output


def test_host_bootstrap_fails_when_ssh_key_is_missing(
    tmp_path: Path, monkeypatch: object
) -> None:
    """SSH bootstrap should fail clearly when the managed key is missing."""
    config_path = write_host_config(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ansible-playbook")

    result = runner.invoke(
        app,
        ["host", "bootstrap", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 1
    assert "missing managed ssh key for dev-fortress-ubuntu" in result.stdout
    assert "Run `ft host ssh-key" in result.stdout
    assert "--ensure-ssh-keys" in result.stdout


def test_host_validate_runs_doctor_and_bootstrap_sequence(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should run probe, check, apply, then convergence apply."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[str, object]] = []

    def fake_run_host_doctor(
        targets: list[object],
        *,
        config_path: Path,
        probe: bool,
        json_output: bool,
    ) -> bool:
        calls.append(("doctor", probe))
        return True

    def fake_bootstrap(
        targets: list[object],
        *,
        ensure_ssh_keys: bool,
        check: bool,
        ask_become_pass: bool,
    ) -> int:
        calls.append(("bootstrap", check, ask_become_pass))
        return 0

    def fake_bootstrap_with_result(
        targets: list[object],
        *,
        ensure_ssh_keys: bool,
        check: bool,
        ask_become_pass: bool,
        capture_recap: bool,
    ) -> dict[str, object]:
        calls.append(("bootstrap_result", check, ask_become_pass, capture_recap))
        return {
            "returncode": 0,
            "target_recaps": {targets[0].name: {"changed": 0}},
        }

    monkeypatch.setattr("ft.hosts.run_host_doctor", fake_run_host_doctor)
    monkeypatch.setattr("ft.hosts.bootstrap_host_targets", fake_bootstrap)
    monkeypatch.setattr(
        "ft.hosts.bootstrap_host_targets_with_result", fake_bootstrap_with_result
    )

    result = runner.invoke(
        app,
        ["host", "validate", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls == [
        ("doctor", True),
        ("bootstrap", True, False),
        ("bootstrap", False, False),
        ("bootstrap_result", False, False, True),
    ]


def test_host_validate_stops_on_first_failure(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should stop once one validation stage fails."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[str, object]] = []

    def fake_run_host_doctor(
        targets: list[object],
        *,
        config_path: Path,
        probe: bool,
        json_output: bool,
    ) -> bool:
        calls.append(("doctor", probe))
        return True

    def fake_bootstrap(
        targets: list[object],
        *,
        ensure_ssh_keys: bool,
        check: bool,
        ask_become_pass: bool,
    ) -> int:
        calls.append(("bootstrap", check, ask_become_pass))
        return 1 if check else 0

    monkeypatch.setattr("ft.hosts.run_host_doctor", fake_run_host_doctor)
    monkeypatch.setattr("ft.hosts.bootstrap_host_targets", fake_bootstrap)

    result = runner.invoke(
        app,
        ["host", "validate", "dev-fortress-ubuntu", "--config", str(config_path)],
    )

    assert result.exit_code == 1
    assert calls == [
        ("doctor", True),
        ("bootstrap", True, False),
    ]


def test_host_validate_passes_ask_become_pass_to_bootstrap(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should pass ask-become-pass to every bootstrap stage."""
    config_path = write_host_config(tmp_path)
    calls: list[tuple[str, object]] = []

    def fake_run_host_doctor(
        targets: list[object],
        *,
        config_path: Path,
        probe: bool,
        json_output: bool,
    ) -> bool:
        calls.append(("doctor", probe))
        return True

    def fake_bootstrap(
        targets: list[object],
        *,
        ensure_ssh_keys: bool,
        check: bool,
        ask_become_pass: bool,
    ) -> int:
        calls.append(("bootstrap", check, ask_become_pass))
        return 0

    def fake_bootstrap_with_result(
        targets: list[object],
        *,
        ensure_ssh_keys: bool,
        check: bool,
        ask_become_pass: bool,
        capture_recap: bool,
    ) -> dict[str, object]:
        calls.append(("bootstrap_result", check, ask_become_pass, capture_recap))
        return {
            "returncode": 0,
            "target_recaps": {targets[0].name: {"changed": 0}},
        }

    monkeypatch.setattr("ft.hosts.run_host_doctor", fake_run_host_doctor)
    monkeypatch.setattr("ft.hosts.bootstrap_host_targets", fake_bootstrap)
    monkeypatch.setattr(
        "ft.hosts.bootstrap_host_targets_with_result", fake_bootstrap_with_result
    )

    result = runner.invoke(
        app,
        [
            "host",
            "validate",
            "localhost",
            "--config",
            str(config_path),
            "--ask-become-pass",
        ],
    )

    assert result.exit_code == 0
    assert calls == [
        ("doctor", True),
        ("bootstrap", True, True),
        ("bootstrap", False, True),
        ("bootstrap_result", False, True, True),
    ]


def test_host_validate_fails_when_final_convergence_still_changes(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should fail if the final bootstrap pass still reports changes."""
    config_path = write_host_config(tmp_path)

    monkeypatch.setattr("ft.hosts.run_host_doctor", lambda *args, **kwargs: True)
    monkeypatch.setattr("ft.hosts.bootstrap_host_targets", lambda *args, **kwargs: 0)
    monkeypatch.setattr(
        "ft.hosts.bootstrap_host_targets_with_result",
        lambda targets, **kwargs: {
            "returncode": 0,
            "target_recaps": {targets[0].name: {"changed": 1}},
        },
    )

    result = runner.invoke(
        app,
        ["host", "validate", "localhost", "--config", str(config_path)],
    )

    assert result.exit_code == 1
    assert "did not converge cleanly: changed=1" in result.stdout


def test_host_validate_accepts_all_selector(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should iterate over every target matched by the selector."""
    config_path = write_host_config(tmp_path)
    calls: list[str] = []

    def fake_validate_host_target(
        target: object,
        *,
        config_path: Path,
        json_output: bool,
        ask_become_pass: bool,
    ) -> bool:
        calls.append(target.name)
        return True

    monkeypatch.setattr("ft.hosts.validate_host_target", fake_validate_host_target)

    result = runner.invoke(
        app,
        ["host", "validate", "all", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls == [
        "localhost",
        "dev-fortress-ubuntu",
        "dev-fortress-alpine",
        "workstation-example",
        "dev-fortress-ec2-dev",
    ]


def test_host_validate_interactive_accepts_selected_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Host validate should accept targets returned by the interactive selector."""
    config_path = write_host_config(tmp_path)
    calls: list[str] = []

    monkeypatch.setattr(
        "ft.interactive.interactive_select_host_targets",
        lambda targets: [targets[1], targets[2]],
    )

    def fake_validate_host_target(
        target: object,
        *,
        config_path: Path,
        json_output: bool,
        ask_become_pass: bool,
    ) -> bool:
        calls.append(target.name)
        return True

    monkeypatch.setattr("ft.hosts.validate_host_target", fake_validate_host_target)

    result = runner.invoke(
        app,
        ["host", "validate", "--interactive", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert calls == ["dev-fortress-ubuntu", "dev-fortress-alpine"]


def test_host_validate_requires_selector_without_interactive(tmp_path: Path) -> None:
    """Host validate should require a selector unless interactive mode is used."""
    config_path = write_host_config(tmp_path)

    result = runner.invoke(app, ["host", "validate", "--config", str(config_path)])

    assert result.exit_code != 0
    assert "target is required unless --interactive is used" in result.stdout


def test_parse_ansible_play_recap_reads_changed_counts() -> None:
    """Ansible recap parsing should preserve per-target change counters."""
    recap = hosts.parse_ansible_play_recap(
        """
PLAY RECAP *********************************************************************
localhost : ok=11 changed=0 unreachable=0 failed=0 skipped=4 rescued=0 ignored=0
dev-fortress-ubuntu : ok=9 changed=2 unreachable=0 failed=0 skipped=1 rescued=0 ignored=0
"""
    )

    assert recap["localhost"]["changed"] == 0
    assert recap["dev-fortress-ubuntu"]["changed"] == 2


def test_parse_ansible_play_recap_accepts_logged_prefixes() -> None:
    """Ansible recap parsing should tolerate timestamped log prefixes."""
    recap = hosts.parse_ansible_play_recap(
        """
2026-04-19 11:10:34,123 p=12345 u=timl n=ansible | PLAY RECAP ********************************
2026-04-19 11:10:34,124 p=12345 u=timl n=ansible | localhost : ok=14 changed=0 unreachable=0 failed=0 skipped=6 rescued=0 ignored=0
"""
    )

    assert recap["localhost"]["changed"] == 0
    assert recap["localhost"]["ok"] == 14
