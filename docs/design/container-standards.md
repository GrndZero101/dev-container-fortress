# Container Standards

This document defines the current container contract for
`dev-container-fortress`.

> [!IMPORTANT]
> Update this file whenever a significant container design choice changes.
> Examples: filesystem layout, runtime user model, bootstrap strategy, `uv`
> installation method, privilege model, or tool installation contract.

## Purpose

The container targets should behave like durable developer environments, not
just throwaway build images.

That means they should:

- be reproducible to build
- be non-interactive on first launch
- run day-to-day as a normal user
- follow XDG-style user layout where practical
- keep privileged setup in build-time layers
- align cleanly with VS Code devcontainers

## Runtime User Contract

- The final runtime container should default to a normal non-root user.
- The current standard runtime user is `vscode`.
- Root may be used during Docker build steps for package installation and system
  setup.
- `sudo` should be available for the runtime user for developer-environment
  workflows, but the container should not launch as root by default.

## Filesystem Layout Contract

- Prefer the runtime user's home directory and XDG paths over custom
  application-owned directories such as `/opt/<project>`.
- The current expected runtime environment is:
  - `HOME=/home/vscode`
  - `XDG_CACHE_HOME=$HOME/.cache`
  - `XDG_DATA_HOME=$HOME/.local/share`
  - `XDG_CONFIG_HOME=$HOME/.config`
  - `XDG_STATE_HOME=$HOME/.local/state`
  - `PATH=$HOME/.local/bin:$PATH`
- Repo-specific runtime data may live below an XDG-owned subtree such as
  `$XDG_DATA_HOME/dev-container-fortress/`.
- `UV_PROJECT_ENVIRONMENT=.venv-container`. Bind-mounted checkouts are shared
  with the host, so each project keeps its container environment in
  `.venv-container` beside the host's `.venv` instead of rebuilding it for the
  other side's interpreter. uv resolves the relative path per project root, and
  the directory ignores itself in Git.

## Persisted State Contract

- The image owns `$XDG_DATA_HOME`. It holds the `uv` tools and managed Python
  (including `ft`), the `ft` source and completions, the Neovim runtime, and
  prewarmed zinit plugins.

- Never mount over `$XDG_DATA_HOME` or `$HOME/.local` as a whole. A mount hides
  the image content underneath it and leaves `$HOME/.local/bin` links dangling.

- Persist runtime state through a short allowlist of narrow paths instead:

  | Name | Container path | Holds |
  | --- | --- | --- |
  | `state` | `$XDG_STATE_HOME` | shell history, Neovim undo and shada |
  | `zoxide` | `$XDG_DATA_HOME/zoxide` | zoxide directory database |
  | `atuin` | `$XDG_DATA_HOME/atuin` | atuin history database |
  | `claude` | `$HOME/.claude` | Claude Code config and login, with `CLAUDE_CONFIG_DIR` pointing here |
  | `claude-versions` | `$XDG_DATA_HOME/claude` | Claude Code versions, including self-updates |
  | `gh` | `$XDG_CONFIG_HOME/gh` | GitHub CLI login, on the glibc targets only |
  | `glab` | `$XDG_CONFIG_HOME/glab-cli` | GitLab CLI login, on the glibc targets only |
  | `brew` | `/home/linuxbrew/.linuxbrew` | the Homebrew prefix, on the glibc targets only |

- `ft workspace` bind-mounts these from host-owned XDG state directories. The
  devcontainer definitions use named Docker volumes for the same paths.

- The `brew` path is always a named Docker volume, in `ft workspace`
  (`dev-fortress-brew-<profile>`) as well as in the devcontainers, because only
  a named volume seeds from the image. It is never shared between workspaces.
  `ft workspace reset --brew` removes it, so the next start re-seeds it.

- `ft workspace` mounts the `claude` paths only when the `claude-code` option
  is selected. The devcontainers always mount them, since they cannot read the
  host's option selection.

- Optional components install at container start, not at image build, so one
  published image serves every selection. `ft-ensure-claude-code` runs the
  native installer once, then relinks the highest persisted version into the
  image-owned `$HOME/.local/bin` after a container is replaced. It orders by
  version, not modification time, because `claude update` to a version that is
  already on disk does not rewrite it.

- The images pre-create each path with runtime-user ownership so a fresh named
  volume inherits it instead of mounting as root.

- Add a new persisted path only when it holds runtime state that is worth keeping
  across container replacement, and add it to both consumers.

- `~/.gitconfig` is not persisted. On the glibc targets, `/etc/gitconfig`
  (with `GIT_CONFIG_SYSTEM` pointing at it, since Homebrew's `git` otherwise
  reads its system config from the prefix) sends
  HTTPS credentials for `github.com` and `gitlab.com` through
  `gh auth git-credential` and `glab auth git-credential`, so a persisted
  forge login is enough to push after the container is replaced. Keep the Git
  author identity in the checkout with `ft identity --local`, since the
  checkout persists with the code.

## Workspace Code Contract

- Code reaches a container in one of two ways, and both are supported:
  - **bind mount** of a host checkout, the default for the `.devcontainer/`
    definitions and `ft workspace`
  - **named volume** that holds clones made inside the container, started
    with the devcontainer CLI and `devcontainer/volume/devcontainer.json`;
    VS Code attaches to that container rather than using its own "Clone
    Repository in Container Volume", which only finds definitions at the
    repository root
- The volume definition mounts `dev-fortress-src-<folder>` at `/workspaces`,
  keyed on the host folder's name because the devcontainer CLI does not
  substitute `${devcontainerId}` in `workspaceMount`. It uses the published
  image unless `DEV_FORTRESS_IMAGE_REPO` and `DEV_FORTRESS_IMAGE_TAG` override it. The glibc images pre-create `/workspaces` with runtime-user
  ownership, so a fresh volume is writable without `sudo`.
- Code in a volume exists only there. Push to back it up; removing the volume
  deletes any unpushed work.

## Bootstrap Contract

- Do not use `pip install uv` against distro-managed system Python in container
  builds.
- Build-time `uv` should come from Astral's official container image.
- Runtime `uv` should be installed with Astral's shell installer so the runtime
  user can use `uv` as intended inside a persistent environment.
- Both build-time and runtime `uv` deliberately track the latest release rather
  than a pinned version. This is a conscious exception to the pinned-download
  rule below. When `uv` crosses a minor version, widen the `uv_build` bound in
  `ft/pyproject.toml` to match.
- Managed Python versions required by repo-owned tools should be installed via
  `uv`, not assumed from the distro Python version.
- Plain `python` and `python3` are that `uv` Python: the image links them in
  `~/.local/bin`, which comes first on `PATH`. The distro's Python serves only
  the distro's packages, which call `/usr/bin/python3` by its full path.
  Homebrew's Python is acceptable only as a dependency of a formula.
- Optional corporate CA trust should be an explicit opt-in, not a default behavior.
- When enabled, corporate CA material should come from an explicitly provided directory of PEM-formatted `.crt` files.
- The build should validate those `.crt` files before installation and install them into the distro trust store before repo-managed network fetches such as the Astral installer or downloader-managed tool downloads.

## Build Cache Contract

- `.dockerignore` is an allowlist: `.python-version`, `containers/`, `ft/`
  (without tests and caches), and `.local/` for operator inputs such as
  corporate CA certificates and a staged `shell-config`. Commits, docs, and
  local Terraform state never enter the build context.
- No step before the Homebrew floor bind-mounts the whole build context. On
  the glibc targets, the requested CA directory and the floor list each come
  from their own stage through `COPY --from`, which BuildKit keys on content.
- The floor comes before the `shell-config` build args and `COPY ft`, so a
  devcontainer build and an `ft workspace build` with default settings share
  it, and an `ft` change that leaves the floor list alone keeps it cached.
- Only `ft-brew-floor` and `/etc/gitconfig` are copied in before the floor.
  The other `containers/common/` helpers come after it, so editing one
  rebuilds in seconds instead of re-running the floor.

## Tool Installation Contract

- On the glibc targets (Ubuntu, Arch), userland tools come from Homebrew. The
  floor is the tool-pool Linux set (`[homebrew.common]` plus
  `[homebrew.linux]` in `ft/tools/tool-pool.toml`), which the image writes to
  `$XDG_DATA_HOME/dev-container-fortress/brew-floor.txt` with
  `ft tool formulae`. Tool layers that come from Homebrew, such as `aws`,
  append their formulae to that list. `[homebrew.host]` holds
  workstation-only formulae, such as the `devcontainer` CLI, and never enters
  the floor.
- The `vscode` user owns the prefix at `/home/linuxbrew/.linuxbrew`, so
  `brew install` needs no `sudo`. The prefix must stay there for bottles to
  pour.
- `ft-brew-floor` installs Homebrew when the prefix is empty, then any missing
  floor formulae. `ft workspace up` and the devcontainers run it on every
  start; with nothing missing it takes under a second. It never upgrades.
- The `HOMEBREW_FLOOR` build arg chooses `warm` (the default: the floor is in
  the image and seeds a fresh volume in seconds) or `cold` (an empty prefix,
  about 2 GB smaller, filled on first start in a few minutes). CI publishes
  cold images; local builds, devcontainers, and `ft container` test targets
  are warm.
- `uv` and Claude Code keep their native installers so they can update
  themselves; neither comes from Homebrew.
- The Alpine target keeps the repo-owned `ft install` downloader
  (`ft/tools/tools.toml`), because Homebrew does not support musl. Its
  external downloads prefer pinned versions and checksum verification.
- User-facing Python CLI tools should prefer `uv tool install` in the final
  runtime image.
- The base image package manager should normally be limited to bootstrap
  substrate and OS-integrated dependencies.
- GPG-class cryptographic substrate is a documented exception for now:
  containers may install `gnupg`, `pinentry-curses`, and equivalent distro
  packages through `apt`, `apk`, or the target base package manager when that is
  safer and simpler than source-building a crypto stack.
- This exception is not a precedent for ordinary userland tools, which come
  from Homebrew on the glibc targets.

## Shell Contract

- The runtime shell experience should be non-interactive on first launch.
- If Zsh is the default shell, minimal startup files should be pre-created so
  `zsh-newuser-install` does not block container startup.
- Shell behavior itself still belongs in `shell-config`, not in this repository.

## Devcontainer Contract

- `.devcontainer/` should remain a thin wrapper around the container target.
- Every `devcontainer.json` is rendered by `ft devcontainer render` from the runtime table that `ft workspace` also reads (`ft/src/ft/container_runtime.py`) and from the target Dockerfile's build-arg defaults. Edit the data, not the JSON; `--check` in pre-commit and CI enforces it. The architecture doc records why the two runtimes stay separate.
- Workbench definitions are rendered the same way by `ft workbench render`, from a user-owned TOML file under `${XDG_CONFIG_HOME}/dev-container-fortress/workbenches/`. Their volumes are named `dev-fortress-wb-<name>-<mount>` rather than keyed by `${devcontainerId}`, so they survive moving the folder; their mounts are the profile's persisted mounts plus the shared devcontainer set, the selected options' mounts, and any extra `mounts`. `examples/workbench/` is the checked-in reference, kept current by pre-commit.
- A `${localEnv:VAR:default}` default must not contain `:`, because the devcontainer CLI cuts it there. The renderer refuses one; a build arg whose Dockerfile default holds a colon is forwarded without a default and the image's installer falls back.
- The repository may expose multiple devcontainer definitions when it supports multiple container targets.
- The current standard definitions are `.devcontainer/ubuntu/devcontainer.json`, `.devcontainer/alpine/devcontainer.json`, and `.devcontainer/arch/devcontainer.json`.
- `devcontainer/volume/devcontainer.json` is the devcontainer CLI's clone-into-volume definition. It lives outside `.devcontainer/` so VS Code does not offer it when reopening a checkout, and it runs the published image rather than building one.
- Each devcontainer should use the same runtime user as its container image.
- Post-start behavior should validate or lightly bootstrap the environment, not duplicate the core image provisioning logic. The glibc definitions run `ft-brew-floor` and `ft-ensure-claude-code --if-selected` on every start.
- Devcontainer build args may expose opt-in environment hooks such as `DEV_CONTAINER_FORTRESS_CA_CERT_DIR` when they are needed for corporate networks.
- Devcontainer `mounts` persist only the paths in the persisted state contract, as named volumes keyed by `${devcontainerId}`.

### What a Full Workbench Protects

A workbench at trust level `full` protects the host's disk, not the accounts
its credentials reach.

| Protected by the container | Not protected |
| --- | --- |
| The host OS, packages, and services | Anything the credentials inside it reach: forges, cloud accounts, SSH hosts, and the 1Password vaults its service account can read |
| The host home directory, dotfiles, SSH private keys, and host-side tools | The bind-mounted `repos/`: uncommitted work can be lost, and Git hooks written there run on the host the next time host-side Git touches that repo |
| Other host checkouts outside `repos/` | The network: the LAN, host services, and cloud metadata are as reachable as from the host |
| The Windows side of a WSL2 host | Prompt injection: content an agent reads can steer it toward anything in this column |

What enforces the left column, or lowers the risk in the right one:

| Control | Kind | Where |
| --- | --- | --- |
| No container-runtime socket, host home, host root, Windows drive, or SSH key mount; no `--privileged`, added capability, or host network | Enforced | `ft workbench render` and `--check` |
| The browser bridge opens only `http` and `https` URLs | Enforced | `ft.browser_bridge`, on the host |
| SSH and commit signing use the host's forwarded agent, so keys can be used but not copied | Enforced | the rendered agent mount |
| The 1Password token travels in `remoteEnv`, so it is not in the container's configuration; the vault's own scope is the limit | Reduces risk | `op_service_account` |
| `AWS_PROFILE` starts at a non-production profile | Reduces risk | `aws_profile` |
| Claude Code runs without permission prompts, and a hook blocks a short list of costly commands | Reduces risk | `ft-claude-policy`; the list is `containers/common/claude-policy/deny-list.json` |

- Passwordless `sudo` stays. Without a runtime socket, `--privileged`, or a host
  mount, root in the container does not reach the host.
- The "reduces risk" controls prevent accidents. A process in the container can
  get around each of them, so do not count them as a boundary.
- Container and kernel escapes are out of scope at this level.

## Portability Contract

- Ubuntu, Alpine, and Arch should converge on the same runtime model where practical.
- Differences between distro package names or bootstrap details should not
  change the higher-level container contract without updating this document.

## Current Ubuntu Reference

The Ubuntu image currently implements this contract by:

- building on the current Ubuntu LTS (`ubuntu:26.04`) through the
  `UBUNTU_RELEASE` build argument, which workspace profiles set with
  `os_release` (for example `rolling` for the newest release)
- using Astral's distroless image for build-time `uv`
- installing runtime `uv` with Astral's installer
- creating a non-root `vscode` user
- using XDG-style home-directory layout
- installing `ft` as a `uv` tool
- installing the tool-pool Homebrew floor, which includes `tenv`
- installing the first-pass secrets layer's GPG substrate through Ubuntu
  packages when that optional layer is enabled

## Current Alpine Reference

The Alpine image should follow the same contract as Ubuntu by:

- using Astral's distroless image for build-time `uv`
- installing runtime `uv` with Astral's installer
- creating a non-root `vscode` user
- using XDG-style home-directory layout
- installing `ft` as a `uv` tool
- installing the downloader-managed tool set, including `tenv`, through
  `ft install`, because Homebrew does not support musl

## Current Arch Reference

The Arch image follows the same contract as Ubuntu by:

- using Astral's distroless image for build-time `uv`
- installing runtime `uv` with Astral's installer
- creating a non-root `vscode` user
- using XDG-style home-directory layout
- installing `ft` as a `uv` tool
- installing the tool-pool Homebrew floor, the same as Ubuntu
- installing the optional gitforge, secrets, and AWS layers from the official
  Arch repositories so pacman verifies package signatures

Arch-specific rules:

- Arch is a rolling release, so every pacman transaction resolves against one
  [Arch Linux Archive](https://archive.archlinux.org/) snapshot chosen by the
  `ARCH_ARCHIVE_DATE` build arg. Bump that date deliberately, the same way
  manifest tool versions are bumped.
- The target is amd64 only because the official `archlinux` base image has no
  arm64 build. `ft` refuses explicit Arch builds on arm64 hosts and skips Arch
  in `all` and wildcard selectors there.
- AUR packages are out of scope.
