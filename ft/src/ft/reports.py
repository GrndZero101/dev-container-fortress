"""Typed health and validation reports that ``ft`` prints with ``--json``.

Agents and scripts read this output, so its shape is a contract: each field is
declared here, and unknown fields are rejected. Changing a field is a breaking
change for those readers.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class CheckResult(BaseModel):
    """One row of a report.

    Attributes:
        stat: ``OK``, ``WARN`` for a gap that does not fail the report, or
            ``FAIL``.
        check: A stable identifier, such as ``docker`` or ``ubuntu_image``.
        detail: What was found, for people; its wording may change.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    stat: Literal["OK", "WARN", "FAIL"]
    check: str
    detail: str


class DoctorReport(BaseModel):
    """The output of ``ft doctor --json``.

    Attributes:
        success: Whether every host check passed. A missing image or container
            is a warning and does not clear it.
        targets: The container targets inspected.
        host_checks: Checks of the checkout and Docker.
        container_checks: An image and a container check per target.
        next_step: The suggested next command, for people.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    success: bool
    targets: list[str]
    host_checks: list[CheckResult]
    container_checks: list[CheckResult]
    next_step: str


class ContainerValidationReport(BaseModel):
    """The checks of one container, as ``ft container validate`` ran them.

    Attributes:
        target: The container target.
        container: The container's name.
        success: Whether every check passed.
        checks: The checks in the order they ran. A missing container yields
            one failed ``container`` check and nothing else.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    target: str
    container: str
    success: bool
    checks: list[CheckResult]


class ContainerValidationSummary(BaseModel):
    """The output of ``ft container validate --json``.

    Attributes:
        success: Whether every target passed.
        targets: The targets the selector matched.
        reports: One report per target, in the same order.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    success: bool
    targets: list[str]
    reports: list[ContainerValidationReport]
