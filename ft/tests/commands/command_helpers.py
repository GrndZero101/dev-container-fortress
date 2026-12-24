"""Shared builders and fakes for the ft command tests."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

runner = CliRunner()


# Spot price history fixtures must sit inside the selector's lookback window,
# which is measured back from the real current time.
SPOT_HISTORY_T1 = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


SPOT_HISTORY_T0 = SPOT_HISTORY_T1 - timedelta(hours=1)


def load_spot_select_module() -> object:
    """Load the stack-local capacity selector module for focused tests."""
    module_path = (
        Path(__file__).parents[3] / "infra" / "aws-disposable-ubuntu" / "spot_select.py"
    )
    spec = importlib.util.spec_from_file_location(
        "aws_disposable_spot_select", module_path
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def aws_price_list(hourly_price: str, instance_type: str = "t4g.medium") -> list[str]:
    """Return one minimal AWS Pricing API PriceList payload."""
    return [
        json.dumps(
            {
                "product": {
                    "attributes": {
                        "instanceType": instance_type,
                    }
                },
                "terms": {
                    "OnDemand": {
                        "test-term": {
                            "priceDimensions": {
                                "test-dimension": {
                                    "pricePerUnit": {"USD": hourly_price}
                                }
                            }
                        }
                    }
                },
            }
        )
    ]


def write_host_config(tmp_path: Path) -> Path:
    """Write a small host-target config for CLI tests."""
    config_path = tmp_path / "hosts.toml"
    config_path.write_text(
        """[[targets]]
name = "localhost"
kind = "workstation"
connection = "local"
auth_method = "local"
tags = ["local", "bootstrap"]

[[targets]]
name = "dev-fortress-ubuntu"
kind = "docker"
connection = "ssh"
host = "127.0.0.1"
port = 2222
user = "vscode"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-ubuntu"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["docker", "ubuntu"]

[[targets]]
name = "dev-fortress-alpine"
kind = "docker"
connection = "ssh"
host = "127.0.0.1"
port = 2223
user = "vscode"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-alpine"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["docker", "alpine"]

[[targets]]
name = "workstation-example"
kind = "workstation"
connection = "ssh"
host = "workstation.example.internal"
user = "devops"
auth_method = "ssh_key"
ssh_key_name = "workstation-devops"
tags = ["ssh", "workstation"]

[[targets]]
name = "dev-fortress-ec2-dev"
kind = "cloud"
connection = "ssh"
host = "ec2.example.internal"
user = "ubuntu"
auth_method = "ssh_key"
ssh_key_name = "dev-fortress-ec2-dev"
ansible_python_interpreter = "/usr/bin/python3"
tags = ["ssh", "ubuntu", "cloud", "disposable"]
""",
        encoding="utf-8",
    )
    return config_path


def fleet_target_block(name: str, key: str = "dev-fortress-fleet") -> str:
    """Return one host-target TOML block for fleet pruning tests."""
    return f"""[[targets]]
name = "{name}"
kind = "cloud"
connection = "ssh"
host = "{name}.example.internal"
user = "ubuntu"
auth_method = "ssh_key"
ssh_key_name = "{key}"
tags = ["ssh", "cloud"]
"""


def fake_workspace_up_run(
    commands: list[list[str]],
) -> Callable[[list[str]], subprocess.CompletedProcess[str]]:
    """Return a fake ``_run_command`` for a workspace whose image exists."""

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        missing = command[:3] == ["docker", "container", "inspect"]
        return subprocess.CompletedProcess(
            command, 1 if missing else 0, stdout="", stderr=""
        )

    return fake_run


def fake_container_state(commands: list[list[str]], state: str | None) -> object:
    """Fake docker calls for a container that is running, stopped, or missing."""

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:3] == ["docker", "container", "inspect"]:
            if state is None:
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
            return subprocess.CompletedProcess(
                command, 0, stdout=f"{state}\n", stderr=""
            )
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    return fake_run


def sha256(path: Path) -> str:
    """Compute a SHA-256 digest for a local file."""
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
