"""Tests for the ft tool commands."""

from __future__ import annotations

import shutil
import tarfile
from pathlib import Path

import pytest
from command_helpers import runner, sha256
from ft.cli import app
from ft.commands.tool import _effective_install_root
from ft.installer import build_plan, install_tool
from ft.models import (
    IntegrityConfig,
    ToolAsset,
    ToolDefinition,
)


def test_tool_formulae_prints_linux_floor() -> None:
    """`ft tool formulae` should print the tool-pool Linux set without uv."""
    result = runner.invoke(app, ["tool", "formulae"])

    formulae = result.stdout.split()
    assert result.exit_code == 0
    assert "gh" in formulae
    assert "glab" in formulae
    assert "uv" not in formulae


def test_plan_uses_environment_defaults(monkeypatch: object) -> None:
    """The CLI should honor environment-backed settings defaults."""
    manifest_path = Path(__file__).resolve().parents[2] / "tools" / "tools.toml"
    monkeypatch.setenv("FT_MANIFEST", str(manifest_path))
    monkeypatch.setenv("FT_TARGET", "ubuntu")
    monkeypatch.setenv("FT_SYSTEM", "linux")
    monkeypatch.setenv("FT_ARCHITECTURE", "amd64")

    result = runner.invoke(app, ["plan", "--tool", "atuin", "--use-manifest-version"])

    assert result.exit_code == 0
    assert "atuin plan" in result.stdout
    assert "18.13.6" in result.stdout
    assert "linux/amd64" in result.stdout


def test_effective_install_root_falls_back_to_user_local(monkeypatch: object) -> None:
    """A non-writable default install root should fall back to ~/.local/bin."""
    monkeypatch.setattr("ft.common.is_writable_directory", lambda path: False)
    monkeypatch.setattr(Path, "home", lambda: Path("/tmp/test-home"))

    install_root = _effective_install_root(Path("/usr/local/bin"), None)

    assert install_root == Path("/tmp/test-home/.local/bin")


def test_install_tool_from_local_artifacts(tmp_path: Path) -> None:
    """The installer should extract, verify, and install a local tarball."""
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    binary_path = source_dir / "demo-tool"
    binary_path.write_text(
        "#!/bin/sh\necho demo-tool version 1.0.0\n", encoding="utf-8"
    )
    binary_path.chmod(0o755)

    archive_path = tmp_path / "demo-tool.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(binary_path, arcname="demo-tool")

    checksum_path = tmp_path / "checksums.txt"
    checksum_path.write_text(
        f"{sha256(archive_path)}  demo-tool.tar.gz\n",
        encoding="utf-8",
    )

    tool = ToolDefinition(
        description="Demo tool",
        version="1.0.0",
        install_root=tmp_path / "bin",
        healthcheck=["demo-tool", "version"],
        integrity=IntegrityConfig(checksum_url=checksum_path.as_uri()),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                url=archive_path.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool",
                checksum_asset="demo-tool.tar.gz",
            )
        ],
    )
    plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    installed_path = install_tool(
        plan, healthcheck=True, cache_root=tmp_path / "download-cache"
    )

    assert installed_path.exists()
    assert installed_path.read_text(encoding="utf-8").startswith("#!/bin/sh")


def test_install_tool_accepts_digest_only_checksum_files(tmp_path: Path) -> None:
    """Digest-only checksum files should verify successfully for single-asset releases."""
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    binary_path = source_dir / "demo-tool"
    binary_path.write_text(
        "#!/bin/sh\necho demo-tool version 1.0.0\n", encoding="utf-8"
    )
    binary_path.chmod(0o755)

    archive_path = tmp_path / "demo-tool.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(binary_path, arcname="demo-tool")

    checksum_path = tmp_path / "demo-tool.tar.gz.sha256"
    checksum_path.write_text(f"{sha256(archive_path)}\n", encoding="utf-8")

    tool = ToolDefinition(
        description="Demo tool",
        version="1.0.0",
        install_root=tmp_path / "bin",
        healthcheck=["demo-tool", "version"],
        integrity=IntegrityConfig(checksum_url=checksum_path.as_uri()),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                url=archive_path.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool",
                checksum_asset="demo-tool.tar.gz",
            )
        ],
    )
    plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    installed_path = install_tool(
        plan, healthcheck=True, cache_root=tmp_path / "download-cache"
    )

    assert installed_path.exists()
    assert installed_path.name == "demo-tool"


def test_install_tool_preserves_support_directories(tmp_path: Path) -> None:
    """Archive installs should carry required support trees next to the bin root."""
    source_root = tmp_path / "source" / "demo-tool-1.0.0"
    bin_dir = source_root / "bin"
    libexec_dir = source_root / "libexec" / "demo-tool"
    libexec_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    support_binary = libexec_dir / "demo-tool"
    support_binary.write_text(
        "#!/bin/sh\necho demo-tool version 1.0.0\n", encoding="utf-8"
    )
    support_binary.chmod(0o755)

    launcher = bin_dir / "demo-tool"
    launcher.write_text(
        '#!/bin/sh\nexec "$(dirname "$0")/../libexec/demo-tool/demo-tool" "$@"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)

    archive_path = tmp_path / "demo-tool.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(source_root, arcname="demo-tool-1.0.0")

    checksum_path = tmp_path / "checksums.txt"
    checksum_path.write_text(
        f"{sha256(archive_path)}  demo-tool.tar.gz\n",
        encoding="utf-8",
    )

    install_root = tmp_path / "prefix" / "bin"
    tool = ToolDefinition(
        description="Demo tool",
        version="1.0.0",
        install_root=install_root,
        healthcheck=["demo-tool", "--version"],
        integrity=IntegrityConfig(checksum_url=checksum_path.as_uri()),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                url=archive_path.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool-1.0.0/bin/demo-tool",
                support_paths=["demo-tool-1.0.0/libexec"],
                checksum_asset="demo-tool.tar.gz",
            )
        ],
    )
    plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    installed_path = install_tool(
        plan, healthcheck=True, cache_root=tmp_path / "download-cache"
    )

    assert installed_path.exists()
    assert (install_root.parent / "libexec" / "demo-tool" / "demo-tool").exists()


def test_install_tool_merges_support_directories_without_replacing_existing_data(
    tmp_path: Path,
) -> None:
    """Support directories should merge into the install prefix instead of replacing it."""
    source_root = tmp_path / "source" / "nvim-linux-x86_64"
    bin_dir = source_root / "bin"
    runtime_share = source_root / "share" / "nvim"
    runtime_lib = source_root / "lib" / "nvim"
    runtime_share.mkdir(parents=True)
    runtime_lib.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    launcher = bin_dir / "nvim"
    launcher.write_text("#!/bin/sh\necho NVIM v0.test\n", encoding="utf-8")
    launcher.chmod(0o755)
    (runtime_share / "runtime.txt").write_text("runtime\n", encoding="utf-8")
    (runtime_lib / "libnvim.so").write_text("binary\n", encoding="utf-8")

    archive_path = tmp_path / "nvim.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(source_root, arcname="nvim-linux-x86_64")

    checksum_path = tmp_path / "checksums.txt"
    checksum_path.write_text(
        f"{sha256(archive_path)}  nvim.tar.gz\n",
        encoding="utf-8",
    )

    install_root = tmp_path / "prefix" / "bin"
    existing_manifest = (
        install_root.parent / "share" / "dev-container-fortress" / "marker.txt"
    )
    existing_manifest.parent.mkdir(parents=True, exist_ok=True)
    existing_manifest.write_text("keep me\n", encoding="utf-8")

    tool = ToolDefinition(
        description="Demo nvim",
        version="0.test",
        install_root=install_root,
        healthcheck=["nvim", "--version"],
        integrity=IntegrityConfig(checksum_url=checksum_path.as_uri()),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                url=archive_path.as_uri(),
                archive="tar.gz",
                binary_path="nvim-linux-x86_64/bin/nvim",
                support_paths=["nvim-linux-x86_64/lib", "nvim-linux-x86_64/share"],
                checksum_asset="nvim.tar.gz",
            )
        ],
    )
    plan = build_plan(
        "neovim", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    installed_path = install_tool(
        plan, healthcheck=True, cache_root=tmp_path / "download-cache"
    )

    assert installed_path.exists()
    assert existing_manifest.exists()
    assert (install_root.parent / "share" / "nvim" / "runtime.txt").exists()
    assert (install_root.parent / "lib" / "nvim" / "libnvim.so").exists()


def test_install_tool_reuses_cached_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verified cached assets should be reused without redownloading."""
    source_root = tmp_path / "source" / "demo-tool-1.0.0"
    source_root.mkdir(parents=True)
    binary_path = source_root / "demo-tool"
    binary_path.write_text("#!/bin/sh\necho demo-tool 1.0.0\n", encoding="utf-8")
    binary_path.chmod(0o755)

    archive_path = tmp_path / "demo-tool.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        archive.add(binary_path, arcname="demo-tool")

    checksum_path = tmp_path / "checksums.txt"
    checksum_path.write_text(
        f"{sha256(archive_path)}  demo-tool.tar.gz\n",
        encoding="utf-8",
    )

    tool = ToolDefinition(
        description="Demo tool",
        version="1.0.0",
        install_root=tmp_path / "prefix" / "bin",
        healthcheck=["demo-tool"],
        integrity=IntegrityConfig(checksum_url=checksum_path.as_uri()),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                url=archive_path.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool",
                checksum_asset="demo-tool.tar.gz",
            )
        ],
    )
    plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    download_calls: list[str] = []

    def _download_recorder(url: str, destination: Path) -> None:
        download_calls.append(url)
        shutil.copy2(Path(url.removeprefix("file://")), destination)

    monkeypatch.setattr("ft.installer._download", _download_recorder)
    cache_root = tmp_path / "cache"

    first_install_root = tmp_path / "prefix-one" / "bin"
    second_install_root = tmp_path / "prefix-two" / "bin"
    install_tool(
        plan,
        install_root=first_install_root,
        healthcheck=True,
        cache_root=cache_root,
    )
    install_tool(
        plan,
        install_root=second_install_root,
        healthcheck=True,
        cache_root=cache_root,
    )

    assert sorted(download_calls) == sorted(
        [archive_path.as_uri(), checksum_path.as_uri()]
    )
    assert (second_install_root / "demo-tool").exists()


def test_install_tool_cache_key_separates_target_variants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cache entries should diverge when target-scoped assets change."""
    ubuntu_asset = tmp_path / "demo-ubuntu.tar.gz"
    alpine_asset = tmp_path / "demo-alpine.tar.gz"
    for asset_path, message in (
        (ubuntu_asset, "ubuntu"),
        (alpine_asset, "alpine"),
    ):
        source = tmp_path / f"{message}.sh"
        source.write_text(f"#!/bin/sh\necho {message}\n", encoding="utf-8")
        source.chmod(0o755)
        with tarfile.open(asset_path, "w:gz") as archive:
            archive.add(source, arcname="demo-tool")

    monkeypatch.setattr(
        "ft.installer._download",
        lambda url, destination: shutil.copy2(
            Path(url.removeprefix("file://")), destination
        ),
    )

    tool = ToolDefinition(
        description="Demo tool",
        version="1.0.0",
        install_root=tmp_path / "prefix" / "bin",
        healthcheck=["demo-tool"],
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                target="ubuntu",
                url=ubuntu_asset.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool",
            ),
            ToolAsset(
                os="linux",
                arch="amd64",
                target="alpine",
                url=alpine_asset.as_uri(),
                archive="tar.gz",
                binary_path="demo-tool",
            ),
        ],
    )

    cache_root = tmp_path / "cache"
    ubuntu_plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )
    alpine_plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="alpine"
    )

    install_tool(
        ubuntu_plan,
        install_root=tmp_path / "ubuntu" / "bin",
        healthcheck=True,
        cache_root=cache_root,
    )
    install_tool(
        alpine_plan,
        install_root=tmp_path / "alpine" / "bin",
        healthcheck=True,
        cache_root=cache_root,
    )

    assert (cache_root / "demo-tool" / "ubuntu" / "linux" / "amd64" / "1.0.0").exists()
    assert (cache_root / "demo-tool" / "alpine" / "linux" / "amd64" / "1.0.0").exists()


def test_build_plan_renders_template_variables() -> None:
    """Plan building should render asset and integrity templates from variables."""
    tool = ToolDefinition(
        description="Demo tool",
        version="1.2.3",
        install_root=Path("/usr/local/bin"),
        variables={"github_repo": "example/demo", "release_tag": "v1.2.3"},
        integrity=IntegrityConfig(
            checksum_url_template=(
                "https://github.com/{github_repo}/releases/download/{release_tag}/{filename}.sha256"
            )
        ),
        assets=[
            ToolAsset(
                os="linux",
                arch="amd64",
                filename="demo-tool-linux-amd64.tar.gz",
                url_template=(
                    "https://github.com/{github_repo}/releases/download/{release_tag}/{filename}"
                ),
                archive="tar.gz",
                binary_path="demo-tool",
            )
        ],
    )

    plan = build_plan(
        "demo-tool", tool, os_name="linux", architecture="amd64", target="ubuntu"
    )

    assert plan.asset.url.endswith("/demo-tool-linux-amd64.tar.gz")
    assert plan.asset.checksum_asset == "demo-tool-linux-amd64.tar.gz"
    assert plan.integrity.checksum_url.endswith("/demo-tool-linux-amd64.tar.gz.sha256")
