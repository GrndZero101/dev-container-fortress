"""Install and inspect developer tools: `ft tool`, `ft plan`, `ft install`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from ft import (
    common,
    containers,
    platforms,
)
from ft.installer import InstallPlan, build_plan, install_tool
from ft.manifest import load_manifest
from ft.models import (
    ToolDefinition,
    ToolManifest,
)
from ft.settings import FtSettings
from ft.tool_pool import load_tool_pool_manifest

tool_app = typer.Typer(
    no_args_is_help=False,
    help=("Manage tool installation plans and installs from the shared manifest."),
)


@tool_app.callback(invoke_without_command=True)
def tool_callback(context: typer.Context) -> None:
    """Render tool-group help when no tool subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


def _default_user_install_root() -> Path:
    """Return the fallback user-local binary directory."""
    return Path.home() / ".local" / "bin"


def _effective_install_root(
    tool_install_root: Path,
    override_install_root: Path | None,
) -> Path:
    """Return the install root to use for the current execution context."""
    if override_install_root is not None:
        return override_install_root
    if common.is_writable_directory(tool_install_root):
        return tool_install_root
    return _default_user_install_root()


def _resolve_runtime_options(
    *,
    manifest: Path | None,
    target: str | None,
    system_name: str | None,
    architecture: str | None,
    install_root: Path | None,
    healthcheck: bool | None,
) -> dict[str, object]:
    """Resolve CLI options with environment-backed defaults."""
    settings = FtSettings()
    return {
        "manifest": manifest or settings.manifest,
        "target": target or settings.target,
        "system_name": system_name or settings.system or platforms.detect_system(),
        "architecture": architecture
        or settings.architecture
        or platforms.detect_architecture(),
        "install_root": install_root or settings.install_root,
        "healthcheck": settings.healthcheck if healthcheck is None else healthcheck,
    }


def _selected_tools(
    manifest: ToolManifest,
    requested_tool: str | None,
    *,
    target: str | None,
) -> list[tuple[str, ToolDefinition]]:
    """Resolve the tool subset requested by the user."""
    if requested_tool is None:
        return manifest.enabled_tools(target=target)
    if requested_tool not in manifest.tools:
        raise typer.BadParameter(f"unknown tool: {requested_tool}", param_hint="--tool")
    if not manifest.tools[requested_tool].enabled_for(target):
        target_detail = f" for target {target}" if target else ""
        raise typer.BadParameter(
            f"tool {requested_tool} is not downloader-managed{target_detail}",
            param_hint="--tool",
        )
    return [(requested_tool, manifest.tools[requested_tool])]


def _render_plan(
    plan: InstallPlan,
    *,
    target: str,
    install_root: Path | None,
) -> None:
    """Render one resolved plan to the console."""
    effective_install_root = _effective_install_root(
        plan.tool.install_root, install_root
    )

    table = Table(title=f"{plan.name} plan", show_header=False)
    table.add_column("key", style="cyan")
    table.add_column("value", style="white")
    table.add_row("target", target)
    table.add_row("version", plan.resolved_version or plan.tool.version)
    table.add_row("platform", f"{plan.os_name}/{plan.architecture}")
    table.add_row("url", plan.asset.url)
    table.add_row("archive", plan.asset.archive)
    table.add_row("install_root", str(effective_install_root))
    if plan.integrity.checksum_url:
        table.add_row("checksums", plan.integrity.checksum_url)
    if plan.integrity.signature_url:
        table.add_row("signature", plan.integrity.signature_url)

    common.console.print(table)


@tool_app.command("plan")
def tool_plan(
    tool: Annotated[str | None, typer.Option(help="Plan only the named tool.")] = None,
    manifest: Annotated[
        Path | None,
        typer.Option(help="Path to the tool manifest TOML file."),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(help="Named target context for the current build or host."),
    ] = None,
    system_name: Annotated[
        str | None,
        typer.Option("--system", help="Override the detected operating system."),
    ] = None,
    architecture: Annotated[
        str | None,
        typer.Option(help="Override the detected architecture."),
    ] = None,
    install_root: Annotated[
        Path | None,
        typer.Option(help="Override the configured install root."),
    ] = None,
    resolve_latest: Annotated[
        bool,
        typer.Option(
            "--resolve-latest/--use-manifest-version",
            help="Resolve current upstream GitHub releases for tools configured to do so.",
        ),
    ] = True,
) -> None:
    """Print the resolved install plan for one tool or the full enabled set."""
    runtime = _resolve_runtime_options(
        manifest=manifest,
        target=target,
        system_name=system_name,
        architecture=architecture,
        install_root=install_root,
        healthcheck=None,
    )
    manifest_model = load_manifest(Path(runtime["manifest"]))

    for name, tool_definition in _selected_tools(
        manifest_model, tool, target=str(runtime["target"])
    ):
        plan_model = build_plan(
            name,
            tool_definition,
            os_name=str(runtime["system_name"]),
            architecture=str(runtime["architecture"]),
            target=str(runtime["target"]),
            resolve_latest=resolve_latest,
        )
        _render_plan(
            plan_model,
            target=str(runtime["target"]),
            install_root=runtime["install_root"],
        )


@tool_app.command("install")
def tool_install(
    tool: Annotated[
        str | None, typer.Option(help="Install only the named tool.")
    ] = None,
    manifest: Annotated[
        Path | None,
        typer.Option(help="Path to the tool manifest TOML file."),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(help="Named target context for the current build or host."),
    ] = None,
    system_name: Annotated[
        str | None,
        typer.Option("--system", help="Override the detected operating system."),
    ] = None,
    architecture: Annotated[
        str | None,
        typer.Option(help="Override the detected architecture."),
    ] = None,
    install_root: Annotated[
        Path | None,
        typer.Option(help="Override the configured install root."),
    ] = None,
    healthcheck: Annotated[
        bool | None,
        typer.Option(
            "--healthcheck/--no-healthcheck",
            help="Run the configured healthcheck after installation.",
        ),
    ] = None,
    resolve_latest: Annotated[
        bool,
        typer.Option(
            "--resolve-latest/--use-manifest-version",
            help="Resolve current upstream GitHub releases for tools configured to do so.",
        ),
    ] = True,
) -> None:
    """Install one tool or the full enabled tool set from the shared manifest."""
    runtime = _resolve_runtime_options(
        manifest=manifest,
        target=target,
        system_name=system_name,
        architecture=architecture,
        install_root=install_root,
        healthcheck=healthcheck,
    )
    manifest_model = load_manifest(Path(runtime["manifest"]))

    for name, tool_definition in _selected_tools(
        manifest_model, tool, target=str(runtime["target"])
    ):
        plan_model = build_plan(
            name,
            tool_definition,
            os_name=str(runtime["system_name"]),
            architecture=str(runtime["architecture"]),
            target=str(runtime["target"]),
            resolve_latest=resolve_latest,
        )
        effective_install_root = _effective_install_root(
            tool_definition.install_root,
            runtime["install_root"],
        )
        if (
            runtime["install_root"] is None
            and effective_install_root != tool_definition.install_root
        ):
            common.console.print(
                f"Using fallback install root {effective_install_root} because "
                f"{tool_definition.install_root} is not writable."
            )
        installed_path = install_tool(
            plan_model,
            install_root=effective_install_root,
            healthcheck=bool(runtime["healthcheck"]),
        )
        common.console.print(f"Installed {name} to {installed_path}")


@tool_app.command("formulae")
def tool_formulae(
    manifest: Annotated[
        Path | None,
        typer.Option(
            help=(
                "Path to the tool-pool TOML file. Defaults to the repo's "
                "ft/tools/tool-pool.toml."
            ),
        ),
    ] = None,
    platform: Annotated[
        str,
        typer.Option(help="Tool-pool platform: linux, wsl, or macos."),
    ] = "linux",
) -> None:
    """Print the Homebrew formulae for one platform, one per line.

    The container images write this list at build time, and
    ``ft-brew-floor`` installs whatever is missing from it at start.
    """
    manifest_path = manifest or containers.tool_pool_manifest_path()
    try:
        formulae = load_tool_pool_manifest(manifest_path).homebrew.formulae_for(
            platform
        )
    except ValueError as error:
        raise typer.BadParameter(str(error), param_hint="--platform") from error
    typer.echo("\n".join(formulae))


def plan(
    tool: Annotated[str | None, typer.Option(help="Plan only the named tool.")] = None,
    manifest: Annotated[
        Path | None,
        typer.Option(help="Path to the tool manifest TOML file."),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(help="Named target context for the current build or host."),
    ] = None,
    system_name: Annotated[
        str | None,
        typer.Option("--system", help="Override the detected operating system."),
    ] = None,
    architecture: Annotated[
        str | None,
        typer.Option(help="Override the detected architecture."),
    ] = None,
    install_root: Annotated[
        Path | None,
        typer.Option(help="Override the configured install root."),
    ] = None,
    resolve_latest: Annotated[
        bool,
        typer.Option(
            "--resolve-latest/--use-manifest-version",
            help="Resolve current upstream GitHub releases for tools configured to do so.",
        ),
    ] = True,
) -> None:
    """Compatibility alias for `ft tool plan`."""
    tool_plan(
        tool=tool,
        manifest=manifest,
        target=target,
        system_name=system_name,
        architecture=architecture,
        install_root=install_root,
        resolve_latest=resolve_latest,
    )


def install(
    tool: Annotated[
        str | None, typer.Option(help="Install only the named tool.")
    ] = None,
    manifest: Annotated[
        Path | None,
        typer.Option(help="Path to the tool manifest TOML file."),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option(help="Named target context for the current build or host."),
    ] = None,
    system_name: Annotated[
        str | None,
        typer.Option("--system", help="Override the detected operating system."),
    ] = None,
    architecture: Annotated[
        str | None,
        typer.Option(help="Override the detected architecture."),
    ] = None,
    install_root: Annotated[
        Path | None,
        typer.Option(help="Override the configured install root."),
    ] = None,
    healthcheck: Annotated[
        bool | None,
        typer.Option(
            "--healthcheck/--no-healthcheck",
            help="Run the configured healthcheck after installation.",
        ),
    ] = None,
    resolve_latest: Annotated[
        bool,
        typer.Option(
            "--resolve-latest/--use-manifest-version",
            help="Resolve current upstream GitHub releases for tools configured to do so.",
        ),
    ] = True,
) -> None:
    """Compatibility alias for `ft tool install`."""
    tool_install(
        tool=tool,
        manifest=manifest,
        target=target,
        system_name=system_name,
        architecture=architecture,
        install_root=install_root,
        healthcheck=healthcheck,
        resolve_latest=resolve_latest,
    )
