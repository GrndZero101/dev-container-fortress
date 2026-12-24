"""Host targets: load, bootstrap, validate, and report."""

from __future__ import annotations

import fnmatch
import os
import shlex
import shutil
import tempfile
import tomllib
from pathlib import Path

import typer
from rich.table import Table

from ft import common, containers, ssh
from ft.models import (
    HostTargetDefinition,
    HostTargetManifest,
)
from ft.options import (
    DEVELOPER_MODE_OPTION,
    OptionSelection,
    option_ansible_vars,
    resolve_options,
)
from ft.recap import parse_play_recaps
from ft.secrets import run_secret_readiness_checks
from ft.settings import FtSettings

# `host` converges the full workstation; `workspace` stops at the bootstrap
# floor plus Docker, for a thin host that runs a daily-driver workspace.
HOST_BOOTSTRAP_MODES = ("host", "workspace")


def default_host_config_path() -> Path:
    """Return the default XDG-aligned host-target config path."""
    xdg_config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return xdg_config_home / "dev-container-fortress" / "hosts.toml"


def example_host_config_path() -> Path:
    """Return the repo-local example host-target manifest path."""
    return common.repo_root() / "ft" / "targets" / "hosts.example.toml"


def configured_host_config_path(config_path: Path | None) -> Path:
    """Return the resolved host-target config path for the current invocation."""
    if config_path is not None:
        return config_path
    settings = FtSettings()
    if settings.host_config is not None:
        return settings.host_config
    return default_host_config_path()


def load_host_target_manifest(
    config_path: Path | None = None,
) -> tuple[Path, HostTargetManifest]:
    """Load and validate the configured host-target manifest."""
    if config_path is None:
        settings = FtSettings()
        if settings.host_config is None:
            example_path = example_host_config_path()
            default_path = default_host_config_path()
            base_manifest: HostTargetManifest | None = None
            if example_path.is_file():
                with example_path.open("rb") as handle:
                    base_manifest = HostTargetManifest.model_validate(
                        tomllib.load(handle)
                    )
            if default_path.is_file():
                with default_path.open("rb") as handle:
                    user_manifest = HostTargetManifest.model_validate(
                        tomllib.load(handle)
                    )
                merged_manifest = upsert_host_targets(
                    base_manifest, user_manifest.targets
                )
                return default_path, merged_manifest
            if base_manifest is not None:
                return example_path, base_manifest

    resolved_path = configured_host_config_path(config_path)
    if not resolved_path.is_file():
        raise typer.BadParameter(
            (
                f"host target config not found: {resolved_path}. "
                f"Start from {example_host_config_path()}."
            ),
            param_hint="--config",
        )

    with resolved_path.open("rb") as handle:
        manifest_data = tomllib.load(handle)
    return resolved_path, HostTargetManifest.model_validate(manifest_data)


def load_optional_host_target_manifest(
    config_path: Path | None = None,
) -> tuple[Path, HostTargetManifest | None]:
    """Load a host-target manifest when present, otherwise return the resolved path."""
    resolved_path = configured_host_config_path(config_path)
    if not resolved_path.is_file():
        return resolved_path, None
    with resolved_path.open("rb") as handle:
        manifest_data = tomllib.load(handle)
    return resolved_path, HostTargetManifest.model_validate(manifest_data)


def host_target_manifest_toml(manifest: HostTargetManifest) -> str:
    """Render a host-target manifest in a small deterministic TOML shape."""
    lines: list[str] = []
    for index, target in enumerate(manifest.targets):
        if index > 0:
            lines.append("")
        lines.append("[[targets]]")
        lines.append(f"name = {common.toml_quote(target.name)}")
        lines.append(f"kind = {common.toml_quote(target.kind)}")
        if target.connection != "ssh":
            lines.append(f"connection = {common.toml_quote(target.connection)}")
        if target.host is not None:
            lines.append(f"host = {common.toml_quote(target.host)}")
        if target.user is not None:
            lines.append(f"user = {common.toml_quote(target.user)}")
        if target.port != 22:
            lines.append(f"port = {target.port}")
        if target.auth_method != "ssh_key":
            lines.append(f"auth_method = {common.toml_quote(target.auth_method)}")
        if target.ssh_key_name is not None:
            lines.append(f"ssh_key_name = {common.toml_quote(target.ssh_key_name)}")
        if target.ansible_python_interpreter is not None:
            lines.append(
                "ansible_python_interpreter = "
                f"{common.toml_quote(target.ansible_python_interpreter)}"
            )
        lines.append(f"tags = {common.toml_inline_list(target.tags)}")
    lines.append("")
    return "\n".join(lines)


def upsert_host_targets(
    existing_manifest: HostTargetManifest | None,
    imported_targets: list[HostTargetDefinition],
) -> HostTargetManifest:
    """Upsert imported targets into an existing manifest by target name."""
    merged_targets: list[HostTargetDefinition] = []
    imported_by_name = {target.name: target for target in imported_targets}
    if existing_manifest is not None:
        for target in existing_manifest.targets:
            replacement = imported_by_name.pop(target.name, None)
            merged_targets.append(replacement or target)
    merged_targets.extend(imported_by_name[name] for name in sorted(imported_by_name))
    return HostTargetManifest.model_validate({"targets": merged_targets})


def resolve_host_targets(
    selector: str, manifest: HostTargetManifest
) -> list[HostTargetDefinition]:
    """Resolve one exact, wildcard, or all-style host target selector."""
    targets_by_name = manifest.by_name()
    names = list(targets_by_name)
    if selector == "all":
        return [targets_by_name[name] for name in names]
    if selector in targets_by_name:
        return [targets_by_name[selector]]

    matches = [
        targets_by_name[name] for name in names if fnmatch.fnmatch(name, selector)
    ]
    if matches:
        return matches

    supported = ", ".join(names)
    raise typer.BadParameter(
        f"selector {selector!r} matched no known host targets (supported: {supported})",
        param_hint="target",
    )


def resolve_bootstrap_options(explicit: list[str] | None) -> OptionSelection:
    """Resolve optional bootstrap components, reporting bad input as a CLI error.

    Args:
        explicit: ``--options`` values, or ``None`` when not given.

    Returns:
        The resolved selection.

    Raises:
        typer.BadParameter: When any source names unknown options.
    """
    try:
        return resolve_options(explicit)
    except ValueError as error:
        raise typer.BadParameter(str(error), param_hint="--options") from error


def resolve_single_host_target(
    selector: str,
    manifest: HostTargetManifest,
    *,
    command_name: str,
) -> HostTargetDefinition:
    """Resolve exactly one host target for non-fan-out host commands."""
    resolved_targets = resolve_host_targets(selector, manifest)
    if len(resolved_targets) == 1:
        return resolved_targets[0]

    raise typer.BadParameter(
        f"{command_name} requires exactly one target, but {selector!r} matched "
        f"{', '.join(target.name for target in resolved_targets)}",
        param_hint="target",
    )


def seed_host_target_for_name(
    target_name: str,
    seed_config_path: Path,
) -> HostTargetDefinition:
    """Return one seed host target definition for managed key generation."""
    _, manifest = load_host_target_manifest(seed_config_path)
    return resolve_single_host_target(
        target_name,
        manifest,
        command_name="infra aws-disposable-ubuntu",
    )


def ensure_managed_ssh_public_key_for_name(
    target_name: str,
    seed_config_path: Path,
) -> Path:
    """Ensure the managed SSH public key exists for one future host target name."""
    target = seed_host_target_for_name(target_name, seed_config_path)
    ssh.ensure_managed_host_ssh_key(target)
    public_key_path = ssh.host_ssh_public_key_path(target)
    assert public_key_path is not None
    return public_key_path


def ssh_single_host_target(
    target: HostTargetDefinition, remote_command: list[str] | None = None
) -> int:
    """Open an SSH session, or run one remote command, on one host target.

    Args:
        target: The configured SSH host target.
        remote_command: Optional command and arguments to run instead of an
            interactive shell. They are quoted into one remote command line,
            so arguments with spaces survive the remote shell.

    Returns:
        The SSH exit code, which is the remote command's when one ran.
    """
    if not ensure_host_target_runtime_ready(target):
        common.console.print(f"failed to prepare runtime for {target.name} before SSH")
        return 1
    command = ssh.host_ssh_command(target)
    if remote_command:
        command.append(shlex.join(remote_command))
    return common.run_streaming_command(command).returncode


def ensure_host_target_runtime_ready(target: HostTargetDefinition) -> bool:
    """Ensure any target-specific runtime prerequisites exist before SSH operations."""
    if target.kind != "docker":
        return True
    container_target = containers.container_target_for_host_ssh_target_name(target.name)
    if container_target is None:
        return True
    if not containers.ensure_container_target_running(container_target):
        return False
    return ssh.wait_for_target_ssh_service(target)


def host_playbook_path() -> Path:
    """Return the repo-local host bootstrap playbook path."""
    return common.repo_root() / "ansible" / "playbooks" / "host.yml"


def ansible_config_path() -> Path:
    """Return the repo-local Ansible configuration path."""
    return common.repo_root() / "ansible" / "ansible.cfg"


def host_option_vars(option_names: tuple[str, ...]) -> dict[str, bool | str]:
    """Return the inventory variables for a selection of host options.

    Args:
        option_names: Validated option names.

    Returns:
        The option catalog's variables, plus, in developer mode, the sibling
        shell-config clone that ``ft workspace`` mounts too.
    """
    variables = option_ansible_vars(option_names)
    if DEVELOPER_MODE_OPTION in option_names:
        variables["dev_container_fortress_shell_config_developer_dir"] = str(
            common.repo_root().parent / "shell-config"
        )
    return variables


def bootstrap_host_targets(
    targets: list[HostTargetDefinition],
    *,
    ensure_ssh_keys: bool,
    check: bool,
    ask_become_pass: bool,
    options: OptionSelection | None = None,
    mode: str = "host",
) -> int:
    """Run the host bootstrap playbook for one or more configured targets.

    Args:
        targets: Host targets to bootstrap.
        ensure_ssh_keys: Whether to create managed SSH keys instead of running Ansible.
        check: Whether to run Ansible in check mode.
        ask_become_pass: Whether to pass ``-K`` to ``ansible-playbook``.
        options: Optional components to enable; resolved from the environment
            and saved config when omitted.
        mode: ``host`` for the full workstation, or ``workspace`` for the
            bootstrap floor plus Docker.

    Returns:
        Process exit code from the underlying bootstrap action.
    """
    return int(
        bootstrap_host_targets_with_result(
            targets,
            ensure_ssh_keys=ensure_ssh_keys,
            check=check,
            ask_become_pass=ask_become_pass,
            capture_recap=False,
            options=options,
            mode=mode,
        )["returncode"]
    )


def bootstrap_host_targets_with_result(
    targets: list[HostTargetDefinition],
    *,
    ensure_ssh_keys: bool,
    check: bool,
    ask_become_pass: bool,
    capture_recap: bool,
    options: OptionSelection | None = None,
    mode: str = "host",
) -> dict[str, object]:
    """Run the host bootstrap playbook and return execution metadata.

    Args:
        targets: Host targets to bootstrap.
        ensure_ssh_keys: Whether to create managed SSH keys instead of running Ansible.
        check: Whether to run Ansible in check mode.
        ask_become_pass: Whether to pass ``-K`` to ``ansible-playbook``.
        capture_recap: Whether to parse ``PLAY RECAP`` counters from the Ansible log.
        options: Optional components to enable; resolved from the environment
            and saved config when omitted.
        mode: ``host`` for the full workstation, or ``workspace`` for the
            bootstrap floor plus Docker.

    Returns:
        Execution metadata containing the bootstrap exit code and any parsed recap.
    """
    playbook_path = host_playbook_path()
    ansible_config = ansible_config_path()
    if not playbook_path.is_file():
        common.console.print(f"missing playbook: {playbook_path}")
        return {"returncode": 1, "target_recaps": {}}
    if not ansible_config.is_file():
        common.console.print(f"missing ansible config: {ansible_config}")
        return {"returncode": 1, "target_recaps": {}}
    if shutil.which("ansible-playbook") is None:
        common.console.print("ansible-playbook not found in PATH")
        return {"returncode": 1, "target_recaps": {}}

    for target in targets:
        key_path = ssh.host_ssh_private_key_path(target)
        if key_path is None:
            continue
        if ensure_ssh_keys:
            created, ensured_path = ssh.ensure_managed_host_ssh_key(target)
            if created:
                common.console.print(f"generated ssh key: {ensured_path}")
            continue
        if not key_path.exists():
            common.console.print(
                f"missing managed ssh key for {target.name}: {key_path}. "
                f"Run `ft host ssh-key {target.name}` or use --ensure-ssh-keys."
            )
            return {"returncode": 1, "target_recaps": {}}

    selection = options if options is not None else resolve_bootstrap_options(None)
    option_names = selection.names
    if mode == "workspace" and option_names:
        # The optional components are workstation extras, which a thin host
        # does not install.
        common.console.print(
            f"options: skipping {', '.join(option_names)} in workspace mode",
            highlight=False,
        )
        option_names = ()
    else:
        common.console.print(
            f"options: {', '.join(option_names) or 'none'} ({selection.source})",
            highlight=False,
        )
    inventory = build_host_inventory(
        targets,
        {"dev_container_fortress_host_mode": mode, **host_option_vars(option_names)},
    )
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".yml", delete=False
    ) as handle:
        handle.write(common.yaml_dump(inventory))
        inventory_path = Path(handle.name)

    command = ["ansible-playbook", "-i", str(inventory_path), str(playbook_path)]
    if ask_become_pass:
        command.append("-K")
    if check:
        command.append("--check")
    ansible_env = os.environ.copy()
    ansible_env["ANSIBLE_CONFIG"] = str(ansible_config)
    log_path: Path | None = None
    if capture_recap:
        with tempfile.NamedTemporaryFile(suffix=".log", delete=False) as log_handle:
            log_path = Path(log_handle.name)
        ansible_env["ANSIBLE_LOG_PATH"] = str(log_path)

    try:
        result = common.run_streaming_command(command, env=ansible_env)
        target_recaps: dict[str, dict[str, int]] = {}
        if capture_recap and log_path is not None and log_path.exists():
            target_recaps = parse_ansible_play_recap(
                log_path.read_text(encoding="utf-8", errors="replace")
            )
        return {"returncode": result.returncode, "target_recaps": target_recaps}
    finally:
        inventory_path.unlink(missing_ok=True)
        if log_path is not None:
            log_path.unlink(missing_ok=True)


def probe_ssh_target(target: HostTargetDefinition) -> tuple[bool, str]:
    """Attempt a small non-interactive SSH probe for one configured target."""
    key_path = ssh.host_ssh_private_key_path(target)
    if key_path is None:
        return False, "target does not use a managed ssh key"
    known_hosts_path = ssh.refresh_managed_known_host(target)
    command = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        "-i",
        str(key_path),
        "-p",
        str(target.port),
        f"{target.user}@{target.host}",
        "true",
    ]
    if known_hosts_path is not None:
        command[5:5] = [
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            f"UserKnownHostsFile={known_hosts_path}",
        ]
    result = common.run_command(command)
    if result.returncode == 0:
        return True, "ssh probe succeeded"
    return False, common.last_non_empty_line(
        result.stderr or result.stdout
    ) or "ssh probe failed"


def host_zsh_text(
    target: HostTargetDefinition,
    shell_command: str,
    *,
    known_hosts_path: Path | None = None,
) -> tuple[bool, str]:
    """Run one zsh login command on a local or SSH host target."""
    if target.connection == "local":
        result = common.run_command(["zsh", "-ilc", shell_command])
    else:
        key_path = ssh.host_ssh_private_key_path(target)
        if key_path is None or not key_path.is_file():
            return False, f"missing managed ssh key for {target.name}: {key_path}"
        if shutil.which("ssh") is None:
            return False, "ssh not found in PATH"
        command = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            "-i",
            str(key_path),
            "-p",
            str(target.port),
            f"{target.user}@{target.host}",
            f"zsh -ilc {shlex.quote(shell_command)}",
        ]
        if known_hosts_path is not None:
            command[5:5] = [
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                f"UserKnownHostsFile={known_hosts_path}",
            ]
        result = common.run_command(command)
    if result.returncode == 0:
        return True, result.stdout.strip()
    return False, (result.stderr or result.stdout).strip()


def validate_host_secrets_target(target: HostTargetDefinition) -> dict[str, object]:
    """Validate GPG/pass readiness for one configured host target."""
    checks: list[dict[str, str]] = []
    known_hosts_path: Path | None = None

    def add_result(*, stat: str, check: str, detail: str) -> None:
        checks.append({"stat": stat, "check": check, "detail": detail})

    if target.connection == "ssh":
        if not ensure_host_target_runtime_ready(target):
            add_result(
                stat="FAIL",
                check="runtime",
                detail="failed to prepare target runtime before secrets validation",
            )
            return {"target": target.name, "success": False, "checks": checks}
        key_path = ssh.host_ssh_private_key_path(target)
        if key_path is None or not key_path.is_file():
            add_result(
                stat="FAIL",
                check="ssh_key",
                detail=f"missing managed ssh key for {target.name}: {key_path}",
            )
            return {"target": target.name, "success": False, "checks": checks}
        try:
            known_hosts_path = ssh.refresh_managed_known_host(target)
        except typer.Exit:
            add_result(
                stat="FAIL",
                check="known_hosts",
                detail="failed to refresh managed known_hosts entry",
            )
            return {"target": target.name, "success": False, "checks": checks}

    probe_ok, probe_output = host_zsh_text(
        target,
        "print -r -- dev-fortress-zsh-ready",
        known_hosts_path=known_hosts_path,
    )
    if not probe_ok:
        add_result(
            stat="FAIL",
            check="zsh_login",
            detail=probe_output or "zsh login probe failed",
        )
        return {"target": target.name, "success": False, "checks": checks}
    add_result(
        stat="OK", check="zsh_login", detail=common.last_non_empty_line(probe_output)
    )

    for check in run_secret_readiness_checks(
        lambda command: host_zsh_text(
            target,
            command,
            known_hosts_path=known_hosts_path,
        )
    ):
        add_result(
            stat=check["stat"],
            check=check["check"],
            detail=check["detail"],
        )

    return {
        "target": target.name,
        "success": all(check["stat"] != "FAIL" for check in checks),
        "checks": checks,
    }


def validate_host_secrets_targets(
    targets: list[HostTargetDefinition],
) -> dict[str, object]:
    """Validate host-side secrets readiness across one or more targets."""
    reports = [validate_host_secrets_target(target) for target in targets]
    return {
        "success": all(bool(report["success"]) for report in reports),
        "targets": [target.name for target in targets],
        "reports": reports,
    }


def build_host_doctor_report(
    targets: list[HostTargetDefinition],
    *,
    config_path: Path,
    probe: bool,
) -> dict[str, object]:
    """Build a structured readiness report for configured host targets."""
    overall_success = True
    host_checks: list[dict[str, str]] = []
    target_checks: list[dict[str, str]] = []

    host_checks.append(
        {
            "stat": "OK",
            "check": "host_config",
            "detail": str(config_path),
        }
    )

    ansible_playbook = shutil.which("ansible-playbook")
    host_checks.append(
        {
            "stat": "OK" if ansible_playbook else "FAIL",
            "check": "ansible_playbook",
            "detail": ansible_playbook or "ansible-playbook not found in PATH",
        }
    )
    overall_success = overall_success and bool(ansible_playbook)

    ssh_command = shutil.which("ssh")
    if any(target.connection == "ssh" for target in targets):
        host_checks.append(
            {
                "stat": "OK" if ssh_command else "FAIL",
                "check": "ssh_client",
                "detail": ssh_command or "ssh not found in PATH",
            }
        )
        overall_success = overall_success and bool(ssh_command)

    for target in targets:
        if target.connection == "local":
            target_checks.append(
                {
                    "stat": "OK",
                    "check": f"{target.name}_connection",
                    "detail": "local target uses ansible_connection=local",
                }
            )
            continue

        key_path = ssh.host_ssh_private_key_path(target)
        key_present = key_path is not None and key_path.exists()
        target_checks.append(
            {
                "stat": "OK" if key_present else "FAIL",
                "check": f"{target.name}_ssh_key",
                "detail": str(key_path) if key_present else f"missing {key_path}",
            }
        )
        overall_success = overall_success and key_present

        if not probe:
            target_checks.append(
                {
                    "stat": "WARN",
                    "check": f"{target.name}_ssh_probe",
                    "detail": "skipped (use --probe to test SSH reachability)",
                }
            )
            continue
        if not ssh_command or not key_present:
            target_checks.append(
                {
                    "stat": "FAIL",
                    "check": f"{target.name}_ssh_probe",
                    "detail": "probe skipped because ssh client or key is missing",
                }
            )
            overall_success = False
            continue
        if not ensure_host_target_runtime_ready(target):
            target_checks.append(
                {
                    "stat": "FAIL",
                    "check": f"{target.name}_runtime",
                    "detail": "failed to prepare target runtime before SSH probe",
                }
            )
            overall_success = False
            continue

        probe_ok, probe_detail = probe_ssh_target(target)
        target_checks.append(
            {
                "stat": "OK" if probe_ok else "FAIL",
                "check": f"{target.name}_ssh_probe",
                "detail": probe_detail,
            }
        )
        overall_success = overall_success and probe_ok

    if not ansible_playbook:
        next_step = "install Ansible, then rerun `ft host doctor`."
    elif any(
        check["stat"] == "FAIL" and check["check"].endswith("_ssh_key")
        for check in target_checks
    ):
        next_step = "generate missing keys with `ft host ssh-key <target>` or rerun with `ft host bootstrap --ensure-ssh-keys`."
    elif probe and any(
        check["stat"] == "FAIL" and check["check"].endswith("_ssh_probe")
        for check in target_checks
    ):
        next_step = "verify SSH reachability, host addresses, and remote authorized_keys before rerunning `ft host doctor --probe`."
    else:
        next_step = "use `ft host bootstrap <target>` when the target looks ready."

    return {
        "success": overall_success,
        "config": str(config_path),
        "targets": [target.name for target in targets],
        "probe": probe,
        "host_checks": host_checks,
        "target_checks": target_checks,
        "next_step": next_step,
    }


def run_host_doctor(
    targets: list[HostTargetDefinition],
    *,
    config_path: Path,
    probe: bool,
    json_output: bool,
) -> bool:
    """Render one host readiness report for humans or agentic callers."""
    report = build_host_doctor_report(targets, config_path=config_path, probe=probe)
    if json_output:
        common.json_dump(report)
        return bool(report["success"])

    common.console.print("[bold]host checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report["host_checks"]:
        common.emit_validation_result(
            stat=str(check["stat"]),
            check=str(check["check"]),
            detail=str(check["detail"]),
        )

    common.console.print("[bold]target checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report["target_checks"]:
        common.emit_validation_result(
            stat=str(check["stat"]),
            check=str(check["check"]),
            detail=str(check["detail"]),
        )

    common.console.print(f"next: {report['next_step']}")
    return bool(report["success"])


def validate_host_target(
    target: HostTargetDefinition,
    *,
    config_path: Path,
    json_output: bool,
    ask_become_pass: bool,
) -> bool:
    """Run the standard doctor/bootstrap convergence loop for one host target."""
    results: list[dict[str, object]] = []
    success = run_host_doctor(
        [target], config_path=config_path, probe=True, json_output=json_output
    )
    results.append({"step": "doctor_probe", "success": success})

    if success:
        success = (
            bootstrap_host_targets(
                [target],
                ensure_ssh_keys=False,
                check=True,
                ask_become_pass=ask_become_pass,
            )
            == 0
        )
        results.append({"step": "bootstrap_check", "success": success})

    if success:
        success = (
            bootstrap_host_targets(
                [target],
                ensure_ssh_keys=False,
                check=False,
                ask_become_pass=ask_become_pass,
            )
            == 0
        )
        results.append({"step": "bootstrap_apply", "success": success})

    if success:
        converge_result = bootstrap_host_targets_with_result(
            [target],
            ensure_ssh_keys=False,
            check=False,
            ask_become_pass=ask_become_pass,
            capture_recap=True,
        )
        converge_success = int(converge_result["returncode"]) == 0
        target_recaps = converge_result["target_recaps"]
        recap = (
            target_recaps[target.name]
            if isinstance(target_recaps, dict) and target.name in target_recaps
            else None
        )
        recap_changed = recap["changed"] if isinstance(recap, dict) else None
        if converge_success and recap_changed is None:
            common.console.print(
                f"final bootstrap pass for {target.name} did not produce a parseable PLAY RECAP; unable to verify convergence"
            )
            converge_success = False
        if converge_success and recap_changed != 0:
            common.console.print(
                f"final bootstrap pass for {target.name} did not converge cleanly: changed={recap_changed}"
            )
            converge_success = False
        results.append(
            {
                "step": "bootstrap_converge",
                "success": converge_success,
                "changed": recap_changed,
            }
        )
        success = converge_success

    if json_output:
        common.json_dump(
            {
                "target": target.name,
                "config": str(config_path),
                "success": success,
                "steps": results,
            }
        )
    return success


def host_target_record(target: HostTargetDefinition) -> dict[str, object]:
    """Return one structured host-target record for rendering or JSON output."""
    record: dict[str, object] = {
        "name": target.name,
        "kind": target.kind,
        "connection": target.connection,
        "auth_method": target.auth_method,
        "tags": target.tags,
    }
    if target.host is not None:
        record["host"] = target.host
    if target.user is not None:
        record["user"] = target.user
    if target.connection == "ssh":
        record["port"] = target.port
    if target.ansible_python_interpreter is not None:
        record["ansible_python_interpreter"] = target.ansible_python_interpreter
    private_path = ssh.host_ssh_private_key_path(target)
    public_path = ssh.host_ssh_public_key_path(target)
    if private_path is not None:
        record["ssh_private_key"] = str(private_path)
    if public_path is not None:
        record["ssh_public_key"] = str(public_path)
    known_hosts_path = ssh.host_known_hosts_path(target)
    if known_hosts_path is not None:
        record["known_hosts"] = str(known_hosts_path)
    return record


def render_host_target_list(targets: list[HostTargetDefinition]) -> None:
    """Render a concise table of known host targets."""
    table = Table(title="Dev Fortress host targets")
    table.add_column("name", style="cyan")
    table.add_column("kind", style="white")
    table.add_column("connection", style="white")
    table.add_column("auth", style="white")
    table.add_column("address", style="white")
    table.add_column("user", style="white")
    table.add_column("tags", style="white")

    for target in targets:
        address = (
            "local" if target.connection == "local" else f"{target.host}:{target.port}"
        )
        table.add_row(
            target.name,
            target.kind,
            target.connection,
            target.auth_method,
            address,
            target.user or "-",
            ", ".join(target.tags) or "-",
        )

    common.console.print(table)


def render_host_target_details(target: HostTargetDefinition) -> None:
    """Render a detailed table for one host target."""
    table = Table(title=f"{target.name} host target", show_header=False)
    table.add_column("key", style="cyan")
    table.add_column("value", style="white")
    for key, value in host_target_record(target).items():
        if key == "tags":
            display = ", ".join(value) if value else "-"
        else:
            display = str(value)
        table.add_row(key, display)
    common.console.print(table)


def build_host_inventory(
    targets: list[HostTargetDefinition],
    group_vars: dict[str, bool | str] | None = None,
) -> dict[str, object]:
    """Return an Ansible inventory payload for one or more host targets.

    Args:
        targets: Host targets to render.
        group_vars: Variables applied to every target, such as the host mode
            and the optional-component selection.

    Returns:
        The inventory as nested dictionaries.
    """
    hosts: dict[str, dict[str, object]] = {}

    for target in targets:
        host_record: dict[str, object] = {
            "dev_fortress_target_kind": target.kind,
            "dev_fortress_target_tags": target.tags,
        }
        # Pinning the interpreter skips Ansible's discovery, which warns on
        # every run. Local targets default to the controller's uv-managed
        # Python; modules that need distro bindings, such as apt, respawn under
        # the system Python on their own.
        interpreter = target.ansible_python_interpreter
        if interpreter is None and target.connection == "local":
            interpreter = "{{ ansible_playbook_python }}"
        if interpreter is not None:
            host_record["ansible_python_interpreter"] = interpreter
        if target.connection == "local":
            host_record["ansible_connection"] = "local"
            # ansible-core 2.19+ starts each worker in a new session, which
            # hides the operator's cached sudo timestamp (tied to the terminal)
            # from local become. Keeping workers on the terminal lets
            # install.sh run the host bootstrap after one sudo prompt.
            host_record["ansible_worker_session_isolation"] = False
        else:
            host_record.update(
                {
                    "ansible_connection": "ssh",
                    "ansible_host": target.host,
                    "ansible_port": target.port,
                    "ansible_user": target.user,
                }
            )
            private_path = ssh.host_ssh_private_key_path(target)
            if private_path is not None:
                host_record["ansible_ssh_private_key_file"] = str(private_path)
            ssh_common_args = ssh.host_ansible_ssh_common_args(target)
            if ssh_common_args is not None:
                host_record["ansible_ssh_common_args"] = ssh_common_args
        hosts[target.name] = host_record

    group: dict[str, object] = {"hosts": hosts}
    if group_vars:
        group["vars"] = group_vars
    return {"all": {"children": {"dev_fortress": group}}}


def parse_ansible_play_recap(log_text: str) -> dict[str, dict[str, int]]:
    """Parse Ansible ``PLAY RECAP`` counters from one log stream.

    Args:
        log_text: Full Ansible log text.

    Returns:
        Mapping of inventory host name to recap counters.
    """
    # A later recap for the same target replaces an earlier one.
    return dict(parse_play_recaps(log_text))
