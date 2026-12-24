"""Remote development host commands: `ft deploy`."""

from __future__ import annotations

import shlex
import shutil
from pathlib import Path
from typing import Annotated

import typer

from ft import (
    common,
    hosts,
    ssh,
    workspaces,
)
from ft.models import (
    HostTargetDefinition,
)

deploy_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Prepare remote Dev Fortress development hosts and run remote validation "
        "commands."
    ),
)


DEFAULT_DEPLOY_WORKSPACE_PARENT = "~/workspaces/tboss"


DEFAULT_DEPLOY_REMOTE_ROOT = DEFAULT_DEPLOY_WORKSPACE_PARENT


DEPLOY_RSYNC_EXCLUDES = (
    ".git",
    ".venv",
    ".cache",
    ".local",
    ".pytest_cache",
    ".ruff_cache",
    ".terraform",
    "terraform.tfstate",
    "terraform.tfstate.backup",
    "__pycache__",
    "*.pyc",
    ".DS_Store",
    ".zsh_history",
    "uv.lock.*",
)


@deploy_app.callback(invoke_without_command=True)
def deploy_callback(context: typer.Context) -> None:
    """Render deploy-group help when no deploy subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


def _remote_deploy_path(remote_root: str, checkout_name: str) -> str:
    """Return a remote checkout path under the deploy root."""
    normalized_root = remote_root.rstrip("/")
    if not normalized_root:
        raise typer.BadParameter(
            "remote root must not be empty",
            param_hint="--remote-root",
        )
    if any(character.isspace() for character in normalized_root):
        raise typer.BadParameter(
            "remote root paths with whitespace are not supported yet",
            param_hint="--remote-root",
        )
    if any(character in normalized_root for character in ("'", '"', "\\", "`", "$")):
        raise typer.BadParameter(
            "remote root contains unsupported shell metacharacters",
            param_hint="--remote-root",
        )
    return f"{normalized_root}/{checkout_name}"


def _deploy_target_remote(target: HostTargetDefinition) -> str:
    """Return the rsync/ssh remote target string for one host target."""
    return f"{target.user}@{target.host}"


def _deploy_ssh_transport(target: HostTargetDefinition) -> str:
    """Return the SSH transport string passed to rsync."""
    return shlex.join(ssh.host_ssh_base_command(target))


def _deploy_rsync_command(
    *,
    source: Path,
    target: HostTargetDefinition,
    remote_path: str,
    dry_run: bool,
    delete: bool,
) -> list[str]:
    """Build the one-way rsync command for one local checkout."""
    command = [
        "rsync",
        "-az",
        "--human-readable",
        "--itemize-changes",
    ]
    if dry_run:
        command.append("--dry-run")
    if delete:
        command.append("--delete")
    for pattern in DEPLOY_RSYNC_EXCLUDES:
        command.extend(["--exclude", pattern])
    command.extend(
        [
            "-e",
            _deploy_ssh_transport(target),
            f"{source}/",
            f"{_deploy_target_remote(target)}:{remote_path}/",
        ]
    )
    return command


def _run_deploy_remote_command(
    target: HostTargetDefinition,
    shell_command: str,
    *,
    quiet: bool = False,
) -> int:
    """Run one remote shell command through the target's managed SSH transport."""
    command = [
        *ssh.host_ssh_base_command(target),
        _deploy_target_remote(target),
        shell_command,
    ]
    if quiet:
        return common.run_command(command).returncode
    return common.run_streaming_command(command).returncode


def _deploy_shell_config_checkout(
    shell_config_checkout: Path | None,
    *,
    skip_shell_config: bool,
) -> Path | None:
    """Resolve the optional shell-config checkout for deploy sync."""
    if skip_shell_config:
        return None
    resolved = workspaces.workspace_runtime_shell_config_checkout(shell_config_checkout)
    if resolved is None:
        raise typer.BadParameter(
            (
                "no shell-config checkout found; keep shell-config as a sibling "
                "checkout, pass --shell-config-checkout, or use --skip-shell-config"
            ),
            param_hint="--shell-config-checkout",
        )
    return resolved


def _deploy_clone_or_update_snippet(
    *,
    repo_url: str,
    branch: str,
    remote_path: str,
) -> str:
    """Return a remote shell snippet that clones or updates one checkout."""
    quoted_path = common.remote_shell_quote(remote_path)
    quoted_url = shlex.quote(repo_url)
    quoted_branch = shlex.quote(branch)
    return (
        f"if [ -d {quoted_path}/.git ]; then "
        f"git -C {quoted_path} fetch --prune && "
        f"git -C {quoted_path} checkout {quoted_branch} && "
        f"git -C {quoted_path} pull --ff-only; "
        f"else "
        f"git clone --branch {quoted_branch} {quoted_url} {quoted_path}; "
        "fi"
    )


def _init_deploy_checkouts(
    target: HostTargetDefinition,
    *,
    workspace_parent: str,
    dev_repo_url: str,
    dev_branch: str,
    shell_config_repo_url: str,
    shell_config_branch: str,
    skip_shell_config: bool,
    quiet: bool = False,
) -> dict[str, object]:
    """Clone or update Dev Fortress development checkouts on one remote target."""
    if target.connection != "ssh":
        raise typer.BadParameter(
            f"target {target.name!r} does not use ssh transport",
            param_hint="target",
        )
    if not hosts.ensure_host_target_runtime_ready(target):
        common.console.print(
            f"failed to prepare runtime for {target.name} before deploy"
        )
        raise typer.Exit(code=1)

    dev_remote_path = _remote_deploy_path(workspace_parent, "dev-container-fortress")
    shell_remote_path = _remote_deploy_path(workspace_parent, "shell-config")
    mkdir_command = "mkdir -p -- " + common.remote_shell_quote(workspace_parent)
    if _run_deploy_remote_command(target, mkdir_command, quiet=quiet) != 0:
        raise typer.Exit(code=1)

    clone_plan = [
        ("dev-container-fortress", dev_repo_url, dev_branch, dev_remote_path),
    ]
    if not skip_shell_config:
        clone_plan.append(
            (
                "shell-config",
                shell_config_repo_url,
                shell_config_branch,
                shell_remote_path,
            )
        )

    reports: list[dict[str, object]] = []
    success = True
    for name, repo_url, branch, remote_path in clone_plan:
        if not quiet:
            common.console.print(f"[bold]initializing {name}[/bold]")
        result_code = _run_deploy_remote_command(
            target,
            _deploy_clone_or_update_snippet(
                repo_url=repo_url,
                branch=branch,
                remote_path=remote_path,
            ),
            quiet=quiet,
        )
        success = success and result_code == 0
        reports.append(
            {
                "name": name,
                "repo_url": repo_url,
                "branch": branch,
                "remote_path": remote_path,
                "returncode": result_code,
            }
        )

    return {
        "success": success,
        "target": target.name,
        "workspace_parent": workspace_parent,
        "checkouts": reports,
    }


def _sync_deploy_checkouts(
    target: HostTargetDefinition,
    *,
    remote_root: str,
    shell_config_checkout: Path | None,
    skip_shell_config: bool,
    dry_run: bool,
    delete: bool,
    quiet: bool = False,
) -> dict[str, object]:
    """Synchronize local Dev Fortress checkouts to one remote target."""
    if target.connection != "ssh":
        raise typer.BadParameter(
            f"target {target.name!r} does not use ssh transport",
            param_hint="target",
        )
    if shutil.which("rsync") is None:
        common.console.print("rsync not found in PATH")
        raise typer.Exit(code=1)
    if not hosts.ensure_host_target_runtime_ready(target):
        common.console.print(
            f"failed to prepare runtime for {target.name} before deploy"
        )
        raise typer.Exit(code=1)

    dev_remote_path = _remote_deploy_path(remote_root, "dev-container-fortress")
    shell_remote_path = _remote_deploy_path(remote_root, "shell-config")
    resolved_shell_config = _deploy_shell_config_checkout(
        shell_config_checkout,
        skip_shell_config=skip_shell_config,
    )

    mkdir_paths = [common.remote_shell_quote(dev_remote_path)]
    if resolved_shell_config is not None:
        mkdir_paths.append(common.remote_shell_quote(shell_remote_path))
    mkdir_command = "mkdir -p -- " + " ".join(mkdir_paths)
    if _run_deploy_remote_command(target, mkdir_command, quiet=quiet) != 0:
        raise typer.Exit(code=1)

    sync_plan: list[tuple[str, Path, str]] = [
        ("dev-container-fortress", common.repo_root(), dev_remote_path),
    ]
    if resolved_shell_config is not None:
        sync_plan.append(("shell-config", resolved_shell_config, shell_remote_path))

    reports: list[dict[str, object]] = []
    success = True
    for name, source, remote_path in sync_plan:
        if not quiet:
            common.console.print(f"[bold]syncing {name}[/bold]")
        command = _deploy_rsync_command(
            source=source,
            target=target,
            remote_path=remote_path,
            dry_run=dry_run,
            delete=delete,
        )
        result = (
            common.run_command(command)
            if quiet
            else common.run_streaming_command(command)
        )
        success = success and result.returncode == 0
        reports.append(
            {
                "name": name,
                "source": str(source),
                "remote_path": remote_path,
                "returncode": result.returncode,
            }
        )

    return {
        "success": success,
        "target": target.name,
        "remote_root": remote_root,
        "dry_run": dry_run,
        "delete": delete,
        "checkouts": reports,
    }


def _deploy_exec_command(
    target: HostTargetDefinition,
    *,
    remote_root: str,
    command: list[str],
) -> int:
    """Run one command from the mirrored remote Dev Fortress checkout."""
    if target.connection != "ssh":
        raise typer.BadParameter(
            f"target {target.name!r} does not use ssh transport",
            param_hint="target",
        )
    if not hosts.ensure_host_target_runtime_ready(target):
        common.console.print(
            f"failed to prepare runtime for {target.name} before deploy"
        )
        return 1
    remote_dev_path = _remote_deploy_path(remote_root, "dev-container-fortress")
    inner_command = shlex.join(command or ["pwd"])
    shell_command = (
        f"cd {common.remote_shell_quote(remote_dev_path)} && {inner_command}"
    )
    return _run_deploy_remote_command(target, shell_command)


@deploy_app.command("init")
def deploy_init(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One SSH host target to initialize as a Git-backed development "
                "host, such as dev-fortress-ec2-dev."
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
    workspace_parent: Annotated[
        str,
        typer.Option(
            "--workspace-parent",
            "--remote-root",
            help="Remote parent directory that receives Git checkouts.",
        ),
    ] = DEFAULT_DEPLOY_WORKSPACE_PARENT,
    dev_repo_url: Annotated[
        str,
        typer.Option(
            "--dev-repo-url",
            help="Git URL for the dev-container-fortress checkout.",
        ),
    ] = common.DEFAULT_DEV_CONTAINER_FORTRESS_REPO_URL,
    dev_branch: Annotated[
        str,
        typer.Option(
            "--dev-branch",
            help="Git branch to checkout for dev-container-fortress.",
        ),
    ] = "main",
    shell_config_repo_url: Annotated[
        str,
        typer.Option(
            "--shell-config-repo-url",
            help="Git URL for the shell-config checkout.",
        ),
    ] = common.DEFAULT_SHELL_CONFIG_REPO_URL,
    shell_config_branch: Annotated[
        str,
        typer.Option(
            "--shell-config-branch",
            help="Git branch to checkout for shell-config.",
        ),
    ] = "main",
    skip_shell_config: Annotated[
        bool,
        typer.Option(
            "--skip-shell-config",
            help="Only initialize dev-container-fortress and skip shell-config.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Clone or update development checkouts on one remote SSH target."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="deploy init"
    )
    report = _init_deploy_checkouts(
        resolved_target,
        workspace_parent=workspace_parent,
        dev_repo_url=dev_repo_url,
        dev_branch=dev_branch,
        shell_config_repo_url=shell_config_repo_url,
        shell_config_branch=shell_config_branch,
        skip_shell_config=skip_shell_config,
        quiet=json_output,
    )
    if json_output:
        common.json_dump(report)
    elif bool(report["success"]):
        common.console.print(
            f"initialized {resolved_target.name} -> {workspace_parent}"
        )
    if not bool(report["success"]):
        raise typer.Exit(code=1)


@deploy_app.command("sync")
def deploy_sync(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One SSH host target to mirror local checkouts to, such as "
                "dev-fortress-ec2-dev."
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
    remote_root: Annotated[
        str,
        typer.Option(
            "--remote-root",
            help=(
                "Legacy remote root that receives mirrored dev-container-fortress "
                "and shell-config checkouts."
            ),
        ),
    ] = DEFAULT_DEPLOY_REMOTE_ROOT,
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Local shell-config checkout to mirror. Defaults to sibling "
                "../shell-config when present."
            ),
        ),
    ] = None,
    skip_shell_config: Annotated[
        bool,
        typer.Option(
            "--skip-shell-config",
            help="Only mirror dev-container-fortress and skip shell-config.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Show rsync changes without writing remote files.",
        ),
    ] = False,
    delete: Annotated[
        bool,
        typer.Option(
            "--delete/--no-delete",
            help="Delete remote files that no longer exist in the local checkouts.",
        ),
    ] = True,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Mirror local Dev Fortress checkouts to one remote SSH target."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="deploy sync"
    )
    report = _sync_deploy_checkouts(
        resolved_target,
        remote_root=remote_root,
        shell_config_checkout=shell_config_checkout,
        skip_shell_config=skip_shell_config,
        dry_run=dry_run,
        delete=delete,
        quiet=json_output,
    )
    if json_output:
        common.json_dump(report)
    elif bool(report["success"]):
        common.console.print(f"synced {resolved_target.name} -> {remote_root}")
    if not bool(report["success"]):
        raise typer.Exit(code=1)


@deploy_app.command("exec")
def deploy_exec(
    target: Annotated[
        str,
        typer.Argument(help="One SSH host target that already has remote checkouts."),
    ],
    command: Annotated[
        list[str] | None,
        typer.Argument(
            help=(
                "Command to run from the remote dev-container-fortress checkout. "
                "Use `--` before commands with flags."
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
    remote_root: Annotated[
        str,
        typer.Option(
            "--workspace-parent",
            "--remote-root",
            help="Remote parent directory that contains the Git checkouts.",
        ),
    ] = DEFAULT_DEPLOY_WORKSPACE_PARENT,
) -> None:
    """Run one command from the remote Dev Fortress checkout."""
    _, manifest = hosts.load_host_target_manifest(config)
    resolved_target = hosts.resolve_single_host_target(
        target, manifest, command_name="deploy exec"
    )
    raise typer.Exit(
        code=_deploy_exec_command(
            resolved_target,
            remote_root=remote_root,
            command=list(command or []),
        )
    )
