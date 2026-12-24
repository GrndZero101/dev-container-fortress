"""Typer CLI for ft: assembles the command groups in ft.commands."""

from __future__ import annotations

import typer

from ft import common
from ft.commands import (
    completion,
    container,
    deploy,
    devcontainer,
    host,
    infra,
    options,
    setup,
    tool,
    workspace,
)

app = typer.Typer(
    add_completion=False,
    no_args_is_help=False,
    help=(
        "Operator CLI for Dev Fortress provisioning, tool installation, "
        "and environment validation."
    ),
)
app.add_typer(tool.tool_app, name="tool")
app.add_typer(container.container_app, name="container")
app.add_typer(host.host_app, name="host")
app.add_typer(workspace.workspace_app, name="workspace")
app.add_typer(infra.infra_app, name="infra")
app.add_typer(deploy.deploy_app, name="deploy")
app.add_typer(options.options_app, name="options")
app.add_typer(devcontainer.devcontainer_app, name="devcontainer")
app.add_typer(devcontainer.workbench_app, name="workbench")
app.add_typer(completion.completion_app, name="completion")
app.command("plan", hidden=False)(tool.plan)
app.command("doctor")(setup.doctor)
app.command("identity")(setup.identity)
app.command("install", hidden=False)(tool.install)


@app.callback(invoke_without_command=True)
def root_callback(context: typer.Context) -> None:
    """Render root help and grouped commands when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()
