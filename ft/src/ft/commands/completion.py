"""Shell completion commands: `ft completion`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer

from ft import (
    common,
)

completion_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Generate and install shell completion artifacts for Dev Fortress CLIs "
        "into XDG-managed runtime paths."
    ),
)


@completion_app.callback(invoke_without_command=True)
def completion_callback(context: typer.Context) -> None:
    """Render completion-group help when no completion subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


def _dev_fortress_completion_root() -> Path:
    """Return the XDG-managed directory root for Dev Fortress completion artifacts."""
    xdg_data_home = Path(
        os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
    )
    return xdg_data_home / "dev-container-fortress" / "completions"


def _completion_directory(shell_name: str) -> Path:
    """Return the shell-specific completion directory for one supported shell."""
    return _dev_fortress_completion_root() / shell_name


def _completion_output_path(shell_name: str, *, command_name: str = "ft") -> Path:
    """Return the installed completion artifact path for one command and shell."""
    return _completion_directory(shell_name) / f"_{command_name}"


def _require_supported_completion_shell(shell_name: str) -> str:
    """Validate one shell name for completion generation."""
    if shell_name != "zsh":
        raise typer.BadParameter(
            f"unsupported shell: {shell_name!r} (supported: zsh)",
            param_hint="shell",
        )
    return shell_name


def _generate_ft_completion_source(shell_name: str) -> str:
    """Generate shell completion source for the current ft CLI."""
    _require_supported_completion_shell(shell_name)
    # Typer's bundled zsh template still emits the older _TYPER_COMPLETE_ARGS
    # flow, while Click 8.3's zsh completion backend now expects COMP_WORDS and
    # COMP_CWORD. Keep the instruction format on Typer's side (`complete_zsh`)
    # but feed the env vars Click's ZshComplete class now reads.
    return """#compdef ft

_ft_completion() {
    local -a completions
    local -a completions_with_descriptions
    local -a response
    (( ! $+commands[ft] )) && return 1

    response=("${(@f)$(env COMP_WORDS="${words[*]}" COMP_CWORD=$((CURRENT-1)) _FT_COMPLETE=complete_zsh ft)}")

    for type key descr in ${response}; do
        if [[ "$type" == "plain" ]]; then
            if [[ "$descr" == "_" ]]; then
                completions+=("$key")
            else
                completions_with_descriptions+=("$key":"$descr")
            fi
        elif [[ "$type" == "dir" ]]; then
            _path_files -/
        elif [[ "$type" == "file" ]]; then
            _path_files -f
        fi
    done

    if [ -n "$completions_with_descriptions" ]; then
        _describe -V unsorted completions_with_descriptions -U
    fi

    if [ -n "$completions" ]; then
        compadd -U -V unsorted -a completions
    fi
}

compdef _ft_completion ft
"""


@completion_app.command("show")
def completion_show(
    shell: Annotated[
        str,
        typer.Argument(
            help="Shell name to generate completion source for. Currently: zsh."
        ),
    ] = "zsh",
) -> None:
    """Print ft shell completion source for one supported shell."""
    common.console.print(_generate_ft_completion_source(shell), end="")


@completion_app.command("path")
def completion_path(
    shell: Annotated[
        str,
        typer.Argument(
            help="Shell name to resolve the installed completion artifact path for."
        ),
    ] = "zsh",
) -> None:
    """Print the XDG-managed completion artifact path for one supported shell."""
    resolved_shell = _require_supported_completion_shell(shell)
    typer.echo(str(_completion_output_path(resolved_shell)))


@completion_app.command("install")
def completion_install(
    shell: Annotated[
        str,
        typer.Argument(
            help="Shell name to generate and install completion for. Currently: zsh."
        ),
    ] = "zsh",
) -> None:
    """Generate and install ft shell completion into an XDG-managed runtime path."""
    resolved_shell = _require_supported_completion_shell(shell)
    output_path = _completion_output_path(resolved_shell)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        _generate_ft_completion_source(resolved_shell), encoding="utf-8"
    )
    typer.echo(f"Installed completion to {output_path}")
