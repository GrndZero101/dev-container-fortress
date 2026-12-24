"""Tests for the ft capacity commands."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from command_helpers import (
    SPOT_HISTORY_T0,
    SPOT_HISTORY_T1,
    aws_price_list,
    load_spot_select_module,
    runner,
)
from ft.cli import app


def test_capacity_select_without_selection_options_does_not_update_last(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Operational options alone should not update the special last preset."""
    calls: list[list[str]] = []

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.infra.default_disposable_ubuntu_capacity_presets_dir",
        lambda: tmp_path / "capacity-presets",
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "capacity",
            "select",
            "--no-cache",
            "--no-progress",
            "--no-write-tfvars",
            "--workers",
            "1",
        ],
    )

    assert result.exit_code == 0
    assert calls
    assert not (tmp_path / "capacity-presets" / "last.json").exists()


def test_capacity_select_saves_named_preset(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Capacity select should save effective selector inputs as a named preset."""
    calls: list[list[str]] = []

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.infra.default_disposable_ubuntu_capacity_presets_dir",
        lambda: tmp_path / "capacity-presets",
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "capacity",
            "select",
            "--market",
            "spot",
            "--architecture",
            "arm64",
            "--min-vcpu",
            "2",
            "--min-memory-gib",
            "8",
            "--max-spot-monthly",
            "50",
            "--exclude-families",
            "t*",
            "--sort-by",
            "discount",
            "--save-preset",
            "cheap-dev",
            "--no-progress",
            "--no-write-tfvars",
        ],
    )

    assert result.exit_code == 0
    assert calls
    preset = json.loads(
        (tmp_path / "capacity-presets" / "cheap-dev.json").read_text(encoding="utf-8")
    )
    last = json.loads(
        (tmp_path / "capacity-presets" / "last.json").read_text(encoding="utf-8")
    )
    assert preset["architecture"] == "arm64"
    assert preset["min_memory_gib"] == 8.0
    assert preset["max_spot_monthly"] == 50.0
    assert preset["exclude_families"] == "t*"
    assert preset["sort_by"] == "discount"
    assert preset == last


def test_capacity_select_loads_preset_and_applies_cli_overrides(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Explicit CLI options should override loaded capacity preset values."""
    calls: list[list[str]] = []
    presets_dir = tmp_path / "capacity-presets"
    presets_dir.mkdir()
    (presets_dir / "cheap-dev.json").write_text(
        json.dumps(
            {
                "market": "spot",
                "region": "ap-southeast-1",
                "architecture": "arm64",
                "min_vcpu": 2,
                "min_memory_gib": 8.0,
                "max_vcpu": 8,
                "max_memory_gib": 32.0,
                "max_on_demand_hourly": None,
                "families": None,
                "exclude_families": "t*",
                "instance_type": None,
                "lookback_hours": 168,
                "min_samples": 2,
                "max_hourly_price": None,
                "max_spot_monthly": 50.0,
                "sort_by": "discount",
                "volatility_weight": 2.0,
                "top": 10,
                "spot_history_fresh_ttl_minutes": 15.0,
                "include_previous_generation": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.infra.default_disposable_ubuntu_capacity_presets_dir",
        lambda: presets_dir,
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "capacity",
            "select",
            "--load-preset",
            "cheap-dev",
            "--max-spot-monthly",
            "80",
            "--sort-by",
            "score",
            "--no-progress",
            "--no-write-tfvars",
        ],
    )

    assert result.exit_code == 0
    command = calls[0]
    assert command[command.index("--architecture") + 1] == "arm64"
    assert command[command.index("--min-memory-gib") + 1] == "8.0"
    assert command[command.index("--max-spot-monthly") + 1] == "80.0"
    assert command[command.index("--sort-by") + 1] == "score"
    last = json.loads((presets_dir / "last.json").read_text(encoding="utf-8"))
    assert last["max_spot_monthly"] == 80.0
    assert last["sort_by"] == "score"


def test_capacity_select_last_loads_last_preset(
    tmp_path: Path, monkeypatch: object
) -> None:
    """--last should load the special last capacity preset."""
    calls: list[list[str]] = []
    presets_dir = tmp_path / "capacity-presets"
    presets_dir.mkdir()
    (presets_dir / "last.json").write_text(
        json.dumps(
            {
                "market": "on-demand",
                "region": "ap-southeast-1",
                "architecture": None,
                "min_vcpu": 2,
                "min_memory_gib": 4.0,
                "max_vcpu": None,
                "max_memory_gib": None,
                "max_on_demand_hourly": None,
                "families": None,
                "exclude_families": "",
                "instance_type": "t4g.medium",
                "lookback_hours": 168,
                "min_samples": 2,
                "max_hourly_price": None,
                "max_spot_monthly": None,
                "sort_by": "score",
                "volatility_weight": 2.0,
                "top": 10,
                "spot_history_fresh_ttl_minutes": 15.0,
                "include_previous_generation": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "ft.infra.default_disposable_ubuntu_capacity_presets_dir",
        lambda: presets_dir,
    )

    def fake_stream(
        command: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("ft.common.run_streaming_command", fake_stream)

    result = runner.invoke(
        app,
        [
            "infra",
            "aws-disposable-ubuntu",
            "capacity",
            "select",
            "--last",
            "--no-progress",
            "--no-write-tfvars",
        ],
    )

    assert result.exit_code == 0
    command = calls[0]
    assert command[command.index("--market") + 1] == "on-demand"
    assert command[command.index("--instance-type") + 1] == "t4g.medium"


def test_spot_selector_defaults_to_one_week_lookback() -> None:
    """Spot selector default lookback should cover one week of history."""
    module = load_spot_select_module()

    args = module.build_parser().parse_args([])

    assert args.lookback_hours == 168


def test_spot_selector_ranks_spot_candidates(monkeypatch: object) -> None:
    """Stack-local selector should rank spot candidates and emit Terraform inputs."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "t4g.small",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 2048},
                    },
                    {
                        "InstanceType": "t4g.medium",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 4096},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    },
                    {
                        "AvailabilityZone": "ap-southeast-1b",
                        "SubnetId": "subnet-b",
                    },
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.020")}
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": "t4g.medium",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.010",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": "t4g.medium",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.011",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                    {
                        "InstanceType": "t4g.medium",
                        "AvailabilityZone": "ap-southeast-1b",
                        "SpotPrice": "0.007",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": "t4g.medium",
                        "AvailabilityZone": "ap-southeast-1b",
                        "SpotPrice": "0.008",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--region",
            "ap-southeast-1",
            "--architecture",
            "arm64",
            "--min-vcpu",
            "2",
            "--min-memory-gib",
            "4",
            "--families",
            "t4g",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["selected"]["instance_type"] == "t4g.medium"
    assert payload["selected"]["availability_zone"] == "ap-southeast-1b"
    assert payload["selected"]["on_demand_price"] == 0.02
    assert payload["selected"]["spot_savings_per_hour"] == pytest.approx(0.012)
    assert payload["selected"]["spot_discount_pct"] == pytest.approx(60.0)
    assert payload["terraform_tfvars"] == {
        "architecture": "arm64",
        "enable_spot": True,
        "instance_type": "t4g.medium",
        "spot_max_price": "0.00880",
        "subnet_id": "subnet-b",
    }


def test_spot_selector_excludes_families(monkeypatch: object) -> None:
    """Family exclusions should subtract from the candidate set."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "t4g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "m7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.100")}
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": "m7g.large",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.040",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": "m7g.large",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.041",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--families",
            "t*,m*",
            "--exclude-families",
            "t*",
            "--min-memory-gib",
            "8",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["selected"]["instance_type"] == "m7g.large"
    assert all(candidate["family"] != "t4g" for candidate in payload["candidates"])


def test_spot_selector_includes_family_patterns(monkeypatch: object) -> None:
    """Family allow-lists should support fnmatch patterns."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "m7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "r7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 16384},
                    },
                    {
                        "InstanceType": "c7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 4096},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.100")}
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            instance_type = args[args.index("--instance-types") + 1]
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.040",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.041",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--families",
            "m*,r*",
            "--min-memory-gib",
            "8",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert {candidate["family"] for candidate in payload["candidates"]} == {
        "m7g",
        "r7g",
    }


def test_spot_selector_can_sort_by_discount(monkeypatch: object) -> None:
    """Discount sorting should choose the highest percentage discount candidate."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "t4g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "m7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {
                "PriceList": [
                    *aws_price_list("0.020", "t4g.large"),
                    *aws_price_list("0.200", "m7g.large"),
                ]
            }
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            instance_type = args[args.index("--instance-types") + 1]
            spot_price = "0.010" if instance_type == "t4g.large" else "0.040"
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": spot_price,
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": spot_price,
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--families",
            "t4g,m7g",
            "--min-memory-gib",
            "8",
            "--sort-by",
            "discount",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["selected"]["instance_type"] == "m7g.large"
    assert payload["selected"]["spot_discount_pct"] == pytest.approx(80.0)


def test_spot_selector_applies_size_and_price_ceilings(monkeypatch: object) -> None:
    """Maximum ceilings should remove oversized or over-budget candidates."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "m7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "m7g.2xlarge",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 8},
                        "MemoryInfo": {"SizeInMiB": 32768},
                    },
                    {
                        "InstanceType": "r7g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 16384},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {
                "PriceList": [
                    *aws_price_list("0.080", "m7g.large"),
                    *aws_price_list("0.300", "m7g.2xlarge"),
                    *aws_price_list("0.200", "r7g.large"),
                ]
            }
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            instance_type = args[args.index("--instance-types") + 1]
            spot_price = "0.080" if instance_type == "r7g.large" else "0.040"
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": spot_price,
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": spot_price,
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--families",
            "m*,r*",
            "--min-memory-gib",
            "8",
            "--max-vcpu",
            "4",
            "--max-memory-gib",
            "16",
            "--max-on-demand-hourly",
            "0.25",
            "--max-spot-monthly",
            "35",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["selected"]["instance_type"] == "m7g.large"
    assert {candidate["instance_type"] for candidate in payload["candidates"]} == {
        "m7g.large"
    }
    assert payload["requested"]["max_spot_monthly"] == 35.0


def test_spot_selector_uses_x86_defaults_for_amd64(monkeypatch: object) -> None:
    """amd64 should use x86 default families instead of ARM families."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "m7i.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["x86_64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "t4g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.120")}
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            assert "m7i.large" in args
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": "m7i.large",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.050",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": "m7i.large",
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.051",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--architecture",
            "amd64",
            "--min-memory-gib",
            "8",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["requested"]["architecture"] == "amd64"
    assert "m7i" in payload["requested"]["families"]
    assert payload["selected"]["instance_type"] == "m7i.large"
    assert payload["terraform_tfvars"]["architecture"] == "amd64"


def test_spot_selector_without_architecture_uses_all_families(
    monkeypatch: object,
) -> None:
    """Omitting architecture should not apply an implicit family allow-list."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            assert not any(
                str(arg).startswith("Name=processor-info.supported-architecture")
                for arg in args
            )
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "m7i.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["x86_64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                    {
                        "InstanceType": "t4g.large",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 8192},
                    },
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.120")}
        if args[:2] == ["ec2", "describe-spot-price-history"]:
            instance_type = args[args.index("--instance-types") + 1]
            return {
                "SpotPriceHistory": [
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.050",
                        "Timestamp": SPOT_HISTORY_T0.isoformat(),
                    },
                    {
                        "InstanceType": instance_type,
                        "AvailabilityZone": "ap-southeast-1a",
                        "SpotPrice": "0.051",
                        "Timestamp": SPOT_HISTORY_T1.isoformat(),
                    },
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "spot",
            "--min-memory-gib",
            "8",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["requested"]["architecture"] is None
    assert payload["requested"]["families"] == []
    assert {candidate["instance_type"] for candidate in payload["candidates"]} == {
        "m7i.large",
        "t4g.large",
    }


def test_spot_selector_reuses_cached_metadata(
    tmp_path: Path, monkeypatch: object
) -> None:
    """Cacheable metadata should be reused across selector runs."""
    module = load_spot_select_module()
    call_counts: dict[tuple[str, str], int] = {}

    def count(args: list[str]) -> None:
        key = (args[0], args[1])
        call_counts[key] = call_counts.get(key, 0) + 1

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        count(args)
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "t4g.medium",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 4096},
                    }
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.040")}
        if args[:2] == ["ec2", "describe-instance-type-offerings"]:
            return {
                "InstanceTypeOfferings": [
                    {
                        "InstanceType": "t4g.medium",
                        "Location": "ap-southeast-1a",
                    }
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    argv = [
        "--market",
        "on-demand",
        "--cache-root",
        str(tmp_path / "cache"),
    ]

    module.select_capacity(module.build_parser().parse_args(argv))
    module.select_capacity(module.build_parser().parse_args(argv))

    assert call_counts[("ec2", "describe-instance-types")] == 1
    assert call_counts[("ec2", "describe-vpcs")] == 1
    assert call_counts[("ec2", "describe-subnets")] == 1
    assert call_counts[("pricing", "get-products")] == 1
    assert call_counts[("ec2", "describe-instance-type-offerings")] == 1


def test_spot_selector_can_emit_on_demand_tfvars(monkeypatch: object) -> None:
    """On-demand mode should disable Spot while preserving selected host shape."""
    module = load_spot_select_module()

    def fake_run_aws(region: str, args: list[str]) -> dict[str, object]:
        if args[:2] == ["ec2", "describe-instance-types"]:
            return {
                "InstanceTypes": [
                    {
                        "InstanceType": "t4g.medium",
                        "ProcessorInfo": {"SupportedArchitectures": ["arm64"]},
                        "VCpuInfo": {"DefaultVCpus": 2},
                        "MemoryInfo": {"SizeInMiB": 4096},
                    }
                ]
            }
        if args[:2] == ["ec2", "describe-vpcs"]:
            return {"Vpcs": [{"VpcId": "vpc-123"}]}
        if args[:2] == ["ec2", "describe-subnets"]:
            return {
                "Subnets": [
                    {
                        "AvailabilityZone": "ap-southeast-1a",
                        "SubnetId": "subnet-a",
                    }
                ]
            }
        if args[:2] == ["pricing", "get-products"]:
            return {"PriceList": aws_price_list("0.040")}
        if args[:2] == ["ec2", "describe-instance-type-offerings"]:
            return {
                "InstanceTypeOfferings": [
                    {
                        "InstanceType": "t4g.medium",
                        "Location": "ap-southeast-1a",
                    }
                ]
            }
        raise AssertionError(args)

    monkeypatch.setattr(module, "_run_aws", fake_run_aws)
    args = module.build_parser().parse_args(
        [
            "--market",
            "on-demand",
            "--region",
            "ap-southeast-1",
            "--instance-type",
            "t4g.medium",
            "--no-cache",
        ]
    )

    payload = module.select_capacity(args)

    assert payload["selected"]["market"] == "on-demand"
    assert payload["selected"]["on_demand_price"] == 0.04
    assert payload["selected"]["on_demand_price_monthly"] == pytest.approx(29.22)
    assert payload["terraform_tfvars"] == {
        "architecture": "arm64",
        "enable_spot": False,
        "instance_type": "t4g.medium",
        "spot_max_price": None,
        "subnet_id": "subnet-a",
    }
