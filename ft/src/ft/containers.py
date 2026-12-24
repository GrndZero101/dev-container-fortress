"""Test containers: build, run, validate, and report on each target."""

from __future__ import annotations

import fnmatch
import shutil
import sys
from pathlib import Path

import typer
from rich.table import Table

from ft import common, platforms, ssh
from ft.container_targets import CONTAINER_TARGETS, KNOWN_CONTAINER_TARGETS
from ft.reports import (
    CheckResult,
    ContainerValidationReport,
    DoctorReport,
)
from ft.tool_pool import default_tool_pool_manifest_path, load_tool_pool_manifest

SUPPORTED_SHELL_CONFIG_SOURCES = ("github", "local")


def container_name_for_target(target: str) -> str:
    """Return the deterministic test-container name for one target."""
    return f"dev-fortress-{target}-test"


def container_host_ssh_target_name(target: str) -> str | None:
    """Return the default host-target name for one SSH-capable disposable target."""
    container_target = CONTAINER_TARGETS.get(target)
    if container_target is None:
        return None
    return container_target.ssh_host_target_name


def container_target_for_host_ssh_target_name(host_target_name: str) -> str | None:
    """Return the disposable container target for one SSH host-target name."""
    for target in KNOWN_CONTAINER_TARGETS:
        if container_host_ssh_target_name(target) == host_target_name:
            return target
    return None


def container_host_ssh_port(target: str) -> int | None:
    """Return the forwarded host SSH port for one SSH-capable disposable target."""
    container_target = CONTAINER_TARGETS.get(target)
    if container_target is None:
        return None
    return container_target.ssh_host_port


def container_host_ssh_public_key_path(target: str) -> Path | None:
    """Return the managed public key path for one SSH-capable disposable target."""
    host_target_name = container_host_ssh_target_name(target)
    if host_target_name is None:
        return None
    return (
        common.dev_fortress_state_root()
        / "ssh"
        / host_target_name
        / f"{ssh.managed_ssh_key_basename()}.pub"
    )


def require_supported_container_architecture(target: str) -> bool:
    """Report whether one container target supports the host architecture.

    Args:
        target: Container target name, for example ``arch``.

    Returns:
        True when the build may proceed, otherwise False after printing an
        actionable error.
    """
    container_target = CONTAINER_TARGETS.get(target)
    architecture = platforms.detect_architecture()
    if container_target is None or container_target.supports_architecture(architecture):
        return True

    supported = ", ".join(container_target.architectures)
    common.console.print(
        f"[red]unsupported architecture for {target}:[/red] {architecture} "
        f"(supported: {supported}). Use another container target on this host."
    )
    return False


def dockerfile_for_target(target: str) -> Path:
    """Return the repo-local Dockerfile path for one known target."""
    return common.repo_root() / "containers" / target / "Dockerfile"


def image_tag_for_target(target: str) -> str:
    """Return the deterministic local image tag for one target."""
    return f"dev-container-fortress:{target}-test"


def default_shell_config_stage_dir() -> Path:
    """Return the repo-local staging directory used for local shell-config builds."""
    return common.repo_root() / ".local" / "sources" / "shell-config"


def require_supported_shell_config_source(source: str) -> str:
    """Validate one shell-config source mode for container builds."""
    if source not in SUPPORTED_SHELL_CONFIG_SOURCES:
        supported = ", ".join(SUPPORTED_SHELL_CONFIG_SOURCES)
        raise typer.BadParameter(
            f"unsupported shell-config source: {source!r} (supported: {supported})",
            param_hint="--shell-config-source",
        )
    return source


def relative_build_context_path(path: Path) -> str:
    """Return one repo-relative path suitable for the Docker build-context mount.

    The repo's ``.dockerignore`` admits only ``.local/`` for operator-supplied
    build inputs, so the path must live there.

    Args:
        path: The staging path, absolute or relative to the working directory.

    Returns:
        The path relative to the repo root, in POSIX form.

    Raises:
        typer.BadParameter: If the path is outside the repo's ``.local/``.
    """
    resolved_path = path.resolve()
    build_inputs_root = (common.repo_root() / ".local").resolve()
    try:
        resolved_path.relative_to(build_inputs_root)
    except ValueError as error:
        raise typer.BadParameter(
            "local shell-config staging path must live under the "
            "dev-container-fortress repo's .local/ directory, the only build "
            "input path that .dockerignore admits",
            param_hint="--shell-config-local-dir",
        ) from error
    return resolved_path.relative_to(common.repo_root().resolve()).as_posix()


def stage_local_shell_config(source_path: Path, destination_path: Path) -> Path:
    """Stage one local shell-config checkout into the repo build context."""
    resolved_source = source_path.resolve()
    if not resolved_source.is_absolute():
        raise typer.BadParameter(
            "local shell-config source path must be absolute",
            param_hint="--shell-config-stage-from",
        )
    if not resolved_source.is_dir():
        raise typer.BadParameter(
            f"local shell-config source does not exist: {resolved_source}",
            param_hint="--shell-config-stage-from",
        )
    if not (resolved_source / "scripts" / "csm").is_file():
        raise typer.BadParameter(
            f"local shell-config source does not look like a shell-config checkout: {resolved_source}",
            param_hint="--shell-config-stage-from",
        )

    resolved_destination = destination_path.resolve()
    resolved_destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(resolved_destination, ignore_errors=True)
    shutil.copytree(
        resolved_source,
        resolved_destination,
        ignore=shutil.ignore_patterns(
            ".git",
            ".cache",
            ".local",
            ".zsh_history",
            ".DS_Store",
            "__pycache__",
        ),
    )
    return resolved_destination


def resolve_container_targets(selector: str) -> list[str]:
    """Resolve one exact, wildcard, or all-style container target selector.

    Exact names always resolve so unsupported architectures fail loudly later.
    ``all`` and wildcards skip targets the host architecture cannot build.
    """
    if selector in KNOWN_CONTAINER_TARGETS:
        return [selector]

    architecture = platforms.detect_architecture()
    matches = [
        name
        for name, target in CONTAINER_TARGETS.items()
        if (selector == "all" or fnmatch.fnmatch(name, selector))
        and target.supports_architecture(architecture)
    ]
    if matches:
        return matches

    supported = ", ".join(KNOWN_CONTAINER_TARGETS)
    raise typer.BadParameter(
        f"selector {selector!r} matched no known targets (supported: {supported})",
        param_hint="target",
    )


def resolve_single_container_target(selector: str, *, command_name: str) -> str:
    """Resolve exactly one target for commands that cannot sensibly fan out."""
    resolved_targets = resolve_container_targets(selector)
    if len(resolved_targets) == 1:
        return resolved_targets[0]

    raise typer.BadParameter(
        f"{command_name} requires exactly one target, but {selector!r} matched "
        f"{', '.join(resolved_targets)}",
        param_hint="target",
    )


def shell_text(container_name: str, shell_command: str) -> tuple[bool, str]:
    """Run one zsh login command in the container and return success plus stdout."""
    result = common.run_command(
        ["docker", "exec", container_name, "zsh", "-ilc", shell_command]
    )
    if result.returncode == 0:
        return True, result.stdout.strip()
    return False, (result.stderr or result.stdout).strip()


def doctor_manifest_path() -> Path:
    """Return the default repo-local tool manifest path used by ft."""
    return common.repo_root() / "ft" / "tools" / "tools.toml"


def tool_pool_manifest_path() -> Path:
    """Return the default repo-local canonical tool-pool manifest path."""
    return default_tool_pool_manifest_path(common.repo_root())


def build_doctor_report(targets: list[str]) -> DoctorReport:
    """Build a structured host-and-container health report for one or more targets."""
    host_checks: list[CheckResult] = []
    container_checks: list[CheckResult] = []

    repo_root = common.repo_root()
    repo_present = repo_root.is_dir()
    host_checks.append(
        CheckResult(
            stat="OK" if repo_present else "FAIL",
            check="repo_root",
            detail=str(repo_root) if repo_present else f"missing {repo_root}",
        )
    )

    manifest_path = doctor_manifest_path()
    manifest_present = manifest_path.is_file()
    host_checks.append(
        CheckResult(
            stat="OK" if manifest_present else "FAIL",
            check="tool_manifest",
            detail=str(manifest_path)
            if manifest_present
            else f"missing {manifest_path}",
        )
    )

    docker_ok, docker_detail = common.docker_available()
    host_checks.append(
        CheckResult(
            stat="OK" if docker_ok else "FAIL", check="docker", detail=docker_detail
        )
    )

    missing_images: list[str] = []
    missing_containers: list[str] = []

    for target in targets:
        container_name = container_name_for_target(target)
        image_tag = image_tag_for_target(target)
        image_present = (
            common.run_command(["docker", "image", "inspect", image_tag]).returncode
            == 0
        )
        container_status = container_status_value(target)

        if not image_present:
            missing_images.append(target)
        if container_status == "missing":
            missing_containers.append(target)

        container_checks.append(
            CheckResult(
                stat="OK" if image_present else "WARN",
                check=f"{target}_image",
                detail=image_tag if image_present else f"missing {image_tag}",
            )
        )
        container_checks.append(
            CheckResult(
                stat="OK" if container_status != "missing" else "WARN",
                check=f"{target}_container",
                detail=f"{container_name} ({container_status})",
            )
        )

    if not docker_ok:
        next_step = "install Docker or start the Docker daemon, then rerun `ft doctor`."
    elif missing_images:
        selector = missing_images[0] if len(missing_images) == 1 else "all"
        next_step = f"build missing targets with `ft container build {selector}` or one target at a time."
    elif missing_containers:
        selector = missing_containers[0] if len(missing_containers) == 1 else "all"
        next_step = f"start targets with `ft container up {selector}` or use `ft container enter <target>`."
    else:
        next_step = "use `ft container validate <target>` for a deeper shell and toolchain pass."

    return DoctorReport(
        success=all(check.stat != "FAIL" for check in host_checks),
        targets=targets,
        host_checks=host_checks,
        container_checks=container_checks,
        next_step=next_step,
    )


def render_doctor_report(report: DoctorReport) -> None:
    """Render a doctor report in the standard human-readable format."""
    common.console.print("[bold]host checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report.host_checks:
        common.emit_validation_result(
            stat=check.stat,
            check=check.check,
            detail=check.detail,
        )

    common.console.print("[bold]container checks[/bold]")
    common.console.print(f"{'stat':<4} {'check':<24} detail")
    for check in report.container_checks:
        common.emit_validation_result(
            stat=check.stat,
            check=check.check,
            detail=check.detail,
        )

    common.console.print(f"next: {report.next_step}")


def run_doctor(targets: list[str], *, json_output: bool = False) -> bool:
    """Render a small host-and-container health report for one or more targets."""
    report = build_doctor_report(targets)
    if json_output:
        common.json_dump(report.model_dump())
    else:
        render_doctor_report(report)
    return report.success


def validate_single_container_target(target: str) -> ContainerValidationReport:
    """Validate one disposable test container target and return structured results."""
    container_name = container_name_for_target(target)
    checks: list[CheckResult] = []

    def report() -> ContainerValidationReport:
        return ContainerValidationReport(
            target=target,
            container=container_name,
            success=all(check.stat != "FAIL" for check in checks),
            checks=checks,
        )

    def add_result(*, stat: str, check: str, detail: str) -> None:
        checks.append(CheckResult(stat=stat, check=check, detail=detail))

    inspect_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if inspect_result.returncode != 0:
        add_result(
            stat="FAIL",
            check="container",
            detail=f"container not found: {container_name}",
        )
        return report()

    shell_checks = [
        ("runtime_user", "whoami", "vscode"),
        (
            "active_profile",
            'print -r -- "${SHELL_CONFIG_PROFILE:-}"',
            "zsh-tll-citadel-dev-fortress",
        ),
        ("path_local_bin", 'print -r -- "$PATH"', "/home/vscode/.local/bin"),
    ]

    for check_name, command, expected in shell_checks:
        ok, output = shell_text(container_name, command)
        if not ok:
            add_result(stat="FAIL", check=check_name, detail=output)
            continue
        if check_name == "path_local_bin":
            passed = f":{expected}:" in f":{output}:"
            detail = expected if passed else f"missing {expected}"
        else:
            normalized_output = common.last_non_empty_line(output)
            passed = normalized_output == expected
            detail = (
                normalized_output
                if passed
                else f"expected {expected}, got {normalized_output or output}"
            )
        add_result(
            stat="OK" if passed else "FAIL",
            check=check_name,
            detail=detail,
        )

    for command_name in load_tool_pool_manifest(
        tool_pool_manifest_path()
    ).containers.command_checks_for(target):
        ok, output = shell_text(container_name, f"command -v -- '{command_name}'")
        normalized_output = common.last_non_empty_line(output)
        add_result(
            stat="OK" if ok else "FAIL",
            check=command_name,
            detail=normalized_output or "command not found",
        )

    ok, hud_output = shell_text(container_name, "fortress-hud")
    add_result(
        stat="OK" if ok else "FAIL",
        check="fortress_hud",
        detail="command succeeded" if ok else hud_output,
    )

    if ok:
        for expected_line in (
            "[settings] prompt_engine_resolved: starship",
            "[tools] starship: available",
            "[tools] atuin: available",
            "[tools] zoxide: available",
            "[tools] fzf: available",
        ):
            passed = expected_line in hud_output
            add_result(
                stat="OK" if passed else "FAIL",
                check="hud_expectation",
                detail=expected_line if passed else f"missing {expected_line}",
            )

    return report()


def build_single_container_target(
    target: str,
    *,
    image_tag: str | None = None,
    extra_build_args: list[str] | None = None,
    shell_config_source: str,
    shell_config_repo_url: str,
    shell_config_branch: str,
    shell_config_local_dir: str | None,
    shell_config_stage_from: Path | None,
    no_cache: bool,
) -> bool:
    """Build one disposable container image target from the repo Dockerfile."""
    dockerfile_path = dockerfile_for_target(target)
    resolved_image_tag = image_tag or image_tag_for_target(target)

    if not require_supported_container_architecture(target):
        return False

    if not dockerfile_path.is_file():
        common.console.print(f"[red]missing Dockerfile:[/red] {dockerfile_path}")
        return False

    build_command = [
        "docker",
        "buildx",
        "build",
        "--load",
    ]
    if no_cache:
        build_command.append("--no-cache")

    normalized_source = require_supported_shell_config_source(shell_config_source)
    build_command.extend(
        [
            "--build-arg",
            f"SHELL_CONFIG_SOURCE={normalized_source}",
        ]
    )
    if normalized_source == "github":
        build_command.extend(
            [
                "--build-arg",
                f"SHELL_CONFIG_REPO_URL={shell_config_repo_url}",
                "--build-arg",
                f"SHELL_CONFIG_BRANCH={shell_config_branch}",
            ]
        )
    else:
        local_stage_dir = (
            default_shell_config_stage_dir()
            if shell_config_local_dir is None
            else (common.repo_root() / shell_config_local_dir).resolve()
        )
        if shell_config_stage_from is not None:
            staged_path = stage_local_shell_config(
                shell_config_stage_from, local_stage_dir
            )
            common.console.print(
                f"[cyan]staged local shell-config:[/cyan] {staged_path}"
            )
        local_dir_for_build = relative_build_context_path(local_stage_dir)
        build_command.extend(
            [
                "--build-arg",
                f"SHELL_CONFIG_LOCAL_DIR={local_dir_for_build}",
            ]
        )
    if extra_build_args:
        for build_arg in extra_build_args:
            build_command.extend(["--build-arg", build_arg])

    build_command.extend(
        [
            "-f",
            str(dockerfile_path),
            "-t",
            resolved_image_tag,
            str(common.repo_root()),
        ]
    )
    result = common.run_streaming_command(build_command)
    return result.returncode == 0


def container_status_value(target: str) -> str:
    """Return the current Docker status value for one managed container target."""
    result = common.run_command(
        [
            "docker",
            "inspect",
            "-f",
            "{{.State.Status}}",
            container_name_for_target(target),
        ]
    )
    if result.returncode == 0:
        return result.stdout.strip()
    return "missing"


def render_container_status(targets: list[str]) -> None:
    """Render a simple status table for one or more managed container targets."""
    table = Table(title="dev-container-fortress containers")
    table.add_column("target", style="cyan")
    table.add_column("container", style="white")
    table.add_column("image", style="white")
    table.add_column("status", style="white")

    for target in targets:
        table.add_row(
            target,
            container_name_for_target(target),
            image_tag_for_target(target),
            container_status_value(target),
        )

    common.console.print(table)


def container_exists(target: str) -> bool:
    """Return whether the managed container for one target currently exists."""
    result = common.run_command(
        ["docker", "container", "inspect", container_name_for_target(target)]
    )
    return result.returncode == 0


def logs_single_container_target(target: str) -> int:
    """Follow logs for one managed disposable container target."""
    container_name = container_name_for_target(target)
    if not container_exists(target):
        common.console.print(f"[red]container not found:[/red] {container_name}")
        return 1

    result = common.run_streaming_command(
        ["docker", "logs", "--follow", container_name]
    )
    return result.returncode


def docker_exec_terminal_flags() -> list[str]:
    """Return ``docker exec`` flags that allocate a TTY only for a real terminal.

    Returns:
        ``["-it"]`` when stdin is a terminal, otherwise ``["-i"]`` so scripted,
        CI, and agent callers can still pipe input without Docker refusing to
        attach a TTY.
    """
    return ["-it"] if sys.stdin.isatty() else ["-i"]


def exec_single_container_target(target: str, command: list[str]) -> int:
    """Run one command inside one managed disposable container target."""
    container_name = container_name_for_target(target)
    if not container_exists(target):
        common.console.print(f"[red]container not found:[/red] {container_name}")
        return 1

    effective_command = (
        command
        if command
        else ["zsh", "-lc", "whoami && echo $HOME && printenv SHELL_CONFIG_PROFILE"]
    )
    result = common.run_streaming_command(
        [
            "docker",
            "exec",
            *docker_exec_terminal_flags(),
            container_name,
            *effective_command,
        ]
    )
    return result.returncode


def shell_single_container_target(target: str) -> int:
    """Open one interactive zsh login shell in one managed disposable container target."""
    return exec_single_container_target(target, ["zsh", "-il"])


def refresh_single_container_target(
    target: str,
    *,
    shell_config_source: str,
    shell_config_repo_url: str,
    shell_config_branch: str,
    shell_config_local_dir: str | None,
    shell_config_stage_from: Path | None,
    no_cache: bool,
) -> bool:
    """Rebuild one target image and replace its managed disposable container."""
    if not build_single_container_target(
        target,
        shell_config_source=shell_config_source,
        shell_config_repo_url=shell_config_repo_url,
        shell_config_branch=shell_config_branch,
        shell_config_local_dir=shell_config_local_dir,
        shell_config_stage_from=shell_config_stage_from,
        no_cache=no_cache,
    ):
        return False
    return up_single_container_target(target)


def enter_single_container_target(target: str) -> int:
    """Ensure one target is ready, then open an interactive shell inside it."""
    if not ensure_container_target_running(target):
        return 1
    return shell_single_container_target(target)


def ensure_container_target_running(target: str) -> bool:
    """Reuse, start, or create one managed container target without replacing it.

    Unlike ``_up_single_container_target``, this preserves container state.
    Replacement only happens through explicit commands such as
    ``ft container up`` or ``ft container refresh``.

    Args:
        target: Managed container target name, for example ``ubuntu``.

    Returns:
        True when the container is running afterwards, otherwise False.
    """
    container_name = container_name_for_target(target)
    state_result = common.run_command(
        [
            "docker",
            "container",
            "inspect",
            "--format",
            "{{.State.Running}}",
            container_name,
        ]
    )
    if state_result.returncode != 0:
        return up_single_container_target(target)
    if state_result.stdout.strip() == "true":
        return True

    start_result = common.run_command(["docker", "start", container_name])
    if start_result.returncode == 0:
        common.console.print(f"started existing {container_name}")
        return True
    common.console.print(
        (
            start_result.stderr
            or start_result.stdout
            or f"failed to start {container_name}"
        ).strip()
    )
    return False


def up_single_container_target(target: str) -> bool:
    """Start or replace one managed disposable container target."""
    image_tag = image_tag_for_target(target)
    container_name = container_name_for_target(target)

    image_result = common.run_command(["docker", "image", "inspect", image_tag])
    if image_result.returncode != 0 and not build_single_container_target(target):
        return False

    container_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )
    if container_result.returncode == 0:
        common.console.print(f"replacing existing container {container_name}")
        remove_result = common.run_command(["docker", "rm", "-f", container_name])
        if remove_result.returncode != 0:
            common.console.print(
                f"[red]failed to remove existing container:[/red] {container_name}"
            )
            return False

    run_command = [
        "docker",
        "run",
        "--detach",
        "--name",
        container_name,
        "--hostname",
        container_name,
    ]
    ssh_host_target_name = container_host_ssh_target_name(target)
    ssh_host_port = container_host_ssh_port(target)
    if ssh_host_target_name is not None and ssh_host_port is not None:
        public_key_path = container_host_ssh_public_key_path(target)
        run_command.extend(["--publish", f"127.0.0.1:{ssh_host_port}:2222"])
        if public_key_path is not None and public_key_path.is_file():
            run_command.extend(
                [
                    "--volume",
                    f"{public_key_path}:/tmp/dev-fortress-authorized-key:ro",
                ]
            )
        else:
            common.console.print(
                "managed SSH public key not present for "
                f"{ssh_host_target_name}; run `ft host ssh-key {ssh_host_target_name}` "
                "before starting the disposable SSH target."
            )
        run_command.extend(
            [
                image_tag,
                "sudo",
                "/usr/local/bin/start-test-target",
                "sshd",
                "/tmp/dev-fortress-authorized-key",
            ]
        )
    else:
        run_command.extend([image_tag, "sleep", "infinity"])

    run_result = common.run_command(run_command)
    if run_result.returncode == 0:
        common.console.print(f"started {container_name}")
        return True

    common.console.print(
        (
            run_result.stderr
            or run_result.stdout
            or f"failed to start {container_name}"
        ).strip()
    )
    return False


def down_single_container_target(target: str) -> bool:
    """Stop and remove one managed disposable container target when present."""
    container_name = container_name_for_target(target)
    inspect_result = common.run_command(
        ["docker", "container", "inspect", container_name]
    )

    if inspect_result.returncode != 0:
        common.console.print(f"container already absent: {container_name}")
        return True

    remove_result = common.run_command(["docker", "rm", "-f", container_name])
    if remove_result.returncode == 0:
        common.console.print(f"removed {container_name}")
        return True

    common.console.print(
        (
            remove_result.stderr
            or remove_result.stdout
            or f"failed to remove {container_name}"
        ).strip()
    )
    return False


def reset_single_container_target(target: str) -> bool:
    """Remove one managed disposable container target and its tagged image."""
    image_tag = image_tag_for_target(target)
    success = down_single_container_target(target)

    image_result = common.run_command(["docker", "image", "inspect", image_tag])
    if image_result.returncode != 0:
        common.console.print(f"image already absent: {image_tag}")
        return success

    remove_result = common.run_command(["docker", "image", "rm", "-f", image_tag])
    if remove_result.returncode == 0:
        common.console.print(f"removed image {image_tag}")
        return success

    common.console.print(
        (
            remove_result.stderr
            or remove_result.stdout
            or f"failed to remove image {image_tag}"
        ).strip()
    )
    return False
