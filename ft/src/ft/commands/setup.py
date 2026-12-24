"""Machine setup commands: `ft doctor` and `ft identity`."""

from __future__ import annotations

import shutil
import subprocess
from typing import Annotated

import typer
from rich.markup import escape

from ft import (
    common,
    containers,
)
from ft.container_targets import KNOWN_CONTAINER_TARGETS
from ft.identity import (
    FORGE_LOGIN_ENV,
    FORGE_LOGINS,
    GIT_EMAIL_ENV,
    GIT_NAME_ENV,
    NOREPLY_HINT,
    forge_cli_available,
    forge_logged_in,
    manual_identity_commands,
    read_identity,
    resolve_identity,
    run_forge_login,
    validate_email,
    write_identity,
)


def doctor(
    target: Annotated[
        str | None,
        typer.Argument(
            help=(
                "Optional container target selector to inspect. Supports exact "
                "names, shell-style wildcards, and the alias 'all'. Defaults to all "
                "known disposable container targets."
            )
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render structured JSON for agentic or automated health checks.",
        ),
    ] = False,
) -> None:
    """Run a quick operator-oriented health check across host and container state."""
    resolved_targets = (
        list(KNOWN_CONTAINER_TARGETS)
        if target is None
        else containers.resolve_container_targets(target)
    )
    if not containers.run_doctor(resolved_targets, json_output=json_output):
        raise typer.Exit(code=1)


def _prompt_identity_field(label: str, default: str) -> str:
    """Prompt for one Git identity field, allowing an empty answer to skip.

    Args:
        label: The Git config key shown in the prompt.
        default: The value used when the operator presses Enter.

    Returns:
        The answer, or an empty string when skipped.
    """
    is_email = label.endswith("email")
    if is_email:
        common.identity_console.print(f"[dim]{NOREPLY_HINT}[/dim]")
    while True:
        answer: str = typer.prompt(
            f"{label} (Enter to skip)", default=default, show_default=bool(default)
        )
        if not is_email or not answer.strip() or validate_email(answer.strip()):
            return answer
        common.identity_console.print(
            f"[red]not an email address:[/red] {escape(answer)}"
        )


def identity(
    name: Annotated[
        str | None,
        typer.Option(envvar=GIT_NAME_ENV, help="Git user.name to set."),
    ] = None,
    email: Annotated[
        str | None,
        typer.Option(envvar=GIT_EMAIL_ENV, help="Git user.email to set."),
    ] = None,
    local: Annotated[
        bool,
        typer.Option(
            "--local",
            help=(
                "Set the identity for the current checkout instead of globally. "
                "Use inside workspaces, where ~/.gitconfig is not persisted."
            ),
        ),
    ] = False,
    prompt: Annotated[
        bool,
        typer.Option(
            "--prompt/--no-prompt",
            help="Prompt on a terminal for any field that is still missing.",
        ),
    ] = True,
    login: Annotated[
        str | None,
        typer.Option(
            envvar=FORGE_LOGIN_ENV,
            help="Also start a forge login: github (gh) or gitlab (glab).",
        ),
    ] = None,
) -> None:
    """Set the Git identity, and optionally start a forge login.

    Explicit values replace the current identity. Otherwise an existing
    identity is kept, a terminal is prompted for missing fields, and a
    non-interactive run skips with the manual commands instead of blocking.
    """
    if shutil.which("git") is None:
        common.identity_console.print("[red]git is not installed[/red]")
        raise typer.Exit(code=1)
    if login is not None and login not in FORGE_LOGINS:
        common.identity_console.print(
            f"[red]unknown forge:[/red] {escape(str(login))} (expected github or gitlab)"
        )
        raise typer.Exit(code=2)
    if email and not validate_email(email.strip()):
        common.identity_console.print(
            f"[red]not an email address:[/red] {escape(email)}"
        )
        raise typer.Exit(code=2)
    if local:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            check=False,
        )
        if inside.returncode != 0:
            common.identity_console.print(
                "[red]--local needs to run inside a Git checkout[/red]"
            )
            raise typer.Exit(code=1)

    scope = "this checkout" if local else "global"
    current = read_identity(local=local)
    interactive = prompt and common.stdin_is_interactive()
    resolved = resolve_identity(
        current,
        name=name,
        email=email,
        prompt=_prompt_identity_field if interactive else None,
    )

    if not resolved.complete:
        common.identity_console.print(
            f"[yellow]Git identity not set ({scope}); skipping.[/yellow] Set it with:"
        )
        for command in manual_identity_commands(local=local):
            common.identity_console.print(f"  {escape(command)}")
        common.identity_console.print(f"[dim]{NOREPLY_HINT}[/dim]")
    elif resolved == current:
        common.identity_console.print(f"Git identity ({scope}): {escape(str(current))}")
    else:
        write_identity(resolved, local=local)
        previous = (
            f" (was {escape(str(current))})" if current.name or current.email else ""
        )
        common.identity_console.print(
            f"[green]Set Git identity ({scope}):[/green] {escape(str(resolved))}{previous}"
        )

    if login is None:
        return
    cli_name = FORGE_LOGINS[login][0]
    if not forge_cli_available(login):
        common.identity_console.print(
            f"[yellow]{cli_name} is not installed; skipping the {login} login.[/yellow]"
        )
        return
    if forge_logged_in(login):
        common.identity_console.print(f"Already logged in to {login} with {cli_name}.")
        return
    if not common.stdin_is_interactive():
        common.identity_console.print(
            f"[yellow]The {login} login needs a terminal; run `{cli_name} auth login` later.[/yellow]"
        )
        return
    if not run_forge_login(login):
        common.identity_console.print(
            f"[yellow]The {login} login did not finish; run `{cli_name} auth login` later.[/yellow]"
        )
