"""Tests for the ft infra commands."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

from command_helpers import fleet_target_block, runner
from ft.cli import app
from ft.models import (
    HostTargetManifest,
)

from ft import infra


def test_infra_group_uses_help_when_no_args_are_passed() -> None:
    """Infra subcommands should show help on empty invocation."""
    result = runner.invoke(app, ["infra"])

    assert result.exit_code == 0
    assert "Run thin Terraform-backed infrastructure workflows" in result.stdout
    assert "aws-disposable-ubuntu" in result.stdout


def test_infra_aws_disposable_ubuntu_plan_injects_tf_vars(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Infra plan should export TF_VAR values from the managed SSH key."""
    terraform_dir = tmp_path / "terraform"
    terraform_dir.mkdir()
    public_key_path = tmp_path / "dev_fortress_ed25519.pub"
    public_key_path.write_text("ssh-ed25519 AAAATEST dev-fortress-ec2-dev\n")
    calls: list[tuple[list[str], dict[str, str] | None]] = []

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        "ft.hosts.ensure_managed_ssh_public_key_for_name",
        lambda target_name, seed_config_path: public_key_path,
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, env))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "plan",
            "--terraform-dir",
            str(terraform_dir),
        ],
    )

    assert result.exit_code == 0
    assert [call[0][-1] for call in calls] == ["init", "validate", "plan"]
    for _, env in calls:
        assert env is not None
        assert env["TF_IN_AUTOMATION"] == "1"
        assert env["TF_VAR_name"] == "dev-fortress-ec2-dev"
        assert (
            env["TF_VAR_ssh_public_key"] == "ssh-ed25519 AAAATEST dev-fortress-ec2-dev"
        )


def test_infra_aws_disposable_ubuntu_apply_auto_imports_target(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Infra apply should import the Terraform host target by default."""
    terraform_dir = tmp_path / "terraform"
    terraform_dir.mkdir()
    public_key_path = tmp_path / "dev_fortress_ed25519.pub"
    public_key_path.write_text("ssh-ed25519 AAAATEST dev-fortress-ec2-dev\n")
    calls: list[list[str]] = []
    import_calls: list[tuple[Path, Path | None]] = []

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr(
        "ft.hosts.ensure_managed_ssh_public_key_for_name",
        lambda target_name, seed_config_path: public_key_path,
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def fake_import(
        terraform_dir_arg: Path, config_path_arg: Path | None
    ) -> dict[str, object]:
        import_calls.append((terraform_dir_arg, config_path_arg))
        return {
            "config": str(tmp_path / "hosts.toml"),
            "terraform_dir": str(terraform_dir_arg),
            "imported_targets": ["dev-fortress-ec2-dev"],
            "total_targets": 1,
        }

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("ft.infra.import_terraform_host_targets", fake_import)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "apply",
            "--terraform-dir",
            str(terraform_dir),
            "--auto-approve",
        ],
    )

    assert result.exit_code == 0
    assert [command[-1] for command in calls] == ["init", "validate", "-auto-approve"]
    assert calls[2][-2] == "apply"
    assert import_calls == [(terraform_dir, None)]


def test_infra_aws_test_fleet_apply_targets_the_fleet_stack(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Fleet apply should run the fleet root with its shared key, then import it."""
    public_key_path = tmp_path / "dev_fortress_ed25519.pub"
    public_key_path.write_text("ssh-ed25519 AAAATEST dev-fortress-fleet\n")
    key_calls: list[tuple[str, Path]] = []
    calls: list[tuple[list[str], dict[str, str] | None]] = []
    import_calls: list[Path] = []

    def fake_key(target_name: str, seed_config_path: Path) -> Path:
        key_calls.append((target_name, seed_config_path))
        return public_key_path

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append((command, env))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def fake_import(
        terraform_dir_arg: Path, config_path_arg: Path | None
    ) -> dict[str, object]:
        import_calls.append(terraform_dir_arg)
        return {
            "config": str(tmp_path / "hosts.toml"),
            "terraform_dir": str(terraform_dir_arg),
            "imported_targets": ["dev-fortress-fleet-alpine"],
            "total_targets": 1,
        }

    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/terraform")
    monkeypatch.setattr("ft.hosts.ensure_managed_ssh_public_key_for_name", fake_key)
    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)
    monkeypatch.setattr("ft.infra.import_terraform_host_targets", fake_import)
    prune_calls: list[set[str]] = []
    monkeypatch.setattr(
        "ft.infra.terraform_host_target_manifest",
        lambda terraform_dir_arg: HostTargetManifest.model_validate(
            tomllib.loads(fleet_target_block("dev-fortress-fleet-alpine-324-arm64"))
        ),
    )
    monkeypatch.setattr(
        "ft.infra.prune_test_fleet_targets",
        lambda config_path, keep: prune_calls.append(keep) or [],
    )

    result = runner.invoke(app, ["infra", "aws-test-fleet", "apply", "--auto-approve"])

    fleet_dir = Path(__file__).parents[3] / "infra" / "aws-test-fleet"
    assert result.exit_code == 0
    assert {command[1] for command, _ in calls} == {f"-chdir={fleet_dir}"}
    assert [command[2:] for command, _ in calls] == [
        ["init"],
        ["validate"],
        ["apply", "-auto-approve"],
    ]
    assert all(env and env["TF_VAR_name"] == "dev-fortress-fleet" for _, env in calls)
    assert {seed for _, seed in key_calls} == {fleet_dir / "hosts.seed.toml"}
    assert import_calls == [fleet_dir]
    assert prune_calls == [{"dev-fortress-fleet-alpine-324-arm64"}]


def test_infra_aws_test_fleet_set_is_saved_for_later_runs(
    tmp_path: Path, monkeypatch: object
) -> None:
    """--set should persist the fleet set in the fleet's auto tfvars file."""
    calls: list[list[str]] = []
    monkeypatch.setattr("ft.infra.default_test_fleet_terraform_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "ft.commands.infra.infra_aws_disposable_ubuntu_plan",
        lambda **kwargs: calls.append([str(kwargs["terraform_dir"])]),
    )

    first = runner.invoke(app, ["infra", "aws-test-fleet", "plan", "--set", "full"])
    second = runner.invoke(app, ["infra", "aws-test-fleet", "plan"])

    assert first.exit_code == 0
    assert second.exit_code == 0
    assert json.loads((tmp_path / "fleet.auto.tfvars.json").read_text()) == {
        "fleet_set": "full"
    }
    assert len(calls) == 2


def test_infra_aws_test_fleet_destroy_drops_only_fleet_targets(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Fleet destroy should remove fleet targets and keep everything else."""
    config_path = tmp_path / "hosts.toml"
    config_path.write_text(
        "\n".join(
            [
                fleet_target_block("dev-fortress-fleet-ubuntu-2604-arm64"),
                fleet_target_block("dev-fortress-fleet-mine", key="my-own-key"),
                fleet_target_block("dev-fortress-ec2-dev", key="dev-fortress-ec2-dev"),
            ]
        )
    )
    monkeypatch.setattr(
        "ft.commands.infra.infra_aws_disposable_ubuntu_destroy", lambda **kwargs: None
    )

    result = runner.invoke(
        app,
        ["infra", "aws-test-fleet", "destroy", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    remaining = HostTargetManifest.model_validate(
        tomllib.loads(config_path.read_text(encoding="utf-8"))
    ).by_name()
    assert set(remaining) == {"dev-fortress-fleet-mine", "dev-fortress-ec2-dev"}


def test_infra_aws_test_fleet_destroy_removes_an_all_fleet_config(
    tmp_path: Path, monkeypatch: object
) -> None:
    """A hosts.toml holding only fleet targets should be removed, not left empty."""
    config_path = tmp_path / "hosts.toml"
    config_path.write_text(fleet_target_block("dev-fortress-fleet-arch-amd64"))
    monkeypatch.setattr(
        "ft.commands.infra.infra_aws_disposable_ubuntu_destroy", lambda **kwargs: None
    )

    result = runner.invoke(
        app,
        ["infra", "aws-test-fleet", "destroy", "--config", str(config_path)],
    )

    assert result.exit_code == 0
    assert not config_path.exists()


def test_test_fleet_seed_names_the_shared_fleet_key() -> None:
    """The fleet seed manifest must define the key name ft passes as TF_VAR_name."""
    seed_path = (
        Path(__file__).parents[3] / "infra" / "aws-test-fleet" / "hosts.seed.toml"
    )
    manifest = HostTargetManifest.model_validate(
        tomllib.loads(seed_path.read_text(encoding="utf-8"))
    )

    targets = manifest.by_name()
    assert infra.TEST_FLEET_NAME in targets
    assert (
        targets[infra.TEST_FLEET_NAME].resolved_ssh_key_name() == infra.TEST_FLEET_NAME
    )


def test_infra_aws_disposable_ubuntu_capacity_select_wraps_stack_script(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Capacity select should delegate to the stack-local selector script."""
    calls: list[list[str]] = []

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.infra.default_disposable_ubuntu_capacity_presets_dir",
        lambda: tmp_path / "capacity-presets",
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
            "infra",
            "aws-disposable-ubuntu",
            "capacity",
            "select",
            "--market",
            "on-demand",
            "--region",
            "ap-southeast-1",
            "--instance-type",
            "t4g.medium",
            "--exclude-families",
            "t*",
            "--sort-by",
            "discount",
            "--max-vcpu",
            "8",
            "--max-memory-gib",
            "32",
            "--max-on-demand-hourly",
            "1.25",
            "--no-cache",
            "--no-progress",
            "--tfvars-path",
            str(tmp_path / "capacity.auto.tfvars.json"),
        ],
    )

    assert result.exit_code == 0
    assert len(calls) == 1
    assert calls[0][1].endswith("spot_select.py")
    assert "--market" in calls[0]
    assert calls[0][calls[0].index("--market") + 1] == "on-demand"
    assert "--write-tfvars" in calls[0]
    assert calls[0][calls[0].index("--instance-type") + 1] == "t4g.medium"
    assert calls[0][calls[0].index("--exclude-families") + 1] == "t*"
    assert calls[0][calls[0].index("--sort-by") + 1] == "discount"
    assert calls[0][calls[0].index("--max-vcpu") + 1] == "8"
    assert calls[0][calls[0].index("--max-memory-gib") + 1] == "32.0"
    assert calls[0][calls[0].index("--max-on-demand-hourly") + 1] == "1.25"
    assert calls[0][calls[0].index("--lookback-hours") + 1] == "168"
    assert "--no-cache" in calls[0]
    assert "--no-progress" in calls[0]
    assert (tmp_path / "capacity-presets" / "last.json").is_file()
