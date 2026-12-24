"""Host commands: `ft host`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ft import (
    common,
    hosts,
    infra,
    ssh,
)
from ft import interactive as selectors

host_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Model, inspect, and render SSH-oriented Dev Fortress host targets for "
        "future provisioning workflows."
    ),
)


host_secrets_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Validate host-side GPG and pass readiness using shared Dev Fortress "
        "secrets checks."
    ),
)


host_app.add_typer(host_secrets_app, name="secrets")


@host_app.callback(invoke_without_command=True)
def host_callback(context: typer.Context) -> None:
    """Render host-group help when no host subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@host_secrets_app.callback(invoke_without_command=True)
def host_secrets_callback(context: typer.Context) -> None:
    """Render host-secrets help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@host_secrets_app.command("validate")
def host_secrets_validate(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector to validate. Supports exact names, "
                "shell-style wildcards, and the alias 'all'. Defaults to all configured targets."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Validate host-side GPG/pass readiness with shared secrets checks."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_targets = (
        manifest.targets
        if target is None
        else hosts.resolve_host_targets(target, manifest)
    )
    report = hosts.validate_host_secrets_targets(resolved_targets)
    if json_output:
        common.json_dump(report)
    else:
        for target_report in report["reports"]:
            common.console.print(
                f"[bold]validating host secrets for {target_report['target']}[/bold]"
            )
            common.console.print(f"{'stat':<4} {'check':<24} detail")
            for check in target_report["checks"]:
                common.emit_validation_result(
                    stat=str(check["stat"]),
                    check=str(check["check"]),
                    detail=str(check["detail"]),
                )
    if not bool(report["success"]):
        raise typer.Exit(code=1)


@host_app.command("list")
def host_list(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector. Supports exact names, shell-style "
                "wildcards, and the alias 'all'. Defaults to all configured targets."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Path to the host target TOML config. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """List the configured Dev Fortress host targets.

    Reads hosts.toml from --config, FT_HOST_CONFIG, or the XDG default, and shows
    each target's kind, connection, address, user, and tags.

    For example, `ft host list 'dev-fortress-*'` lists only the targets whose
    names start with dev-fortress-.
    """
    resolved_path, manifest = hosts.load_host_target_manifest(config)
    resolved_targets = (
        manifest.targets
        if target is None
        else hosts.resolve_host_targets(target, manifest)
    )
    if json_output:
        common.json_dump(
            {
                "config": str(resolved_path),
                "targets": [
                    hosts.host_target_record(item) for item in resolved_targets
                ],
            }
        )
        return
    common.console.print(f"host config: {resolved_path}")
    hosts.render_host_target_list(resolved_targets)


@host_app.command("show")
def host_show(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One host target name or selector that must resolve to exactly "
                "one configured host target."
            )
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Show one configured host target in detail."""
    resolved_path, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="show"
    )
    payload = {
        "config": str(resolved_path),
        "target": hosts.host_target_record(resolved_target),
    }
    if json_output:
        common.json_dump(payload)
        return
    common.console.print(f"host config: {resolved_path}")
    hosts.render_host_target_details(resolved_target)


@host_app.command("inventory")
def host_inventory(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector for the generated inventory. Supports "
                "exact names, shell-style wildcards, and the alias 'all'. Defaults "
                "to all configured targets."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render the generated inventory as structured JSON instead of YAML.",
        ),
    ] = False,
) -> None:
    """Render a minimal Ansible inventory from the configured host targets."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_targets = (
        manifest.targets
        if target is None
        else hosts.resolve_host_targets(target, manifest)
    )
    inventory = hosts.build_host_inventory(
        resolved_targets,
        hosts.host_option_vars(hosts.resolve_bootstrap_options(None).names),
    )
    if json_output:
        common.json_dump(inventory)
        return
    typer.echo(common.yaml_dump(inventory), nl=False)


@host_app.command("import-terraform")
def host_import_terraform(
    terraform_dir: Annotated[
        Path,
        typer.Option(
            "--terraform-dir",
            show_default="infra/aws-disposable-ubuntu in the checkout",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Terraform working directory to read with `terraform output -json`. "
                "Defaults to the disposable Ubuntu stack under infra/."
            ),
        ),
    ] = infra.default_disposable_ubuntu_terraform_dir(),
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Optional host target config path. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render the import result as structured JSON instead of a table.",
        ),
    ] = False,
) -> None:
    """Import Terraform-emitted host targets into the configured hosts.toml."""
    payload = infra.import_terraform_host_targets(terraform_dir, config)
    if json_output:
        common.json_dump(payload)
        return

    table = Table(title="Terraform host import", show_header=False)
    table.add_column("key", style="cyan")
    table.add_column("value", style="white")
    table.add_row("config", str(payload["config"]))
    table.add_row("terraform_dir", str(terraform_dir))
    table.add_row(
        "imported_targets",
        ", ".join(str(name) for name in payload["imported_targets"]),
    )
    table.add_row("total_targets", str(payload["total_targets"]))
    common.console.print(table)


@host_app.command("ssh-key-path")
def host_ssh_key_path(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One host target name or selector that must resolve to exactly one "
                "configured host target."
            )
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    public: Annotated[
        bool,
        typer.Option(
            "--public",
            help="Print the public key path instead of the private key path.",
        ),
    ] = False,
) -> None:
    """Print the expected Dev Fortress-managed SSH key path for one host target."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="ssh-key-path"
    )
    output_path = (
        ssh.host_ssh_public_key_path(resolved_target)
        if public
        else ssh.host_ssh_private_key_path(resolved_target)
    )
    if output_path is None:
        raise typer.BadParameter(
            f"target {resolved_target.name!r} does not use a managed ssh key",
            param_hint="target",
        )
    typer.echo(str(output_path))


@host_app.command("ssh-config")
def host_ssh_config(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One SSH host target name or selector that must resolve to exactly "
                "one configured host target."
            )
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    host_alias: Annotated[
        str | None,
        typer.Option(
            "--host-alias",
            help="OpenSSH Host alias to render. Defaults to the target name.",
        ),
    ] = None,
    install: Annotated[
        bool,
        typer.Option(
            "--install",
            help="Write the rendered block to the managed Dev Fortress SSH include file.",
        ),
    ] = False,
    ensure_include: Annotated[
        bool,
        typer.Option(
            "--ensure-include",
            help="Ensure ~/.ssh/config includes the managed Dev Fortress SSH config file.",
        ),
    ] = False,
    windows: Annotated[
        bool,
        typer.Option(
            "--windows",
            help=(
                "Install for Windows OpenSSH from WSL by exporting key material "
                "and rendering Windows paths."
            ),
        ),
    ] = False,
    windows_ssh_dir: Annotated[
        Path | None,
        typer.Option(
            "--windows-ssh-dir",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Windows .ssh directory as seen from WSL, such as "
                "/mnt/c/Users/name/.ssh. Defaults to Windows USERPROFILE."
            ),
        ),
    ] = None,
    include_path: Annotated[
        Path | None,
        typer.Option(
            "--include-path",
            dir_okay=False,
            resolve_path=True,
            help="Managed SSH config include file to write or reference.",
        ),
    ] = None,
    ssh_config_path: Annotated[
        Path | None,
        typer.Option(
            "--ssh-config-path",
            dir_okay=False,
            resolve_path=True,
            help="Primary SSH config file to update when --ensure-include is used.",
        ),
    ] = None,
) -> None:
    """Render or install an OpenSSH config block for one host target.

    Prints the block by default. --install writes it to the managed Dev Fortress
    include file, and --ensure-include adds that file to ~/.ssh/config, so ssh and
    VS Code Remote-SSH reach the target by name.

    For example, `ft host ssh-config dev-fortress-ubuntu --install --ensure-include`
    lets `ssh dev-fortress-ubuntu` connect.
    """
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="ssh-config"
    )
    effective_include_path = include_path or ssh.default_dev_fortress_ssh_include_path()
    effective_ssh_config_path = ssh_config_path or ssh.default_ssh_config_path()
    identity_file = None
    known_hosts_file = None
    if windows:
        effective_windows_ssh_dir = windows_ssh_dir or ssh.default_windows_ssh_dir()
        effective_include_path = (
            include_path
            or effective_windows_ssh_dir / "config.d" / "dev-container-fortress"
        )
        effective_ssh_config_path = (
            ssh_config_path or effective_windows_ssh_dir / "config"
        )
        windows_private_key_path, windows_known_hosts_path = (
            ssh.export_host_ssh_material_for_windows(
                resolved_target,
                windows_ssh_dir=effective_windows_ssh_dir,
            )
        )
        identity_file = ssh.windows_openssh_path(windows_private_key_path)
        if windows_known_hosts_path is not None:
            known_hosts_file = ssh.windows_openssh_path(windows_known_hosts_path)

    if install:
        written_path = ssh.install_host_ssh_config(
            resolved_target,
            host_alias=host_alias,
            include_path=effective_include_path,
            identity_file=identity_file,
            known_hosts_file=known_hosts_file,
        )
        common.console.print(f"wrote ssh config include: {written_path}")
    else:
        typer.echo(
            ssh.render_host_ssh_config(
                resolved_target,
                host_alias=host_alias,
                identity_file=identity_file,
                known_hosts_file=known_hosts_file,
            )
        )
    if ensure_include:
        ssh.ensure_ssh_config_include(
            config_path=effective_ssh_config_path,
            include_path=effective_include_path,
            include_target=(
                ssh.windows_openssh_path(effective_include_path) if windows else None
            ),
        )
        common.console.print(f"ensured ssh config include: {effective_ssh_config_path}")


@host_app.command("ssh-key")
def host_ssh_key(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One host target name or selector that must resolve to exactly one "
                "configured host target."
            )
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
) -> None:
    """Ensure the expected managed SSH key exists for one SSH host target."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="ssh-key"
    )
    created, key_path = ssh.ensure_managed_host_ssh_key(resolved_target)
    if created:
        common.console.print(f"generated ssh key: {key_path}")
    else:
        common.console.print(f"ssh key already present: {key_path}")


@host_app.command("ssh-key-enroll")
def host_ssh_key_enroll(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One SSH host target name or selector that must resolve to exactly "
                "one configured host target."
            )
        ),
    ],
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
) -> None:
    """Enroll one managed public key into the remote authorized_keys file."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target,
        manifest,
        command_name="ssh-key-enroll",
    )
    public_key_path = ssh.enroll_managed_host_ssh_key(resolved_target)
    common.console.print(
        f"enrolled public key for {resolved_target.name}: {public_key_path}"
    )


@host_app.command("ssh")
def host_ssh(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional SSH host target name or selector that must resolve to "
                "exactly one configured host target."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    remote_command: Annotated[
        list[str] | None,
        typer.Argument(
            help="Optional command to run on the target instead of a shell; put it after --.",
        ),
    ] = None,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Interactively choose one SSH host target.",
        ),
    ] = False,
) -> None:
    """Open an SSH session on one target, or run one command there.

    For example, `ft host ssh dev-fortress-ec2-dev -- uname -a` runs `uname -a`
    and exits with its status.
    """
    _, manifest = hosts.load_host_target_manifest(config)
    if interactive:
        candidate_targets = (
            [
                target_definition
                for target_definition in manifest.targets
                if target_definition.connection == "ssh"
            ]
            if target is None
            else hosts.resolve_host_targets(target, manifest)
        )
        resolved_target = selectors.interactive_select_single_host_target(
            candidate_targets, command_name="ssh"
        )
    else:
        if target is None:
            common.console.print("target is required unless --interactive is used")
            raise typer.Exit(code=2)
        resolved_target = hosts.resolve_single_host_target(
            target, manifest, command_name="ssh"
        )
    raise typer.Exit(code=hosts.ssh_single_host_target(resolved_target, remote_command))


@host_app.command("doctor")
def host_doctor(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector to inspect. Supports exact names, "
                "shell-style wildcards, and the alias 'all'. Defaults to all configured targets."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    probe: Annotated[
        bool,
        typer.Option(
            "--probe",
            help="Attempt a small non-interactive SSH probe for SSH targets.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Interactively choose one or more host targets to inspect.",
        ),
    ] = False,
) -> None:
    """Inspect host-target readiness before attempting bootstrap.

    Checks this machine and each selected target and changes nothing. Add --probe
    to open a short non-interactive SSH connection to each SSH target.

    For example, `ft host doctor dev-fortress-ubuntu --probe` checks the Ubuntu
    container target and confirms that it accepts SSH.
    """
    resolved_path, manifest = hosts.load_host_target_manifest(config)
    if interactive:
        candidate_targets = (
            manifest.targets
            if target is None
            else hosts.resolve_host_targets(target, manifest)
        )
        resolved_targets = selectors.interactive_select_host_targets(candidate_targets)
    else:
        resolved_targets = (
            manifest.targets
            if target is None
            else hosts.resolve_host_targets(target, manifest)
        )
    if not hosts.run_host_doctor(
        resolved_targets,
        config_path=resolved_path,
        probe=probe,
        json_output=json_output,
    ):
        raise typer.Exit(code=1)


@host_app.command("validate")
def host_validate(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector to validate. Supports exact names, "
                "shell-style wildcards, and the alias 'all'."
            ),
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Interactively choose one or more host targets to validate.",
        ),
    ] = False,
    ask_become_pass: Annotated[
        bool,
        typer.Option(
            "--ask-become-pass",
            "-K",
            help="Pass --ask-become-pass through to ansible-playbook during bootstrap stages.",
        ),
    ] = False,
) -> None:
    """Run the standard doctor/bootstrap convergence loop for one or more host targets.

    Runs four stages per target and stops at the first failure: a doctor check
    with --probe, a bootstrap in check mode, a real bootstrap, and a second
    bootstrap that must report no changes.

    For example, `ft host validate dev-fortress-ubuntu` proves that the Ubuntu
    container target converges and stays converged.
    """
    resolved_path, manifest = hosts.load_host_target_manifest(config)
    if interactive:
        candidate_targets = (
            manifest.targets
            if target is None
            else hosts.resolve_host_targets(target, manifest)
        )
        resolved_targets = selectors.interactive_select_host_targets(candidate_targets)
    else:
        if target is None:
            common.console.print("target is required unless --interactive is used")
            raise typer.Exit(code=2)
        resolved_targets = hosts.resolve_host_targets(target, manifest)
    results: list[dict[str, object]] = []
    success = True
    for resolved_target in resolved_targets:
        target_success = hosts.validate_host_target(
            resolved_target,
            config_path=resolved_path,
            json_output=False,
            ask_become_pass=ask_become_pass,
        )
        results.append({"target": resolved_target.name, "success": target_success})
        success = success and target_success

    if json_output:
        common.json_dump(
            {
                "config": str(resolved_path),
                "targets": results,
                "success": success,
            }
        )
    if not success:
        raise typer.Exit(code=1)


@host_app.command("bootstrap")
def host_bootstrap(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional host target selector to bootstrap. Supports exact names, "
                "shell-style wildcards, and the alias 'all'. Defaults to all configured targets."
            )
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=False,
            dir_okay=False,
            resolve_path=True,
            help="Path to the host target TOML config.",
        ),
    ] = None,
    ensure_ssh_keys: Annotated[
        bool,
        typer.Option(
            "--ensure-ssh-keys",
            help="Generate missing managed SSH keys for SSH targets before bootstrap.",
        ),
    ] = False,
    check: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Run ansible-playbook in check mode.",
        ),
    ] = False,
    ask_become_pass: Annotated[
        bool,
        typer.Option(
            "--ask-become-pass",
            "-K",
            help="Pass --ask-become-pass through to ansible-playbook.",
        ),
    ] = False,
    options: Annotated[
        list[str] | None,
        typer.Option(
            "--options",
            help=(
                "Optional components for this run, comma-separated or repeated, "
                "or 'none'. Overrides DEV_CONTAINER_FORTRESS_OPTIONS and the saved "
                "selection; see `ft options`."
            ),
        ),
    ] = None,
    mode: Annotated[
        str,
        typer.Option(
            "--mode",
            help=(
                "host converges the full workstation; workspace stops at the "
                "bootstrap floor plus Docker, for a thin host that runs a "
                "daily-driver workspace, and skips the optional components."
            ),
        ),
    ] = "host",
) -> None:
    """Run the thin inventory-driven host bootstrap playbook for one or more targets.

    Renders an Ansible inventory from hosts.toml and runs the bootstrap playbook
    on the selected targets. --check previews the changes, and --mode workspace
    stops at the bootstrap floor plus Docker.

    For example, `ft host bootstrap localhost --check -K` previews converging this
    machine and prompts for the sudo password first.
    """
    if mode not in hosts.HOST_BOOTSTRAP_MODES:
        raise typer.BadParameter(
            f"unknown mode: {mode!r} (expected {' or '.join(hosts.HOST_BOOTSTRAP_MODES)})",
            param_hint="--mode",
        )
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_targets = (
        manifest.targets
        if target is None
        else hosts.resolve_host_targets(target, manifest)
    )
    raise typer.Exit(
        code=hosts.bootstrap_host_targets(
            resolved_targets,
            ensure_ssh_keys=ensure_ssh_keys,
            check=check,
            ask_become_pass=ask_become_pass,
            options=hosts.resolve_bootstrap_options(options),
            mode=mode,
        )
    )
