"""Optional component commands: `ft options`."""

from __future__ import annotations

from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table

from ft import (
    common,
    hosts,
)
from ft import interactive as selectors
from ft.options import (
    CATALOG,
    load_saved_options,
    options_config_path,
    parse_option_names,
    save_options,
)

options_app = typer.Typer(
    no_args_is_help=False,
    invoke_without_command=True,
    help=(
        "List and choose optional host bootstrap components, such as Claude Code. "
        "Nothing optional is installed unless selected."
    ),
)


@options_app.callback()
def options_list(ctx: typer.Context) -> None:
    """Show the optional components and which ones the next bootstrap enables."""
    if ctx.invoked_subcommand is not None:
        return
    selection = hosts.resolve_bootstrap_options(None)
    table = Table(title=f"Bootstrap options ({selection.source})")
    table.add_column("enabled", justify="center")
    table.add_column("option", style="cyan")
    table.add_column("summary")
    for option in CATALOG:
        enabled = "[green]yes[/green]" if option.name in selection.names else "-"
        table.add_row(enabled, option.name, option.summary)
    common.console.print(table)
    common.console.print(
        f"Saved selection: {options_config_path()}. Change it with `ft options pick`, "
        "or pass --options to `ft host bootstrap` for one run.",
        highlight=False,
    )


@options_app.command("add")
def options_add(
    names: Annotated[
        list[str],
        typer.Argument(help="Options to add, separated by commas or spaces."),
    ],
) -> None:
    """Add optional components to the saved selection.

    Keeps what is already saved, and ignores DEV_CONTAINER_FORTRESS_OPTIONS.

    For example, `ft options add shell-config-dev` turns on developer mode for
    every later bootstrap.
    """
    try:
        added = parse_option_names(names)
        combined = parse_option_names([*(load_saved_options() or ()), *added])
    except ValueError as error:
        common.console.print(f"[red]{escape(str(error))}[/red]", highlight=False)
        raise typer.Exit(code=2) from error
    path = save_options(combined)
    common.console.print(
        f"saved options: {', '.join(combined) or 'none'} -> {path}", highlight=False
    )


@options_app.command("pick")
def options_pick() -> None:
    """Choose optional components in a checkbox picker and save the selection."""
    if not common.interactive_terminal():
        common.console.print(
            "ft options pick needs a terminal; edit "
            f"{options_config_path()} or pass --options instead",
            highlight=False,
        )
        raise typer.Exit(code=1)
    preselected = hosts.resolve_bootstrap_options(None).names
    # The checkbox picker cannot enforce pick-one choices such as the tmux
    # profiles, so an invalid pick reopens it with the checks kept.
    while True:
        selected = selectors.interactive_multi_select(
            [(option.name, option.summary, option.summary) for option in CATALOG],
            title="Dev Fortress Bootstrap Options",
            noun="options",
            preselected=preselected,
            allow_empty=True,
        )
        if selected is None:
            common.console.print("cancelled; the saved selection is unchanged")
            raise typer.Exit(code=1)
        try:
            names = parse_option_names(selected)
        except ValueError as error:
            common.console.print(
                f"[yellow]{error}[/yellow]; pick again", highlight=False
            )
            preselected = tuple(selected)
            continue
        break
    path = save_options(names)
    common.console.print(
        f"saved options: {', '.join(names) or 'none'} -> {path}", highlight=False
    )
