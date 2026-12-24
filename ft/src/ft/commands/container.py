"""Test container commands: `ft container`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from ft import (
    common,
    containers,
)
from ft.container_targets import KNOWN_CONTAINER_TARGETS
from ft.reports import (
    ContainerValidationReport,
    ContainerValidationSummary,
)

container_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Operate and validate Dev Fortress disposable container targets for "
        "human and future agentic workflows."
    ),
)


@container_app.callback(invoke_without_command=True)
def container_callback(context: typer.Context) -> None:
    """Render container-group help when no container subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@container_app.command("validate")
def container_validate(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "Target selector for disposable test containers. Supports exact "
                "names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ],
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for agentic or automated validation consumers.",
        ),
    ] = False,
) -> None:
    """Validate shell, prompt, PATH, and core toolchain state for one or more targets.

    Runs the checks inside each container and exits non-zero when any check
    fails. --json prints the reports for automation.

    For example, `ft container validate all` checks every test container after a
    build.
    """
    resolved_targets = containers.resolve_container_targets(target)
    reports: list[ContainerValidationReport] = []

    for resolved_target in resolved_targets:
        report = containers.validate_single_container_target(resolved_target)
        reports.append(report)
        if not json_output:
            common.console.print(f"[bold]validating {resolved_target}[/bold]")
            common.console.print(f"{'stat':<4} {'check':<24} detail")
            for check in report.checks:
                common.emit_validation_result(
                    stat=check.stat,
                    check=check.check,
                    detail=check.detail,
                )

    summary = ContainerValidationSummary(
        success=all(report.success for report in reports),
        targets=resolved_targets,
        reports=reports,
    )
    if json_output:
        common.json_dump(summary.model_dump())

    if not summary.success:
        raise typer.Exit(code=1)


@container_app.command("build")
def container_build(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "Target selector for disposable container image builds. Supports "
                "exact names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ],
    shell_config_source: Annotated[
        str,
        typer.Option(
            "--shell-config-source",
            help=(
                "Choose whether the image installs shell-config from GitHub or "
                "from a staged repo-local checkout."
            ),
        ),
    ] = "github",
    shell_config_repo_url: Annotated[
        str,
        typer.Option(
            "--shell-config-repo-url",
            help="GitHub repository URL to clone when using --shell-config-source github.",
        ),
    ] = "https://github.com/GrndZero101/shell-config.git",
    shell_config_branch: Annotated[
        str,
        typer.Option(
            "--shell-config-branch",
            help="Git branch to clone when using --shell-config-source github.",
        ),
    ] = "main",
    shell_config_local_dir: Annotated[
        str | None,
        typer.Option(
            "--shell-config-local-dir",
            help=(
                "Repo-relative staged shell-config path inside the Docker build "
                "context when using --shell-config-source local."
            ),
        ),
    ] = None,
    shell_config_stage_from: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-stage-from",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Absolute host checkout to stage into the repo build context "
                "before a local shell-config build."
            ),
        ),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option(
            "--no-cache",
            help=(
                "Disable Docker build cache for this build. Useful when a "
                "moving Git branch appears stale under buildx."
            ),
        ),
    ] = False,
) -> None:
    """Build one or more disposable container images for local testing.

    Each image installs shell-config from GitHub main by default; the
    --shell-config-* options build from another branch or a local checkout.

    For example, `ft container build all` builds the Ubuntu, Alpine, and Arch
    images.
    """
    resolved_targets = containers.resolve_container_targets(target)
    overall_success = True

    for resolved_target in resolved_targets:
        common.console.print(f"[bold]building {resolved_target}[/bold]")
        target_success = containers.build_single_container_target(
            resolved_target,
            shell_config_source=shell_config_source,
            shell_config_repo_url=shell_config_repo_url,
            shell_config_branch=shell_config_branch,
            shell_config_local_dir=shell_config_local_dir,
            shell_config_stage_from=shell_config_stage_from,
            no_cache=no_cache,
        )
        overall_success = overall_success and target_success

    if not overall_success:
        raise typer.Exit(code=1)


@container_app.command("status")
def container_status(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional target selector for managed disposable containers. "
                "Supports exact names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ] = None,
) -> None:
    """Show Docker status for one or more managed disposable container targets.

    Shows each target's container, image, and state. With no target, it shows
    every known target.

    For example, `ft container status` shows the Ubuntu, Alpine, and Arch test
    containers at a glance.
    """
    resolved_targets = (
        list(KNOWN_CONTAINER_TARGETS)
        if target is None
        else containers.resolve_container_targets(target)
    )
    containers.render_container_status(resolved_targets)


@container_app.command("up")
def container_up(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "Target selector for disposable containers to start. Supports "
                "exact names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ],
) -> None:
    """Start or replace one or more disposable container targets.

    Builds a missing image, removes any existing container for the target, and
    starts a fresh one. `ft container enter` keeps an existing container instead.

    For example, `ft container up ubuntu` starts a clean Ubuntu test container.
    """
    resolved_targets = containers.resolve_container_targets(target)
    overall_success = True

    for resolved_target in resolved_targets:
        common.console.print(f"[bold]starting {resolved_target}[/bold]")
        target_success = containers.up_single_container_target(resolved_target)
        overall_success = overall_success and target_success

    if not overall_success:
        raise typer.Exit(code=1)


@container_app.command("down")
def container_down(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "Target selector for disposable containers to remove. Supports "
                "exact names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ],
) -> None:
    """Stop and remove one or more disposable container targets.

    The images stay, so `ft container up` starts again without a build, and
    `ft container reset` removes the images as well.

    For example, `ft container down all` removes every test container.
    """
    resolved_targets = containers.resolve_container_targets(target)
    overall_success = True

    for resolved_target in resolved_targets:
        common.console.print(f"[bold]removing {resolved_target}[/bold]")
        target_success = containers.down_single_container_target(resolved_target)
        overall_success = overall_success and target_success

    if not overall_success:
        raise typer.Exit(code=1)


@container_app.command("reset")
def container_reset(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "Target selector for disposable containers and images to remove. "
                "Supports exact names, shell-style wildcards, and the alias 'all'."
            )
        ),
    ],
) -> None:
    """Remove one or more disposable container targets and their tagged images."""
    resolved_targets = containers.resolve_container_targets(target)
    overall_success = True

    for resolved_target in resolved_targets:
        common.console.print(f"[bold]resetting {resolved_target}[/bold]")
        target_success = containers.reset_single_container_target(resolved_target)
        overall_success = overall_success and target_success

    if not overall_success:
        raise typer.Exit(code=1)


@container_app.command("logs")
def container_logs(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One target name or selector that must resolve to exactly one "
                "managed disposable container."
            )
        ),
    ],
) -> None:
    """Follow logs for one managed disposable container target."""
    resolved_target = containers.resolve_single_container_target(
        target, command_name="logs"
    )
    raise typer.Exit(code=containers.logs_single_container_target(resolved_target))


@container_app.command("exec")
def container_exec(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One target name or selector that must resolve to exactly one "
                "managed disposable container."
            )
        ),
    ],
    command: Annotated[
        list[str] | None,
        typer.Argument(
            help=(
                "Optional command to run inside the container. When omitted, a small "
                "identity command runs. Use `--` before the inner command if it has its "
                "own flags, for example: `ft container exec ubuntu -- zsh -lc 'echo $TERM'`."
            ),
        ),
    ] = None,
) -> None:
    """Run one command inside one managed disposable container target.

    The container must already be running. With no command, it prints the user,
    home directory, and shell-config profile. Put `--` before a command that has
    its own flags.

    For example, `ft container exec arch -- uname -a` prints the kernel details
    seen inside the Arch container.
    """
    resolved_target = containers.resolve_single_container_target(
        target, command_name="exec"
    )
    raise typer.Exit(
        code=containers.exec_single_container_target(
            resolved_target, list(command or [])
        )
    )


@container_app.command("shell")
def container_shell(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One target name or selector that must resolve to exactly one "
                "managed disposable container."
            )
        ),
    ],
) -> None:
    """Open one interactive zsh login shell in one managed disposable container target."""
    resolved_target = containers.resolve_single_container_target(
        target, command_name="shell"
    )
    raise typer.Exit(code=containers.shell_single_container_target(resolved_target))


@container_app.command("refresh")
def container_refresh(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One target name or selector that must resolve to exactly one "
                "managed disposable container."
            )
        ),
    ],
    shell_config_source: Annotated[
        str,
        typer.Option(
            "--shell-config-source",
            help=(
                "Choose whether the image installs shell-config from GitHub or "
                "from a staged repo-local checkout."
            ),
        ),
    ] = "github",
    shell_config_repo_url: Annotated[
        str,
        typer.Option(
            "--shell-config-repo-url",
            help="GitHub repository URL to clone when using --shell-config-source github.",
        ),
    ] = "https://github.com/GrndZero101/shell-config.git",
    shell_config_branch: Annotated[
        str,
        typer.Option(
            "--shell-config-branch",
            help="Git branch to clone when using --shell-config-source github.",
        ),
    ] = "main",
    shell_config_local_dir: Annotated[
        str | None,
        typer.Option(
            "--shell-config-local-dir",
            help=(
                "Repo-relative staged shell-config path inside the Docker build "
                "context when using --shell-config-source local."
            ),
        ),
    ] = None,
    shell_config_stage_from: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-stage-from",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Absolute host checkout to stage into the repo build context "
                "before a local shell-config build."
            ),
        ),
    ] = None,
    no_cache: Annotated[
        bool,
        typer.Option(
            "--no-cache",
            help=(
                "Disable Docker build cache for this refresh. Useful when a "
                "moving Git branch appears stale under buildx."
            ),
        ),
    ] = False,
) -> None:
    """Rebuild one target image and replace its managed disposable container.

    Runs `ft container build` and then `ft container up` for one target, with the
    same shell-config build options.

    For example, `ft container refresh ubuntu --no-cache` rebuilds the Ubuntu image
    from scratch and starts a fresh container.
    """
    resolved_target = containers.resolve_single_container_target(
        target, command_name="refresh"
    )
    if not containers.refresh_single_container_target(
        resolved_target,
        shell_config_source=shell_config_source,
        shell_config_repo_url=shell_config_repo_url,
        shell_config_branch=shell_config_branch,
        shell_config_local_dir=shell_config_local_dir,
        shell_config_stage_from=shell_config_stage_from,
        no_cache=no_cache,
    ):
        raise typer.Exit(code=1)


@container_app.command("enter")
def container_enter(
    target: Annotated[
        str,
        typer.Argument(
            help=(
                "One target name or selector that must resolve to exactly one "
                "managed disposable container."
            )
        ),
    ],
) -> None:
    """Ensure one target is ready, then open an interactive shell inside it.

    Reuses a running container, starts a stopped one, and creates one only when
    it is missing, so state inside the container survives. `ft container refresh`
    rebuilds and replaces it.

    For example, `ft container enter alpine` opens a zsh login shell in the Alpine
    test container.
    """
    resolved_target = containers.resolve_single_container_target(
        target, command_name="enter"
    )
    raise typer.Exit(code=containers.enter_single_container_target(resolved_target))
