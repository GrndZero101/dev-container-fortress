"""Terraform stacks, EC2 capacity choices, and the test fleet."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import sys
import time
import tomllib
from pathlib import Path

import typer
from rich.markup import escape
from rich.table import Table

from ft import common, hosts, ssh
from ft.fleet_check import (
    FAILED,
    PASSED,
    CheckStep,
    HostCheck,
    check_kind,
    format_duration,
)
from ft.models import (
    HostTargetManifest,
)


def default_disposable_ubuntu_terraform_dir() -> Path:
    """Return the repo-local Terraform directory for the disposable Ubuntu host."""
    return common.repo_root() / "infra" / "aws-disposable-ubuntu"


def default_disposable_ubuntu_seed_config_path() -> Path:
    """Return the repo-local seed host manifest for the disposable Ubuntu stack."""
    return default_disposable_ubuntu_terraform_dir() / "hosts.seed.toml"


def default_test_fleet_terraform_dir() -> Path:
    """Return the repo-local Terraform directory for the EC2 test fleet."""
    return common.repo_root() / "infra" / "aws-test-fleet"


def default_test_fleet_seed_config_path() -> Path:
    """Return the seed host manifest that names the fleet's shared SSH key."""
    return default_test_fleet_terraform_dir() / "hosts.seed.toml"


def save_test_fleet_set(fleet_set: str | None) -> None:
    """Persist the chosen fleet set for every later fleet Terraform run.

    Args:
        fleet_set: A ``local.fleet_sets`` key such as ``lts`` or ``full``, or
            ``None`` to keep the saved choice. Terraform validates the name.

    Side effects:
        Writes ``fleet.auto.tfvars.json`` in the fleet directory. Keeping the
        choice there, rather than per run, stops a later plan or apply from
        silently dropping hosts that an earlier ``--set`` created.
    """
    if fleet_set is None:
        return
    tfvars_path = default_test_fleet_terraform_dir() / "fleet.auto.tfvars.json"
    tfvars_path.write_text(
        json.dumps({"fleet_set": fleet_set}, indent=2) + "\n", encoding="utf-8"
    )
    common.console.print(f"fleet set: {fleet_set} (saved to {tfvars_path.name})")


def default_disposable_ubuntu_capacity_tfvars_path() -> Path:
    """Return the local generated capacity tfvars path for the Ubuntu stack."""
    return default_disposable_ubuntu_terraform_dir() / "capacity.auto.tfvars.json"


def default_disposable_ubuntu_capacity_presets_dir() -> Path:
    """Return the repo-local capacity selector presets directory."""
    return default_disposable_ubuntu_terraform_dir() / "capacity-presets"


def disposable_ubuntu_capacity_selector_script() -> Path:
    """Return the stack-local EC2 capacity selector script."""
    return default_disposable_ubuntu_terraform_dir() / "spot_select.py"


CAPACITY_PRESET_FIELDS = (
    "market",
    "region",
    "architecture",
    "min_vcpu",
    "min_memory_gib",
    "max_vcpu",
    "max_memory_gib",
    "max_on_demand_hourly",
    "families",
    "exclude_families",
    "instance_type",
    "lookback_hours",
    "min_samples",
    "max_hourly_price",
    "max_spot_monthly",
    "sort_by",
    "volatility_weight",
    "top",
    "spot_history_fresh_ttl_minutes",
    "include_previous_generation",
)


CAPACITY_LAST_SELECTION_FIELDS = (
    "market",
    "region",
    "architecture",
    "min_vcpu",
    "min_memory_gib",
    "max_vcpu",
    "max_memory_gib",
    "max_on_demand_hourly",
    "families",
    "exclude_families",
    "instance_type",
    "lookback_hours",
    "min_samples",
    "max_hourly_price",
    "max_spot_monthly",
    "sort_by",
    "volatility_weight",
    "include_previous_generation",
)


def capacity_preset_path(name: str) -> Path:
    """Return the JSON path for one named capacity selector preset."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise typer.BadParameter(
            "preset names may only contain letters, numbers, dots, underscores, and hyphens",
            param_hint="--load-preset/--save-preset",
        )
    return default_disposable_ubuntu_capacity_presets_dir() / f"{name}.json"


def load_capacity_preset(name: str) -> dict[str, object]:
    """Load one capacity selector preset JSON object."""
    path = capacity_preset_path(name)
    if not path.is_file():
        raise typer.BadParameter(
            f"capacity preset not found: {name}",
            param_hint="--load-preset",
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise typer.BadParameter(
            f"capacity preset is not valid JSON: {path}",
            param_hint="--load-preset",
        ) from error
    if not isinstance(payload, dict):
        raise typer.BadParameter(
            f"capacity preset must be a JSON object: {path}",
            param_hint="--load-preset",
        )
    unknown_fields = sorted(set(payload) - set(CAPACITY_PRESET_FIELDS))
    if unknown_fields:
        raise typer.BadParameter(
            f"capacity preset has unsupported fields: {', '.join(unknown_fields)}",
            param_hint="--load-preset",
        )
    return payload


def save_capacity_preset(name: str, payload: dict[str, object]) -> Path:
    """Save one capacity selector preset JSON object."""
    path = capacity_preset_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    persisted = {key: payload[key] for key in CAPACITY_PRESET_FIELDS}
    path.write_text(
        json.dumps(persisted, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def capacity_parameter_was_explicit(
    context: typer.Context,
    parameter_name: str,
) -> bool:
    """Return whether a capacity select parameter came from the command line."""
    source_getter = getattr(context, "get_parameter_source", None)
    if source_getter is None:
        return False
    source = source_getter(parameter_name)
    return getattr(source, "name", None) == "COMMANDLINE"


def resolve_capacity_preset_values(
    context: typer.Context,
    current_values: dict[str, object],
    preset_values: dict[str, object],
) -> dict[str, object]:
    """Merge loaded preset values with explicit command-line overrides."""
    resolved = dict(current_values)
    for field, preset_value in preset_values.items():
        if not capacity_parameter_was_explicit(context, field):
            resolved[field] = preset_value
    return resolved


def capacity_selection_was_explicit(context: typer.Context) -> bool:
    """Return whether any selection-affecting capacity option was explicit."""
    return any(
        capacity_parameter_was_explicit(context, field)
        for field in CAPACITY_LAST_SELECTION_FIELDS
    )


def terraform_output_payload(terraform_dir: Path) -> dict[str, object]:
    """Return parsed `terraform output -json` for one Terraform working directory."""
    if shutil.which("terraform") is None:
        raise typer.BadParameter(
            "terraform not found in PATH",
            param_hint="--terraform-dir",
        )
    if not terraform_dir.is_dir():
        raise typer.BadParameter(
            f"terraform directory not found: {terraform_dir}",
            param_hint="--terraform-dir",
        )

    result = common.run_command(
        ["terraform", "-chdir=" + str(terraform_dir), "output", "-json"]
    )
    if result.returncode != 0:
        detail = (
            common.last_non_empty_line(result.stderr or result.stdout)
            or "terraform output -json failed"
        )
        common.console.print(detail)
        raise typer.Exit(code=1)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise typer.BadParameter(
            "terraform output did not return valid JSON",
            param_hint="--terraform-dir",
        ) from error
    if not isinstance(payload, dict):
        raise typer.BadParameter(
            "terraform output payload was not a JSON object",
            param_hint="--terraform-dir",
        )
    return payload


def terraform_host_target_manifest(terraform_dir: Path) -> HostTargetManifest:
    """Parse the host-target manifest emitted by Terraform outputs."""
    payload = terraform_output_payload(terraform_dir)
    fragment_record = payload.get("host_target_toml_fragment")
    if not isinstance(fragment_record, dict) or "value" not in fragment_record:
        raise typer.BadParameter(
            "terraform output is missing host_target_toml_fragment",
            param_hint="--terraform-dir",
        )
    fragment_value = fragment_record["value"]
    if not isinstance(fragment_value, str):
        raise typer.BadParameter(
            "terraform host_target_toml_fragment value must be a TOML string",
            param_hint="--terraform-dir",
        )
    try:
        manifest_data = tomllib.loads(fragment_value)
    except tomllib.TOMLDecodeError as error:
        raise typer.BadParameter(
            "terraform host_target_toml_fragment is not valid TOML",
            param_hint="--terraform-dir",
        ) from error
    return HostTargetManifest.model_validate(manifest_data)


def import_terraform_host_targets(
    terraform_dir: Path, config_path: Path | None
) -> dict[str, object]:
    """Import Terraform-emitted host targets into the configured hosts.toml."""
    imported_manifest = terraform_host_target_manifest(terraform_dir)
    resolved_path, existing_manifest = hosts.load_optional_host_target_manifest(
        config_path
    )
    merged_manifest = hosts.upsert_host_targets(
        existing_manifest, imported_manifest.targets
    )
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_path.write_text(
        hosts.host_target_manifest_toml(merged_manifest), encoding="utf-8"
    )
    return {
        "config": str(resolved_path),
        "terraform_dir": str(terraform_dir),
        "imported_targets": [target.name for target in imported_manifest.targets],
        "total_targets": len(merged_manifest.targets),
    }


def terraform_env_for_disposable_ubuntu(
    *,
    target_name: str,
    seed_config_path: Path,
) -> dict[str, str]:
    """Build the Terraform environment for the disposable Ubuntu stack."""
    public_key_path = hosts.ensure_managed_ssh_public_key_for_name(
        target_name, seed_config_path
    )
    public_key_text = public_key_path.read_text(encoding="utf-8").strip()
    env = os.environ.copy()
    env["TF_IN_AUTOMATION"] = "1"
    env["TF_VAR_name"] = target_name
    env["TF_VAR_ssh_public_key"] = public_key_text
    return env


def run_disposable_ubuntu_terraform(
    terraform_args: list[str],
    *,
    terraform_dir: Path,
    target_name: str,
    seed_config_path: Path,
) -> int:
    """Run one Terraform command for the disposable Ubuntu stack."""
    if shutil.which("terraform") is None:
        common.console.print("terraform not found in PATH")
        raise typer.Exit(code=1)
    if not terraform_dir.is_dir():
        raise typer.BadParameter(
            f"terraform directory not found: {terraform_dir}",
            param_hint="--terraform-dir",
        )

    env = terraform_env_for_disposable_ubuntu(
        target_name=target_name,
        seed_config_path=seed_config_path,
    )
    command = ["terraform", "-chdir=" + str(terraform_dir), *terraform_args]
    return common.run_streaming_command(command, env=env).returncode


# The fleet reuses the disposable-host commands: the fleet root takes the same
# TF_VAR_name and TF_VAR_ssh_public_key, and emits one host-target fragment
# that holds every host, so only the defaults differ.
TEST_FLEET_NAME = "dev-fortress-fleet"


def prune_test_fleet_targets(config_path: Path | None, keep: set[str]) -> list[str]:
    """Drop fleet host targets that the current fleet no longer has.

    Args:
        config_path: Optional host-target config path; defaults like other
            host commands.
        keep: Fleet target names to keep, such as the ones just imported.

    Returns:
        The names removed, sorted.

    Side effects:
        Rewrites ``hosts.toml`` without the removed targets, or deletes it when
        no target would remain, since a manifest needs at least one target.
        Only targets named ``<fleet>-*`` that use the fleet's shared SSH key are
        touched.
    """
    resolved_path, manifest = hosts.load_optional_host_target_manifest(config_path)
    if manifest is None:
        return []
    removed = sorted(
        target.name
        for target in manifest.targets
        if target.name.startswith(f"{TEST_FLEET_NAME}-")
        and target.resolved_ssh_key_name() == TEST_FLEET_NAME
        and target.name not in keep
    )
    if not removed:
        return []
    remaining = [target for target in manifest.targets if target.name not in removed]
    if remaining:
        resolved_path.write_text(
            hosts.host_target_manifest_toml(HostTargetManifest(targets=remaining)),
            encoding="utf-8",
        )
    else:
        resolved_path.unlink()
    return removed


FLEET_INSTALLER_RAW_BASE = (
    "https://raw.githubusercontent.com/GrndZero101/dev-container-fortress"
)


FULL_COMMIT_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")


def fleet_installer(ref: str | None) -> tuple[str, list[str]]:
    """Return the installer URL and arguments that fleet one-liner checks run.

    Args:
        ref: Branch, tag, or full commit SHA to test, or ``None`` for ``main``.

    Returns:
        The ``install.sh`` URL and the installer arguments. A named ref is
        resolved to its commit SHA for the URL, because
        ``raw.githubusercontent.com`` can serve a stale branch copy for minutes
        after a push.
    """
    if ref is None:
        return f"{FLEET_INSTALLER_RAW_BASE}/main/install.sh", []
    sha = ref if FULL_COMMIT_SHA_PATTERN.fullmatch(ref) else None
    if sha is None:
        result = common.run_command(
            ["git", "ls-remote", common.DEFAULT_DEV_CONTAINER_FORTRESS_REPO_URL, ref]
        )
        fields = (result.stdout or "").split()
        if result.returncode != 0 or not fields:
            raise typer.BadParameter(
                f"ref {ref!r} was not found in {common.DEFAULT_DEV_CONTAINER_FORTRESS_REPO_URL}; "
                "push it first, or pass a full commit SHA",
                param_hint="--ref",
            )
        sha = fields[0]
    return f"{FLEET_INSTALLER_RAW_BASE}/{sha}/install.sh", ["--ref", ref]


def fleet_host_checks(
    selector: str,
    *,
    ref: str | None,
    config: Path | None,
    log_dir: Path,
) -> list[HostCheck]:
    """Plan one check per deployed fleet host that matches the selector.

    Args:
        selector: Shell-style pattern over fleet host names.
        ref: The ref the one-liner checks install, or ``None`` for ``main``.
        config: Optional host-target config path.
        log_dir: Directory for this run's step logs.

    Returns:
        The planned checks, sorted by host name.
    """
    payload = terraform_output_payload(default_test_fleet_terraform_dir())
    fleet_hosts = payload.get("hosts", {}).get("value") or {}
    if not isinstance(fleet_hosts, dict) or not fleet_hosts:
        common.console.print(
            "no fleet hosts found; run `ft infra aws-test-fleet apply` first"
        )
        raise typer.Exit(code=1)
    _, manifest = hosts.load_host_target_manifest(config)
    targets = manifest.by_name()
    installer_url, installer_args = fleet_installer(ref)
    remote_command = f"curl -fsSL {shlex.quote(installer_url)} | sh"
    if installer_args:
        remote_command += " -s -- " + shlex.join(installer_args)

    checks: list[HostCheck] = []
    for name in sorted(fleet_hosts):
        if not fnmatch.fnmatch(name, selector):
            continue
        facts = fleet_hosts[name]
        if name not in targets:
            common.console.print(
                f"{name} is not in hosts.toml; rerun `ft infra aws-test-fleet apply` "
                "to import it"
            )
            raise typer.Exit(code=1)
        kind = check_kind(str(facts["os"]))
        if kind == "one-liner":
            ssh_command = ssh.host_ssh_command(targets[name])
            # Fail fast instead of prompting, and keep long quiet installs alive.
            ssh_command[-1:-1] = [
                "-o",
                "BatchMode=yes",
                "-o",
                "ServerAliveInterval=30",
            ]
            steps = [
                CheckStep(
                    label=label,
                    command=[*ssh_command, remote_command],
                    log_path=log_dir / f"{name}-{label.replace(' ', '')}.log",
                    expect_converged=label == "pass 2",
                )
                for label in ("pass 1", "pass 2")
            ]
        else:
            validate_command = [sys.executable, "-m", "ft", "host", "validate", name]
            if config is not None:
                validate_command.extend(["--config", str(config)])
            steps = [
                CheckStep(
                    label="validate",
                    command=validate_command,
                    log_path=log_dir / f"{name}-validate.log",
                )
            ]
        checks.append(
            HostCheck(
                host=name,
                os=str(facts["os"]),
                architecture=str(facts["architecture"]),
                check=kind,
                steps=steps,
            )
        )
    if not checks:
        common.console.print(f"no fleet hosts match {selector!r}")
        raise typer.Exit(code=1)
    return checks


def fleet_check_table(checks: list[HostCheck]) -> Table:
    """Render the live or final fleet check table.

    Args:
        checks: The host checks, in display order.

    Returns:
        A table with one row per host.
    """
    styles = {PASSED: "green", FAILED: "red"}
    table = Table(title="Fleet checks")
    # Keep host names whole; let the results column wrap instead.
    table.add_column("host", no_wrap=True)
    for column in ("arch", "check", "status", "phase", "time"):
        table.add_column(column, no_wrap=True)
    table.add_column("results", overflow="fold")
    now = time.monotonic()
    for check in checks:
        style = styles.get(check.status, "yellow")
        table.add_row(
            check.host.removeprefix(f"{TEST_FLEET_NAME}-"),
            check.architecture,
            check.check,
            f"[{style}]{check.status}[/{style}]",
            check.phase,
            format_duration(check.elapsed(now)),
            escape("; ".join(check.results)),
        )
    return table
