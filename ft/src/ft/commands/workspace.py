"""Daily-driver workspace commands: `ft workspace`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ft import (
    common,
    hosts,
    workspaces,
)

workspace_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Operate mounted Dev Fortress daily-driver workspace containers for "
        "day-to-day development."
    ),
)


workspace_auth_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Inspect auth and persisted-state handoff points for mounted Dev Fortress "
        "workspace containers."
    ),
)


workspace_secrets_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Bootstrap and inspect disposable secrets state for mounted Dev Fortress "
        "workspace containers."
    ),
)


workspace_app.add_typer(workspace_auth_app, name="auth")


workspace_app.add_typer(workspace_secrets_app, name="secrets")


@workspace_app.callback(invoke_without_command=True)
def workspace_callback(context: typer.Context) -> None:
    """Render workspace-group help when no workspace subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@workspace_auth_app.callback(invoke_without_command=True)
def workspace_auth_callback(context: typer.Context) -> None:
    """Render workspace-auth help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@workspace_secrets_app.callback(invoke_without_command=True)
def workspace_secrets_callback(context: typer.Context) -> None:
    """Render workspace-secrets help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@workspace_app.command("build")
def workspace_build(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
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
            help="Disable Docker build cache for this workspace image build.",
        ),
    ] = False,
) -> None:
    """Build one workspace image from its underlying Ubuntu-first container target.

    The image adds the profile's tool layers to its base container target. When
    the profile has a published image and you have no local changes,
    `ft workspace pull` is faster.

    For example, `ft workspace build ubuntu-full --no-cache` rebuilds the full
    profile without the Docker build cache.
    """
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    if not workspaces.build_workspace_profile(
        resolved_profile_name,
        resolved_profile,
        shell_config_source=shell_config_source,
        shell_config_repo_url=shell_config_repo_url,
        shell_config_branch=shell_config_branch,
        shell_config_local_dir=shell_config_local_dir,
        shell_config_stage_from=shell_config_stage_from,
        no_cache=no_cache,
    ):
        raise typer.Exit(code=1)


@workspace_app.command("pull")
def workspace_pull(
    profile: Annotated[
        str,
        typer.Argument(
            help=(
                "One named workspace profile with a published image, such as "
                "ubuntu-full."
            )
        ),
    ],
) -> None:
    """Use the published image for one workspace profile instead of a local build.

    Pulls the image that CI publishes from main for this machine's architecture
    and tags it as the local workspace image, so `ft workspace up` uses it without
    building.

    For example, `ft workspace pull ubuntu-full` fetches the full daily-driver
    image.
    """
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    if not workspaces.pull_workspace_profile(resolved_profile_name, resolved_profile):
        raise typer.Exit(code=1)


@workspace_app.command("status")
def workspace_status(
    profile: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional named workspace profile. Defaults to all repo-owned "
                "workspace profiles."
            )
        ),
    ] = None,
) -> None:
    """Show Docker status for one or more managed workspace profiles.

    Shows each profile's base target, container, image, and state. With no
    profile, it shows every profile in the workspace manifest.

    For example, `ft workspace status ubuntu-full` shows whether the full workspace
    is built and running.
    """
    resolved_profiles = (
        workspaces.workspace_profile_names()
        if profile is None
        else [workspaces.resolve_workspace_profile(profile)[0]]
    )
    workspaces.render_workspace_status(resolved_profiles)


@workspace_app.command("up")
def workspace_up(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Optional live shell-config checkout to bind-mount into the "
                "workspace. Defaults to a sibling ../shell-config checkout when present."
            ),
        ),
    ] = None,
    options: Annotated[
        list[str] | None,
        typer.Option(
            "--options",
            help=(
                "Optional components for this run, comma-separated or repeated, "
                "or 'none'. Overrides DEV_CONTAINER_FORTRESS_OPTIONS and the saved "
                "selection; workspaces install claude-code and skip host-only "
                "options. See `ft options`."
            ),
        ),
    ] = None,
) -> None:
    """Start or replace one managed workspace container profile.

    Builds the image when it is missing, removes any existing container for the
    profile, and starts a fresh one with the profile's host mounts and the
    selected optional components.

    For example, `ft workspace up ubuntu-full --options none` starts the full
    workspace without optional components such as Claude Code.
    """
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    if not workspaces.up_workspace_profile(
        resolved_profile_name,
        resolved_profile,
        shell_config_checkout=shell_config_checkout,
        options=hosts.resolve_bootstrap_options(options),
    ):
        raise typer.Exit(code=1)


@workspace_app.command("down")
def workspace_down(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
) -> None:
    """Stop and remove one managed workspace container profile.

    The image and the host mounts stay, so the next `ft workspace up` starts
    without a build. `ft workspace reset` removes the image as well.

    For example, `ft workspace down ubuntu-full` stops the full workspace.
    """
    resolved_profile_name, _ = workspaces.resolve_workspace_profile(profile)
    if not workspaces.down_workspace_profile(resolved_profile_name):
        raise typer.Exit(code=1)


@workspace_app.command("reset")
def workspace_reset(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    brew: Annotated[
        bool,
        typer.Option(
            "--brew",
            help=(
                "Also remove the workspace's Homebrew volume. The next `up` "
                "re-seeds it from the image; rebuild the image without cache "
                "first for a completely fresh Homebrew."
            ),
        ),
    ] = False,
) -> None:
    """Remove one managed workspace container profile and its tagged image."""
    resolved_profile_name, _ = workspaces.resolve_workspace_profile(profile)
    if not workspaces.reset_workspace_profile(resolved_profile_name, brew=brew):
        raise typer.Exit(code=1)


@workspace_app.command("exec")
def workspace_exec(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    command: Annotated[
        list[str] | None,
        typer.Argument(
            help=(
                "Optional command to run inside the workspace. Use `--` before "
                "the inner command when it has its own flags."
            ),
        ),
    ] = None,
) -> None:
    """Run one command inside one managed workspace container profile.

    The workspace must already be running; start it with `ft workspace up`. With
    no command, it prints the user, working directory, and shell-config profile.
    Put `--` before a command that has its own flags.

    For example, `ft workspace exec ubuntu-full -- git --version` prints the Git
    version inside the workspace.
    """
    resolved_profile_name, _ = workspaces.resolve_workspace_profile(profile)
    raise typer.Exit(
        code=workspaces.exec_workspace_profile(
            resolved_profile_name, list(command or [])
        )
    )


@workspace_app.command("enter")
def workspace_enter(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Optional live shell-config checkout to bind-mount into the "
                "workspace. Defaults to a sibling ../shell-config checkout when present."
            ),
        ),
    ] = None,
    options: Annotated[
        list[str] | None,
        typer.Option(
            "--options",
            help=(
                "Optional components for this run, comma-separated or repeated, "
                "or 'none'. Overrides DEV_CONTAINER_FORTRESS_OPTIONS and the saved "
                "selection; workspaces install claude-code and skip host-only "
                "options. See `ft options`."
            ),
        ),
    ] = None,
) -> None:
    """Ensure one workspace is ready, then open an interactive shell inside it.

    Runs the same steps as `ft workspace up`, so it builds a missing image and
    replaces an existing container, then opens a zsh login shell.

    For example, `ft workspace enter ubuntu-full` opens a shell in the full
    daily-driver workspace.
    """
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    raise typer.Exit(
        code=workspaces.enter_workspace_profile(
            resolved_profile_name,
            resolved_profile,
            shell_config_checkout=shell_config_checkout,
            options=hosts.resolve_bootstrap_options(options),
        )
    )


@workspace_app.command("doctor")
def workspace_doctor(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Optional live shell-config checkout to verify for bind-mount "
                "readiness. Defaults to a sibling ../shell-config checkout when present."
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
    """Render a small health report for one mounted daily-driver workspace profile."""
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    if not workspaces.run_workspace_doctor(
        resolved_profile_name,
        resolved_profile,
        shell_config_checkout=shell_config_checkout,
        json_output=json_output,
    ):
        raise typer.Exit(code=1)


@workspace_app.command("validate")
def workspace_validate(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Optional live shell-config checkout to validate for bind-mount "
                "presence. Defaults to a sibling ../shell-config checkout when present."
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
    """Validate shell, mounts, and layer-specific commands inside one workspace.

    Runs the checks for the profile's tool layers and exits non-zero when any
    check fails. --json prints the report for automation.

    For example, `ft workspace validate ubuntu-full --json` checks the full
    workspace and prints a machine-readable report.
    """
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    report = workspaces.validate_workspace_profile(
        resolved_profile_name,
        resolved_profile,
        shell_config_checkout=shell_config_checkout,
    )
    if json_output:
        common.json_dump(report)
    else:
        common.console.print(f"[bold]validating {resolved_profile_name}[/bold]")
        common.console.print(f"{'stat':<4} {'check':<24} detail")
        for check in report["checks"]:
            common.emit_validation_result(
                stat=str(check["stat"]),
                check=str(check["check"]),
                detail=str(check["detail"]),
            )
    if not bool(report["success"]):
        raise typer.Exit(code=1)


@workspace_app.command("mount-plan")
def workspace_mount_plan(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    shell_config_checkout: Annotated[
        Path | None,
        typer.Option(
            "--shell-config-checkout",
            exists=True,
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help=(
                "Optional live shell-config checkout to include in the mount "
                "plan. Defaults to a sibling ../shell-config checkout when present."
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
    """Render the resolved host-to-container mount plan for one workspace profile."""
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    payload = workspaces.workspace_mount_plan_payload(
        resolved_profile_name,
        resolved_profile,
        shell_config_checkout=shell_config_checkout,
    )
    if json_output:
        common.json_dump(payload)
        return

    table = Table(title=f"{resolved_profile_name} workspace mount plan")
    table.add_column("host", style="cyan")
    table.add_column("container", style="white")
    for mount in payload["mounts"]:
        table.add_row(str(mount["host_path"]), str(mount["container_path"]))
    common.console.print(table)


@workspace_auth_app.command("doctor")
def workspace_auth_doctor(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Inspect auth and persisted-state handoff points for one workspace profile."""
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    if not workspaces.run_workspace_auth_doctor(
        resolved_profile_name,
        resolved_profile,
        json_output=json_output,
    ):
        raise typer.Exit(code=1)


@workspace_auth_app.command("validate")
def workspace_auth_validate(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for automation or agentic consumers.",
        ),
    ] = False,
) -> None:
    """Validate runtime browser-auth helpers and selected auth-oriented CLIs."""
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    report = workspaces.validate_workspace_auth_runtime(
        resolved_profile_name,
        resolved_profile,
    )
    if json_output:
        common.json_dump(report)
    else:
        common.console.print(
            f"[bold]validating auth for {resolved_profile_name}[/bold]"
        )
        common.console.print(f"{'stat':<4} {'check':<24} detail")
        for check in report["checks"]:
            common.emit_validation_result(
                stat=str(check["stat"]),
                check=str(check["check"]),
                detail=str(check["detail"]),
            )
    if not bool(report["success"]):
        raise typer.Exit(code=1)


@workspace_secrets_app.command("init-test")
def workspace_secrets_init_test(
    profile: Annotated[
        str,
        typer.Argument(
            help="One named workspace profile from the repo-owned workspace manifest."
        ),
    ],
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help=(
                "Remove existing workspace GPG/pass state before creating "
                "disposable test material."
            ),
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
    """Create disposable GPG/pass state for testing a secrets workspace."""
    resolved_profile_name, resolved_profile = workspaces.resolve_workspace_profile(
        profile
    )
    report = workspaces.init_test_workspace_secrets(
        resolved_profile_name,
        resolved_profile,
        force=force,
    )
    if json_output:
        common.json_dump(report)
    else:
        common.console.print(
            f"[bold]initializing disposable secrets for {resolved_profile_name}[/bold]"
        )
        common.console.print(
            "[yellow]warning:[/yellow] generated material is for testing only"
        )
        common.console.print(f"{'stat':<4} {'check':<24} detail")
        for check in report["checks"]:
            common.emit_validation_result(
                stat=str(check["stat"]),
                check=str(check["check"]),
                detail=str(check["detail"]),
            )
    if not bool(report["success"]):
        raise typer.Exit(code=1)
