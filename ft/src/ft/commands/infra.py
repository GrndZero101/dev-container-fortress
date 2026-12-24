"""Terraform-backed infrastructure commands: `ft infra`."""

from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Annotated

import typer
from rich.live import Live
from rich.table import Table

from ft import (
    common,
    infra,
)
from ft.fleet_check import (
    PASSED,
    HostCheck,
    format_duration,
    markdown_summary,
    run_fleet_checks,
)

infra_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Run thin Terraform-backed infrastructure workflows that feed the "
        "existing Dev Fortress host loop."
    ),
)


aws_disposable_ubuntu_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Operate the disposable Ubuntu AWS Terraform stack with Dev Fortress "
        "managed SSH keys and host-target import wiring."
    ),
)


aws_test_fleet_app = typer.Typer(
    no_args_is_help=False,
    help=(
        "Operate the short-lived multi-OS EC2 verification fleet: one apply "
        "creates every host, one destroy removes them all."
    ),
)


aws_disposable_ubuntu_capacity_app = typer.Typer(
    no_args_is_help=False,
    help=("Select EC2 capacity inputs for the disposable Ubuntu Terraform stack."),
)


infra_app.add_typer(aws_disposable_ubuntu_app, name="aws-disposable-ubuntu")


infra_app.add_typer(aws_test_fleet_app, name="aws-test-fleet")


aws_disposable_ubuntu_app.add_typer(aws_disposable_ubuntu_capacity_app, name="capacity")


@infra_app.callback(invoke_without_command=True)
def infra_callback(context: typer.Context) -> None:
    """Render infra-group help when no infra subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@aws_disposable_ubuntu_app.callback(invoke_without_command=True)
def aws_disposable_ubuntu_callback(context: typer.Context) -> None:
    """Render disposable-Ubuntu infra help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@aws_test_fleet_app.callback(invoke_without_command=True)
def aws_test_fleet_callback(context: typer.Context) -> None:
    """Render test-fleet infra help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@aws_disposable_ubuntu_capacity_app.callback(invoke_without_command=True)
def aws_disposable_ubuntu_capacity_callback(context: typer.Context) -> None:
    """Render disposable-Ubuntu capacity help when no subcommand is passed."""
    if context.invoked_subcommand is None:
        common.console.print(context.get_help())
        raise typer.Exit()


@aws_disposable_ubuntu_app.command("plan")
def infra_aws_disposable_ubuntu_plan(
    terraform_dir: Annotated[
        Path,
        typer.Option(
            "--terraform-dir",
            show_default="infra/aws-disposable-ubuntu in the checkout",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Terraform working directory for the disposable Ubuntu stack.",
        ),
    ] = infra.default_disposable_ubuntu_terraform_dir(),
    seed_config: Annotated[
        Path,
        typer.Option(
            "--seed-config",
            show_default="infra/aws-disposable-ubuntu/hosts.seed.toml in the checkout",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Seed host manifest used to derive the managed SSH key.",
        ),
    ] = infra.default_disposable_ubuntu_seed_config_path(),
    target_name: Annotated[
        str,
        typer.Option(
            "--target-name",
            help="Managed SSH key and Terraform host target name to use.",
        ),
    ] = "dev-fortress-ec2-dev",
) -> None:
    """Run terraform init, validate, and plan for the disposable Ubuntu stack."""
    for terraform_args in (["init"], ["validate"], ["plan"]):
        exit_code = infra.run_disposable_ubuntu_terraform(
            terraform_args,
            terraform_dir=terraform_dir,
            target_name=target_name,
            seed_config_path=seed_config,
        )
        if exit_code != 0:
            raise typer.Exit(code=exit_code)


@aws_disposable_ubuntu_app.command("apply")
def infra_aws_disposable_ubuntu_apply(
    terraform_dir: Annotated[
        Path,
        typer.Option(
            "--terraform-dir",
            show_default="infra/aws-disposable-ubuntu in the checkout",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Terraform working directory for the disposable Ubuntu stack.",
        ),
    ] = infra.default_disposable_ubuntu_terraform_dir(),
    seed_config: Annotated[
        Path,
        typer.Option(
            "--seed-config",
            show_default="infra/aws-disposable-ubuntu/hosts.seed.toml in the checkout",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Seed host manifest used to derive the managed SSH key.",
        ),
    ] = infra.default_disposable_ubuntu_seed_config_path(),
    target_name: Annotated[
        str,
        typer.Option(
            "--target-name",
            help="Managed SSH key and Terraform host target name to use.",
        ),
    ] = "dev-fortress-ec2-dev",
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Optional host target config path. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
    auto_import: Annotated[
        bool,
        typer.Option(
            "--auto-import/--no-auto-import",
            help="Import the Terraform host target into hosts.toml after apply.",
        ),
    ] = True,
    auto_approve: Annotated[
        bool,
        typer.Option(
            "--auto-approve",
            help="Pass -auto-approve to terraform apply.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render the import result as structured JSON when auto-importing.",
        ),
    ] = False,
) -> None:
    """Run terraform init, validate, and apply for the disposable Ubuntu stack."""
    for terraform_args in (["init"], ["validate"]):
        exit_code = infra.run_disposable_ubuntu_terraform(
            terraform_args,
            terraform_dir=terraform_dir,
            target_name=target_name,
            seed_config_path=seed_config,
        )
        if exit_code != 0:
            raise typer.Exit(code=exit_code)

    apply_args = ["apply"]
    if auto_approve:
        apply_args.append("-auto-approve")
    exit_code = infra.run_disposable_ubuntu_terraform(
        apply_args,
        terraform_dir=terraform_dir,
        target_name=target_name,
        seed_config_path=seed_config,
    )
    if exit_code != 0:
        raise typer.Exit(code=exit_code)
    if not auto_import:
        return

    payload = infra.import_terraform_host_targets(terraform_dir, config)
    if json_output:
        common.json_dump(payload)
        return

    table = Table(title="Disposable Ubuntu apply", show_header=False)
    table.add_column("key", style="cyan")
    table.add_column("value", style="white")
    table.add_row("config", str(payload["config"]))
    table.add_row("terraform_dir", str(payload["terraform_dir"]))
    table.add_row("target_name", target_name)
    table.add_row(
        "imported_targets",
        ", ".join(str(name) for name in payload["imported_targets"]),
    )
    table.add_row("total_targets", str(payload["total_targets"]))
    common.console.print(table)


@aws_disposable_ubuntu_app.command("destroy")
def infra_aws_disposable_ubuntu_destroy(
    terraform_dir: Annotated[
        Path,
        typer.Option(
            "--terraform-dir",
            show_default="infra/aws-disposable-ubuntu in the checkout",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Terraform working directory for the disposable Ubuntu stack.",
        ),
    ] = infra.default_disposable_ubuntu_terraform_dir(),
    seed_config: Annotated[
        Path,
        typer.Option(
            "--seed-config",
            show_default="infra/aws-disposable-ubuntu/hosts.seed.toml in the checkout",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help="Seed host manifest used to derive the managed SSH key.",
        ),
    ] = infra.default_disposable_ubuntu_seed_config_path(),
    target_name: Annotated[
        str,
        typer.Option(
            "--target-name",
            help="Managed SSH key and Terraform host target name to use.",
        ),
    ] = "dev-fortress-ec2-dev",
    auto_approve: Annotated[
        bool,
        typer.Option(
            "--auto-approve",
            help="Pass -auto-approve to terraform destroy.",
        ),
    ] = False,
) -> None:
    """Run terraform init and destroy for the disposable Ubuntu stack."""
    exit_code = infra.run_disposable_ubuntu_terraform(
        ["init"],
        terraform_dir=terraform_dir,
        target_name=target_name,
        seed_config_path=seed_config,
    )
    if exit_code != 0:
        raise typer.Exit(code=exit_code)

    destroy_args = ["destroy"]
    if auto_approve:
        destroy_args.append("-auto-approve")
    exit_code = infra.run_disposable_ubuntu_terraform(
        destroy_args,
        terraform_dir=terraform_dir,
        target_name=target_name,
        seed_config_path=seed_config,
    )
    if exit_code != 0:
        raise typer.Exit(code=exit_code)


TEST_FLEET_SET_HELP = (
    "Host set to use from now on: lts (Ubuntu LTS on amd64 and arm64, the "
    "default) or full (every OS target on both architectures). Saved for later runs."
)


@aws_test_fleet_app.command("plan")
def infra_aws_test_fleet_plan(
    fleet_set: Annotated[
        str | None, typer.Option("--set", help=TEST_FLEET_SET_HELP)
    ] = None,
) -> None:
    """Run terraform init, validate, and plan for the EC2 test fleet."""
    infra.save_test_fleet_set(fleet_set)
    infra_aws_disposable_ubuntu_plan(
        terraform_dir=infra.default_test_fleet_terraform_dir(),
        seed_config=infra.default_test_fleet_seed_config_path(),
        target_name=infra.TEST_FLEET_NAME,
    )


@aws_test_fleet_app.command("apply")
def infra_aws_test_fleet_apply(
    fleet_set: Annotated[
        str | None, typer.Option("--set", help=TEST_FLEET_SET_HELP)
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Optional host target config path. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
    auto_approve: Annotated[
        bool,
        typer.Option(
            "--auto-approve",
            help="Pass -auto-approve to terraform apply.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Render the import result as structured JSON.",
        ),
    ] = False,
) -> None:
    """Apply the EC2 test fleet, then import every host into hosts.toml."""
    infra.save_test_fleet_set(fleet_set)
    infra_aws_disposable_ubuntu_apply(
        terraform_dir=infra.default_test_fleet_terraform_dir(),
        seed_config=infra.default_test_fleet_seed_config_path(),
        target_name=infra.TEST_FLEET_NAME,
        config=config,
        auto_import=True,
        auto_approve=auto_approve,
        json_output=json_output,
    )
    current = {
        target.name
        for target in infra.terraform_host_target_manifest(
            infra.default_test_fleet_terraform_dir()
        ).targets
    }
    removed = infra.prune_test_fleet_targets(config, keep=current)
    if removed and not json_output:
        common.console.print(
            f"removed fleet targets no longer in the fleet: {', '.join(removed)}"
        )


@aws_test_fleet_app.command("destroy")
def infra_aws_test_fleet_destroy(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Optional host target config path. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
    auto_approve: Annotated[
        bool,
        typer.Option(
            "--auto-approve",
            help="Pass -auto-approve to terraform destroy.",
        ),
    ] = False,
) -> None:
    """Destroy every host in the EC2 test fleet and drop them from hosts.toml."""
    infra_aws_disposable_ubuntu_destroy(
        terraform_dir=infra.default_test_fleet_terraform_dir(),
        seed_config=infra.default_test_fleet_seed_config_path(),
        target_name=infra.TEST_FLEET_NAME,
        auto_approve=auto_approve,
    )
    removed = infra.prune_test_fleet_targets(config, keep=set())
    if removed:
        common.console.print(f"removed fleet targets: {', '.join(removed)}")


@aws_test_fleet_app.command("check")
def infra_aws_test_fleet_check(
    selector: Annotated[
        str,
        typer.Option(
            "--only",
            help="Shell-style pattern over fleet host names, such as '*ubuntu-2604*'.",
        ),
    ] = "*",
    ref: Annotated[
        str | None,
        typer.Option(
            "--ref",
            help=(
                "Branch, tag, or commit for the Ubuntu one-liner checks to install. "
                "Defaults to main; push a branch before testing it."
            ),
        ),
    ] = None,
    timeout_minutes: Annotated[
        int,
        typer.Option("--timeout", min=1, help="Limit for each check step, in minutes."),
    ] = 25,
    markdown: Annotated[
        bool,
        typer.Option("--markdown", help="Also print the results as a markdown table."),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
            help=(
                "Optional host target config path. Defaults to FT_HOST_CONFIG "
                "or the XDG-managed hosts.toml path."
            ),
        ),
    ] = None,
) -> None:
    """Run every fleet host's check in parallel and report the results.

    Ubuntu hosts run the one-liner on the box, then again, which must report
    changed=0. Other OSes run `ft host validate` from this machine. Each step
    is logged under the XDG state directory.
    """
    started_at = time.strftime("%Y%m%d-%H%M%S")
    log_dir = common.dev_fortress_state_root() / "fleet-runs" / started_at
    checks = infra.fleet_host_checks(selector, ref=ref, config=config, log_dir=log_dir)
    common.console.print(
        f"checking {len(checks)} fleet host(s) against "
        f"{ref or 'main'}; logs in {log_dir}"
    )

    lock = threading.Lock()
    if common.console.is_terminal:
        with Live(
            get_renderable=lambda: infra.fleet_check_table(checks),
            console=common.console,
            refresh_per_second=2,
        ):
            run_fleet_checks(
                checks, timeout_seconds=timeout_minutes * 60, on_update=lambda _: None
            )
    else:

        def report(check: HostCheck) -> None:
            """Print one progress line per phase start and per finish."""
            if not check.phase:
                return
            with lock:
                common.console.print(
                    f"{check.host}: {check.status} {check.phase} "
                    f"{format_duration(check.elapsed())}"
                )

        run_fleet_checks(checks, timeout_seconds=timeout_minutes * 60, on_update=report)
        common.console.print(infra.fleet_check_table(checks))

    if markdown:
        # Plain output: Rich would wrap the rows and break the table.
        typer.echo(markdown_summary(checks))
    failed = [check.host for check in checks if check.status != PASSED]
    if failed:
        common.console.print(
            f"[red]failed:[/red] {', '.join(failed)}; logs in {log_dir}"
        )
        raise typer.Exit(code=1)
    common.console.print(f"[green]all {len(checks)} fleet checks passed[/green]")


@aws_disposable_ubuntu_capacity_app.command("select")
def infra_aws_disposable_ubuntu_capacity_select(
    context: typer.Context,
    market: Annotated[
        str,
        typer.Option(
            "--market",
            help="Capacity market to select: spot for cheaper disposable hosts or on-demand for stability.",
        ),
    ] = "spot",
    region: Annotated[
        str,
        typer.Option(
            "--region",
            help="AWS region to inspect for instance capacity.",
        ),
    ] = "ap-southeast-1",
    architecture: Annotated[
        str | None,
        typer.Option(
            "--architecture",
            help="Optional instance architecture filter: arm64, amd64, or x86_64.",
        ),
    ] = None,
    min_vcpu: Annotated[
        int,
        typer.Option(
            "--min-vcpu",
            min=1,
            help="Minimum vCPU count.",
        ),
    ] = 2,
    min_memory_gib: Annotated[
        float,
        typer.Option(
            "--min-memory-gib",
            min=0.5,
            help="Minimum memory in GiB.",
        ),
    ] = 4.0,
    max_vcpu: Annotated[
        int | None,
        typer.Option(
            "--max-vcpu",
            min=1,
            help="Optional maximum vCPU count ceiling.",
        ),
    ] = None,
    max_memory_gib: Annotated[
        float | None,
        typer.Option(
            "--max-memory-gib",
            min=0.5,
            help="Optional maximum memory ceiling in GiB.",
        ),
    ] = None,
    max_on_demand_hourly: Annotated[
        float | None,
        typer.Option(
            "--max-on-demand-hourly",
            min=0.0,
            help="Optional maximum on-demand USD hourly price ceiling.",
        ),
    ] = None,
    families: Annotated[
        str | None,
        typer.Option(
            "--families",
            help="Optional comma-separated EC2 family patterns to consider, in fallback preference order.",
        ),
    ] = None,
    exclude_families: Annotated[
        str,
        typer.Option(
            "--exclude-families",
            help="Comma-separated EC2 family patterns to remove from the candidate set.",
        ),
    ] = "",
    instance_type: Annotated[
        str | None,
        typer.Option(
            "--instance-type",
            help="Optional exact instance type override within the requested spec.",
        ),
    ] = None,
    lookback_hours: Annotated[
        int,
        typer.Option(
            "--lookback-hours",
            min=1,
            help="Spot price history window used for spot selection.",
        ),
    ] = 168,
    min_samples: Annotated[
        int,
        typer.Option(
            "--min-samples",
            min=1,
            help="Minimum spot price history samples required per instance type and AZ.",
        ),
    ] = 2,
    max_hourly_price: Annotated[
        float | None,
        typer.Option(
            "--max-hourly-price",
            min=0.0,
            help="Optional maximum current spot price in USD per hour.",
        ),
    ] = None,
    max_spot_monthly: Annotated[
        float | None,
        typer.Option(
            "--max-spot-monthly",
            min=0.0,
            help="Optional maximum current spot price in USD per month.",
        ),
    ] = None,
    sort_by: Annotated[
        str,
        typer.Option(
            "--sort-by",
            help="Candidate ordering: score, spot-price, discount, savings, on-demand-price, vcpu, or memory.",
        ),
    ] = "score",
    volatility_weight: Annotated[
        float,
        typer.Option(
            "--volatility-weight",
            min=0.0,
            help="Multiplier applied to spot price standard deviation while ranking.",
        ),
    ] = 2.0,
    load_preset: Annotated[
        str | None,
        typer.Option(
            "--load-preset",
            help="Load capacity selector inputs from a named preset before applying explicit CLI overrides.",
        ),
    ] = None,
    save_preset: Annotated[
        str | None,
        typer.Option(
            "--save-preset",
            help="Save the effective capacity selector inputs as a named preset after successful selection.",
        ),
    ] = None,
    last: Annotated[
        bool,
        typer.Option(
            "--last",
            help="Load the special last capacity selector preset.",
        ),
    ] = False,
    top: Annotated[
        int,
        typer.Option(
            "--top",
            min=1,
            help="Number of ranked candidates to include in JSON output.",
        ),
    ] = 10,
    workers: Annotated[
        int,
        typer.Option(
            "--workers",
            min=1,
            help="Maximum concurrent Spot history fetch workers.",
        ),
    ] = 8,
    spot_history_fresh_ttl_minutes: Annotated[
        float,
        typer.Option(
            "--spot-history-fresh-ttl-minutes",
            min=0.0,
            help="Minutes to trust cached Spot history before refreshing incrementally.",
        ),
    ] = 15,
    include_previous_generation: Annotated[
        bool,
        typer.Option(
            "--include-previous-generation",
            help="Include previous-generation EC2 instance types.",
        ),
    ] = False,
    cache: Annotated[
        bool,
        typer.Option(
            "--cache/--no-cache",
            help="Reuse XDG-local AWS discovery cache where possible.",
        ),
    ] = True,
    refresh_cache: Annotated[
        bool,
        typer.Option(
            "--refresh-cache",
            help="Ignore cached AWS discovery data and repopulate it.",
        ),
    ] = False,
    cache_root: Annotated[
        Path | None,
        typer.Option(
            "--cache-root",
            file_okay=False,
            dir_okay=True,
            resolve_path=True,
            help="Override the selector cache directory.",
        ),
    ] = None,
    instance_types_cache_ttl_hours: Annotated[
        float,
        typer.Option(
            "--instance-types-cache-ttl-hours",
            min=0.0,
            help="TTL for EC2 instance type metadata cache.",
        ),
    ] = 168,
    subnets_cache_ttl_hours: Annotated[
        float,
        typer.Option(
            "--subnets-cache-ttl-hours",
            min=0.0,
            help="TTL for default VPC subnet discovery cache.",
        ),
    ] = 1,
    offerings_cache_ttl_hours: Annotated[
        float,
        typer.Option(
            "--offerings-cache-ttl-hours",
            min=0.0,
            help="TTL for instance type AZ offerings cache.",
        ),
    ] = 6,
    pricing_cache_ttl_hours: Annotated[
        float,
        typer.Option(
            "--pricing-cache-ttl-hours",
            min=0.0,
            help="TTL for on-demand pricing cache.",
        ),
    ] = 24,
    progress: Annotated[
        bool | None,
        typer.Option(
            "--progress/--no-progress",
            help="Show selector progress on stderr. Defaults to auto when stderr is a TTY.",
        ),
    ] = None,
    write_tfvars: Annotated[
        bool,
        typer.Option(
            "--write-tfvars/--no-write-tfvars",
            help="Write Terraform auto tfvars for the selected capacity mode.",
        ),
    ] = True,
    tfvars_path: Annotated[
        Path,
        typer.Option(
            "--tfvars-path",
            show_default="infra/aws-disposable-ubuntu/capacity.auto.tfvars.json in the checkout",
            dir_okay=False,
            resolve_path=True,
            help="Terraform auto tfvars path to write when --write-tfvars is enabled.",
        ),
    ] = infra.default_disposable_ubuntu_capacity_tfvars_path(),
) -> None:
    """Select Spot or on-demand EC2 inputs for the disposable Ubuntu stack."""
    if load_preset is not None and last:
        raise typer.BadParameter(
            "--load-preset and --last cannot be used together",
            param_hint="--load-preset",
        )

    capacity_values: dict[str, object] = {
        "market": market,
        "region": region,
        "architecture": architecture,
        "min_vcpu": min_vcpu,
        "min_memory_gib": min_memory_gib,
        "max_vcpu": max_vcpu,
        "max_memory_gib": max_memory_gib,
        "max_on_demand_hourly": max_on_demand_hourly,
        "families": families,
        "exclude_families": exclude_families,
        "instance_type": instance_type,
        "lookback_hours": lookback_hours,
        "min_samples": min_samples,
        "max_hourly_price": max_hourly_price,
        "max_spot_monthly": max_spot_monthly,
        "sort_by": sort_by,
        "volatility_weight": volatility_weight,
        "top": top,
        "spot_history_fresh_ttl_minutes": spot_history_fresh_ttl_minutes,
        "include_previous_generation": include_previous_generation,
    }
    loaded_preset_name = "last" if last else load_preset
    if loaded_preset_name is not None:
        capacity_values = infra.resolve_capacity_preset_values(
            context,
            capacity_values,
            infra.load_capacity_preset(loaded_preset_name),
        )

    market = str(capacity_values["market"])
    region = str(capacity_values["region"])
    architecture = (
        str(capacity_values["architecture"])
        if capacity_values["architecture"] is not None
        else None
    )
    min_vcpu = int(capacity_values["min_vcpu"])
    min_memory_gib = float(capacity_values["min_memory_gib"])
    max_vcpu = (
        int(capacity_values["max_vcpu"])
        if capacity_values["max_vcpu"] is not None
        else None
    )
    max_memory_gib = (
        float(capacity_values["max_memory_gib"])
        if capacity_values["max_memory_gib"] is not None
        else None
    )
    max_on_demand_hourly = (
        float(capacity_values["max_on_demand_hourly"])
        if capacity_values["max_on_demand_hourly"] is not None
        else None
    )
    families = (
        str(capacity_values["families"])
        if capacity_values["families"] is not None
        else None
    )
    exclude_families = str(capacity_values["exclude_families"])
    instance_type = (
        str(capacity_values["instance_type"])
        if capacity_values["instance_type"] is not None
        else None
    )
    lookback_hours = int(capacity_values["lookback_hours"])
    min_samples = int(capacity_values["min_samples"])
    max_hourly_price = (
        float(capacity_values["max_hourly_price"])
        if capacity_values["max_hourly_price"] is not None
        else None
    )
    max_spot_monthly = (
        float(capacity_values["max_spot_monthly"])
        if capacity_values["max_spot_monthly"] is not None
        else None
    )
    sort_by = str(capacity_values["sort_by"])
    volatility_weight = float(capacity_values["volatility_weight"])
    top = int(capacity_values["top"])
    spot_history_fresh_ttl_minutes = float(
        capacity_values["spot_history_fresh_ttl_minutes"]
    )
    include_previous_generation = bool(capacity_values["include_previous_generation"])
    capacity_values = {
        "market": market,
        "region": region,
        "architecture": architecture,
        "min_vcpu": min_vcpu,
        "min_memory_gib": min_memory_gib,
        "max_vcpu": max_vcpu,
        "max_memory_gib": max_memory_gib,
        "max_on_demand_hourly": max_on_demand_hourly,
        "families": families,
        "exclude_families": exclude_families,
        "instance_type": instance_type,
        "lookback_hours": lookback_hours,
        "min_samples": min_samples,
        "max_hourly_price": max_hourly_price,
        "max_spot_monthly": max_spot_monthly,
        "sort_by": sort_by,
        "volatility_weight": volatility_weight,
        "top": top,
        "spot_history_fresh_ttl_minutes": spot_history_fresh_ttl_minutes,
        "include_previous_generation": include_previous_generation,
    }

    if market not in {"spot", "on-demand"}:
        raise typer.BadParameter(
            "market must be either spot or on-demand",
            param_hint="--market",
        )
    if shutil.which("aws") is None:
        common.console.print("aws CLI not found in PATH")
        raise typer.Exit(code=1)

    selector_script = infra.disposable_ubuntu_capacity_selector_script()
    if not selector_script.is_file():
        raise typer.BadParameter(
            f"capacity selector script not found: {selector_script}",
            param_hint="--terraform-dir",
        )

    command = [
        sys.executable,
        str(selector_script),
        "--market",
        market,
        "--region",
        region,
        "--min-vcpu",
        str(min_vcpu),
        "--min-memory-gib",
        str(min_memory_gib),
        "--sort-by",
        sort_by,
        "--exclude-families",
        exclude_families,
        "--lookback-hours",
        str(lookback_hours),
        "--min-samples",
        str(min_samples),
        "--volatility-weight",
        str(volatility_weight),
        "--top",
        str(top),
        "--workers",
        str(workers),
        "--spot-history-fresh-ttl-minutes",
        str(spot_history_fresh_ttl_minutes),
        "--instance-types-cache-ttl-hours",
        str(instance_types_cache_ttl_hours),
        "--subnets-cache-ttl-hours",
        str(subnets_cache_ttl_hours),
        "--offerings-cache-ttl-hours",
        str(offerings_cache_ttl_hours),
        "--pricing-cache-ttl-hours",
        str(pricing_cache_ttl_hours),
    ]
    if architecture is not None:
        command.extend(["--architecture", architecture])
    if families is not None:
        command.extend(["--families", families])
    if instance_type is not None:
        command.extend(["--instance-type", instance_type])
    if max_vcpu is not None:
        command.extend(["--max-vcpu", str(max_vcpu)])
    if max_memory_gib is not None:
        command.extend(["--max-memory-gib", str(max_memory_gib)])
    if max_on_demand_hourly is not None:
        command.extend(["--max-on-demand-hourly", str(max_on_demand_hourly)])
    if max_hourly_price is not None:
        command.extend(["--max-hourly-price", str(max_hourly_price)])
    if max_spot_monthly is not None:
        command.extend(["--max-spot-monthly", str(max_spot_monthly)])
    if include_previous_generation:
        command.append("--include-previous-generation")
    if not cache:
        command.append("--no-cache")
    if refresh_cache:
        command.append("--refresh-cache")
    if cache_root is not None:
        command.extend(["--cache-root", str(cache_root)])
    if progress is True:
        command.append("--progress")
    elif progress is False:
        command.append("--no-progress")
    if write_tfvars:
        command.extend(["--write-tfvars", str(tfvars_path)])

    exit_code = common.run_streaming_command(command).returncode
    if exit_code != 0:
        raise typer.Exit(code=exit_code)
    if (
        loaded_preset_name is not None
        or save_preset is not None
        or infra.capacity_selection_was_explicit(context)
    ):
        infra.save_capacity_preset("last", capacity_values)
    if save_preset is not None:
        infra.save_capacity_preset(save_preset, capacity_values)
