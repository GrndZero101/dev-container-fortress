"""Devcontainer and workbench commands: `ft devcontainer`, `ft workbench`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from ft import (
    browser_bridge,
    common,
    hosts,
    workspaces,
)
from ft.devcontainer import render_all, stale_files, write_files
from ft.workbench import (
    DEFAULT_PROFILE,
    WorkbenchDefinition,
    load_workbench,
    render_workbench,
    rendered_guardrail_violations,
    repo_dir_name,
    workbench_config_dir,
    workbench_directory,
    workbench_path,
    workbench_toml,
)

devcontainer_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Render the repository's devcontainer definitions from the same data "
        "that ft workspace uses."
    ),
)


workbench_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Create and render workbenches: multi-repo devcontainers defined in "
        "~/.config/dev-container-fortress/workbenches/<name>.toml."
    ),
)


@devcontainer_app.command("render")
def devcontainer_render(
    check: Annotated[
        bool,
        typer.Option(
            "--check",
            help=(
                "Write nothing; fail when a committed definition differs from "
                "a fresh render. For pre-commit and CI."
            ),
        ),
    ] = False,
) -> None:
    """Write the devcontainer definitions from the shared runtime data.

    Mounts, start steps, and option environment come from the table that
    ft workspace uses, and build-arg defaults from the target Dockerfiles.
    """
    repo_root = common.repo_root()
    try:
        rendered = render_all(repo_root)
    except (OSError, ValueError) as error:
        common.console.print(f"[red]devcontainer render failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    if not _apply_rendered_files(
        rendered,
        check=check,
        base=repo_root,
        fix_hint="run `ft devcontainer render` and commit the result",
    ):
        raise typer.Exit(code=1)
    common.console.print("devcontainer definitions are up to date")


@devcontainer_app.command("browser-bridge")
def devcontainer_browser_bridge(
    directory: Annotated[
        Path,
        typer.Argument(
            help="Host folder for the socket; the devcontainer bind-mounts it."
        ),
    ],
) -> None:
    """Start the host browser bridge that devcontainers open links through.

    The rendered devcontainers run this from initializeCommand, on the host,
    before the container starts. It is idempotent and never fails the start:
    on a host with no browser opener it only creates the folder.
    """
    directory = directory.expanduser()
    if workspaces.workspace_host_browser_opener_command() is None:
        directory.mkdir(parents=True, exist_ok=True)
        typer.echo(
            "browser bridge not started: no host browser opener found "
            "(set DEV_FORTRESS_HOST_BROWSER_OPENER or BROWSER)",
            err=True,
        )
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        socket_path = workspaces.ensure_host_browser_bridge(directory)
    except OSError as error:
        typer.echo(f"browser bridge not started: {error}", err=True)
        return
    if socket_path is None:
        typer.echo(
            "browser bridge not started: the broker exited; a Unix socket path "
            f"must stay under 108 bytes: {directory / browser_bridge.SOCKET_NAME}",
            err=True,
        )


def _apply_rendered_files(
    files: dict[Path, str], *, check: bool, base: Path, fix_hint: str
) -> bool:
    """Write rendered files, or with ``check`` only report the stale ones.

    Args:
        files: Output paths mapped to their rendered text.
        check: Report stale files instead of writing them.
        base: The folder that printed paths are shown relative to.
        fix_hint: What to tell the operator when ``check`` finds stale files.

    Returns:
        False when ``check`` found stale files, True otherwise.
    """
    if check:
        stale = stale_files(files)
        for path in stale:
            common.console.print(
                f"[red]stale:[/red] {path.relative_to(base)}",
                highlight=False,
                soft_wrap=True,
            )
        if stale:
            common.console.print(fix_hint, highlight=False, soft_wrap=True)
        return not stale
    for path in write_files(files):
        common.console.print(
            f"wrote {path.relative_to(base)}", highlight=False, soft_wrap=True
        )
    return True


def _cli_path_setting(value: str | None) -> str | None:
    """Return a path flag as it should be stored in a workbench file.

    A ``~`` path stays as typed, so the file keeps working in dotfiles on
    another machine; any other relative path becomes absolute.

    Args:
        value: The flag value, or None when unset.

    Returns:
        The value to store, or None.
    """
    if value is None or value.startswith("~") or Path(value).is_absolute():
        return value
    return str(Path(value).resolve())


def _render_workbench_file(toml_path: Path, *, check: bool) -> bool:
    """Render, or check, one workbench file and report the result.

    Args:
        toml_path: The workbench TOML file.
        check: Report stale files instead of writing them.

    Returns:
        Whether the workbench rendered, or with ``check`` was up to date.
    """
    try:
        definition = load_workbench(toml_path)
        files = render_workbench(
            definition, toml_path, workspaces.load_workspace_profile_manifest()
        )
    except (OSError, ValueError) as error:
        common.console.print(
            f"[red]workbench render failed:[/red] {error}",
            highlight=False,
            soft_wrap=True,
        )
        return False
    directory = workbench_directory(definition, toml_path)
    # A hand-edited definition can break a guardrail that the renderer never
    # would, so --check inspects the file on disk as well as comparing it.
    violations = rendered_guardrail_violations(directory) if check else []
    for violation in violations:
        common.console.print(
            f"[red]guardrail:[/red] {violation}", highlight=False, soft_wrap=True
        )
    if not _apply_rendered_files(
        files,
        check=check,
        base=directory,
        fix_hint=f"run `ft workbench render {toml_path}`",
    ):
        return False
    if violations:
        return False
    common.console.print(
        f"workbench {definition.name}: {directory}", highlight=False, soft_wrap=True
    )
    return True


def _workbench_files(workbench: str | None) -> list[Path]:
    """Return the workbench files a command acts on.

    Args:
        workbench: A name or TOML path, or None for every saved workbench.

    Returns:
        The TOML paths.

    Raises:
        typer.Exit: When the named file does not exist, or none are saved.
    """
    if workbench is not None:
        path = workbench_path(workbench)
        if not path.is_file():
            common.console.print(
                f"[red]no workbench file:[/red] {path}", highlight=False, soft_wrap=True
            )
            raise typer.Exit(code=1)
        return [path]
    paths = sorted(workbench_config_dir().glob("*.toml"))
    if not paths:
        common.console.print(
            f"no workbenches in {workbench_config_dir()}; create one with "
            "`ft workbench init <name> --repo <url>`",
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(code=1)
    return paths


@workbench_app.command("init")
def workbench_init(
    name: Annotated[
        str, typer.Argument(help="Workbench name: lowercase letters, digits, '-'.")
    ],
    repo: Annotated[
        list[str] | None,
        typer.Option("--repo", help="Git URL to clone into repos/. Repeatable."),
    ] = None,
    profile: Annotated[
        str,
        typer.Option(
            "--profile",
            help="ft workspace profile that supplies the image, layers, and mounts.",
        ),
    ] = DEFAULT_PROFILE,
    options: Annotated[
        list[str] | None,
        typer.Option(
            "--options",
            help=(
                "Comma-separated optional components, such as claude-code, or "
                "'none'. Defaults to DEV_CONTAINER_FORTRESS_OPTIONS or the saved "
                "selection; host-only options are skipped."
            ),
        ),
    ] = None,
    mount: Annotated[
        list[str] | None,
        typer.Option(
            "--mount", help="Persisted mount to add, such as aws. Repeatable."
        ),
    ] = None,
    extension: Annotated[
        list[str] | None,
        typer.Option("--extension", help="VS Code extension to add. Repeatable."),
    ] = None,
    directory: Annotated[
        str | None,
        typer.Option(
            "--directory", help="Folder to render into. Default: ~/workbenches/<name>."
        ),
    ] = None,
    local_build: Annotated[
        str | None,
        typer.Option(
            "--local-build",
            help="Build the image from this Dev Fortress checkout instead of pulling.",
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Overwrite an existing workbench file.")
    ] = False,
) -> None:
    """Write a workbench file and render its folder.

    The file lands in ~/.config/dev-container-fortress/workbenches/<name>.toml,
    where it can be edited by hand or kept in dotfiles.

    For example, `ft workbench init api --repo https://github.com/example/api.git`
    writes api.toml and renders ~/workbenches/api, ready for `ft workbench clone`.
    """
    toml_path = workbench_config_dir() / f"{name}.toml"
    if toml_path.exists() and not force:
        common.console.print(
            f"[red]workbench already exists:[/red] {toml_path}; edit it, or pass "
            "--force to overwrite",
            highlight=False,
            soft_wrap=True,
        )
        raise typer.Exit(code=1)
    option_names = workspaces.workspace_option_names(
        hosts.resolve_bootstrap_options(options)
    )
    try:
        definition = WorkbenchDefinition(
            name=name,
            directory=_cli_path_setting(directory),
            profile=profile,
            local_build=_cli_path_setting(local_build),
            options=list(option_names),
            mounts=mount or [],
            extensions=extension or [],
            repos=repo or [],
        )
    except ValueError as error:
        common.console.print(
            f"[red]invalid workbench:[/red] {error}", highlight=False, soft_wrap=True
        )
        raise typer.Exit(code=1) from error
    toml_path.parent.mkdir(parents=True, exist_ok=True)
    toml_path.write_text(workbench_toml(definition), encoding="utf-8")
    common.console.print(f"wrote {toml_path}", highlight=False, soft_wrap=True)
    if not _render_workbench_file(toml_path, check=False):
        raise typer.Exit(code=1)
    folder = workbench_directory(definition, toml_path)
    common.console.print(
        "next:\n"
        f"  ft workbench clone {name}\n"
        f"  code {folder}            # then Reopen in Container\n"
        f"  devcontainer up --workspace-folder {folder}   # or terminal mode",
        highlight=False,
        soft_wrap=True,
    )


@workbench_app.command("render")
def workbench_render(
    workbench: Annotated[
        str | None,
        typer.Argument(help="Workbench name or TOML path. Default: every workbench."),
    ] = None,
    check: Annotated[
        bool,
        typer.Option(
            "--check", help="Write nothing; fail when a rendered file is stale."
        ),
    ] = False,
) -> None:
    """Regenerate a workbench folder's devcontainer and workspace files.

    Run it after editing a workbench file. With no name, it renders every saved
    workbench. --check writes nothing and fails when a file is stale or breaks a
    filesystem guardrail, such as a Docker socket or host home mount.

    For example, `ft workbench render api --check` reports whether the api folder
    still matches api.toml.
    """
    results = [
        _render_workbench_file(path, check=check)
        for path in _workbench_files(workbench)
    ]
    if not all(results):
        raise typer.Exit(code=1)


@workbench_app.command("clone")
def workbench_clone(
    workbench: Annotated[
        str | None,
        typer.Argument(help="Workbench name or TOML path. Default: every workbench."),
    ] = None,
) -> None:
    """Clone a workbench's repos that are missing from its repos/ folder.

    Clones run on the host with its Git credentials; existing folders are left
    alone.

    For example, `ft workbench clone api` clones the api workbench's missing
    repos.
    """
    failed = False
    for toml_path in _workbench_files(workbench):
        try:
            definition = load_workbench(toml_path)
        except (OSError, ValueError) as error:
            common.console.print(f"[red]{error}[/red]", highlight=False, soft_wrap=True)
            failed = True
            continue
        repos_dir = workbench_directory(definition, toml_path) / "repos"
        repos_dir.mkdir(parents=True, exist_ok=True)
        for url in definition.repos:
            destination = repos_dir / repo_dir_name(url)
            if destination.exists():
                common.console.print(
                    f"present: {destination}", highlight=False, soft_wrap=True
                )
                continue
            result = common.run_streaming_command(
                ["git", "clone", url, str(destination)]
            )
            if result.returncode != 0:
                common.console.print(
                    f"[red]clone failed:[/red] {url}", highlight=False, soft_wrap=True
                )
                failed = True
    if failed:
        raise typer.Exit(code=1)


@workbench_app.command("list")
def workbench_list() -> None:
    """List saved workbenches with their folder, profile, and repos.

    Reads every file in ~/.config/dev-container-fortress/workbenches/. A file that
    fails to load shows its error in place of a folder.

    For example, `ft workbench list` shows one row per saved workbench.
    """
    paths = sorted(workbench_config_dir().glob("*.toml"))
    if not paths:
        common.console.print(
            f"no workbenches in {workbench_config_dir()}", highlight=False
        )
        return
    table = Table("name", "folder", "profile", "options", "repos")
    for toml_path in paths:
        try:
            definition = load_workbench(toml_path)
        except (OSError, ValueError) as error:
            table.add_row(
                toml_path.stem, f"[red]{escape(str(error))}[/red]", "", "", ""
            )
            continue
        table.add_row(
            definition.name,
            str(workbench_directory(definition, toml_path)),
            definition.profile + (" (local build)" if definition.local_build else ""),
            ", ".join(definition.options) or "none",
            str(len(definition.repos)),
        )
    common.console.print(table)
