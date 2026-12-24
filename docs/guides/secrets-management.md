# Secrets Management

## Status

Dev Fortress now has a first-pass local secrets baseline for daily-driver
workspace profiles.

Supported baseline:

- GPG is the local encryption and signing substrate.
- `pass` is the first supported password-store workflow.
- Secret material is runtime-mounted into workspaces.
- Private keys and password stores are never copied into Docker image layers.

Intentional follow-up:

- `gopass` may be added as a richer alternative later, but it is not the first
  supported baseline.
- Hardware-token provisioning remains documented guidance rather than automatic
  setup.

The 1Password CLI is supported beside `pass`; see
[1Password CLI (`op`)](#1password-cli-op).

## Quick Start

From the `dev-container-fortress` checkout:

```zsh
uv run ft workspace build ubuntu-secrets
uv run ft workspace up ubuntu-secrets
uv run ft workspace validate ubuntu-secrets
uv run ft workspace auth validate ubuntu-secrets
```

On a fresh workspace, `auth validate` should show the GPG and password-store
mounts as present, but no usable secret material yet:

```text
OK   gpg_home_present           present
INFO gpg_secret_key_present     missing
OK   password_store_present     present
INFO password_store_initialized missing
```

For disposable testing only, create throwaway GPG and `pass` state:

```zsh
uv run ft workspace secrets init-test ubuntu-secrets
uv run ft workspace auth validate ubuntu-secrets
```

After `init-test`, the readiness checks should show usable test state:

```text
OK gpg_secret_key_present     present
OK password_store_initialized initialized
```

Do not use `init-test` for real secrets. It creates no-passphrase disposable
material so the integration path can be tested safely.

## Runtime Contract

The `secrets` workspace layer installs:

- `gnupg`
- `pinentry-curses`
- `pass`

Current container packaging policy:

- `gnupg` and `pinentry-curses` come from the base image package manager for
  now because they are complex cryptographic substrate with meaningful distro
  integration.
- `pass` is currently installed with the same layer for simplicity, but it is a
  better candidate for future repo-owned downloader installation than GnuPG.
- Host targets with Homebrew support should prefer Homebrew-managed GPG and
  password-store tooling after the native bootstrap phase.
- If the base image GnuPG version becomes a real blocker, the next escalation
  should be an explicit upstream repository or source-build spike, not an
  unreviewed random PPA.

The layer expects these persisted runtime mounts:

| Host path | Container path | Purpose |
| --- | --- | --- |
| `${XDG_STATE_HOME:-$HOME/.local/state}/dev-container-fortress/workspaces/<profile>/gnupg` | `/home/vscode/.gnupg` | GPG keyring, trustdb, and agent state |
| `${XDG_STATE_HOME:-$HOME/.local/state}/dev-container-fortress/workspaces/<profile>/password-store` | `/home/vscode/.password-store` | GPG-backed `pass` store |

The GPG directory is created with mode `0700` when the workspace starts.

Do not pass private keys through Docker build args, Docker secrets, copied build
contexts, or image layers. The supported path is runtime restore into the
persisted mount, then normal use inside the running workspace.

## Common Workflows

### Start The Secrets Workspace

Use `ubuntu-secrets` when you want to test or use only the secrets baseline:

```zsh
uv run ft workspace build ubuntu-secrets
uv run ft workspace up ubuntu-secrets
uv run ft workspace auth doctor ubuntu-secrets
uv run ft workspace validate ubuntu-secrets
uv run ft workspace auth validate ubuntu-secrets
```

Use `ubuntu-full` when you also want the broader daily-driver layers:

```zsh
uv run ft workspace build ubuntu-full
uv run ft workspace up ubuntu-full
uv run ft workspace auth doctor ubuntu-full
```

### Disposable Integration Test

Use disposable test state when you want to prove the full GPG plus `pass` path
without using personal keys:

```zsh
uv run ft workspace secrets init-test ubuntu-secrets
uv run ft workspace auth validate ubuntu-secrets
```

`init-test` creates no-passphrase, short-lived test material inside the mounted
workspace state. It refuses to overwrite existing secret keys or initialized
password-store state unless `--force` is passed. Use `--force` only for
disposable test state.

If test state already exists, the command fails with `existing_secrets_state`.
That is expected protection. To intentionally replace disposable test material:

```zsh
uv run ft workspace secrets init-test ubuntu-secrets --force
```

### Real First-Time Setup

For real operator secrets, generate or restore durable key material instead of
using `init-test`.

Inside the workspace:

```zsh
gpg --full-generate-key
gpg --list-secret-keys --keyid-format LONG
pass init <gpg-key-id-or-email>
```

Recommended first check:

```zsh
pass insert dev-fortress/smoke-test
pass show dev-fortress/smoke-test
```

That proves the mounted GPG home, trustdb, and password store work together.

Do not use `ft workspace secrets init-test` for real secrets. It intentionally
uses disposable no-passphrase material so integration tests can run without
operator-owned keys.

### Inspect The Mounted State

To see where state is mounted:

```zsh
uv run ft workspace mount-plan ubuntu-secrets
uv run ft workspace mount-plan --json ubuntu-secrets
```

The important mounts are:

- `/home/vscode/.gnupg`
- `/home/vscode/.password-store`

The host-side state lives under:

```text
${XDG_STATE_HOME:-$HOME/.local/state}/dev-container-fortress/workspaces/ubuntu-secrets/
```

### Stop Or Reset

Stop the workspace without removing the image:

```zsh
uv run ft workspace down ubuntu-secrets
```

Remove the workspace container and image:

```zsh
uv run ft workspace reset ubuntu-secrets
```

`reset` does not delete the persisted host-side GPG or password-store state.
That is intentional. Persisted secrets state should only be removed with an
explicit operator decision.

## 1Password CLI (`op`)

`pass` stays the baseline because it needs no account. If you already use
1Password, use `op` instead of copying its items into `pass`. What Dev Fortress
sets up depends on where you run it:

| Where | How `op` signs in | What Dev Fortress sets up |
| --- | --- | --- |
| Host | The 1Password desktop app | Nothing. You install `op` and turn on the app integration |
| Workbench | A [service account](https://developer.1password.com/docs/service-accounts/use-with-1password-cli/) token | With `op_service_account = true`: installs `op` and passes the token through from the host environment |
| `ft workspace` | Not supported | Nothing. Use `pass`, or a workbench |

Set up the host once:

1. Install the CLI: `brew install --cask 1password-cli`
2. In the 1Password app, open **Settings > Developer** and turn on
   **Integrate with 1Password CLI**
3. Run `op vault list`, and approve the prompt from the app

For a workbench, follow
[1Password and AWS](workbench-usage.md#1password-and-aws).

What Dev Fortress expects of you, and what it promises:

- **Read secrets when you need them.** Use `op read "op://vault/item/field"` for
  one value, or `op run --env-file .env -- <command>` to give one command its
  variables. Commit `op://` references if you like, never the values.
- **Give a service account one vault, read-only.** Everything that runs in the
  workbench can read what the token can, agents included.
- **The token stays out of files.** Dev Fortress never writes it to a workbench
  file, an image layer, or `docker inspect` output. Losing the shell that holds
  it costs nothing: read it again from 1Password.
- **`ft` never calls `op`.** No Dev Fortress command needs a 1Password account.

## Readiness Checks

`ft workspace auth validate <profile>` reports workspace secrets readiness in
stages. `ft host secrets validate <target>` runs the same GPG and
password-store readiness checks against configured host targets over local or
SSH execution.

For host targets, Dev Fortress runs the probes through zsh login commands. A
local or WSL2 workstation should use `connection = "local"`; remote targets
should use the existing managed SSH target contract.

For a fresh workspace, these are expected:

- `gpg_home_present`: `OK` once the runtime mount exists
- `gpg_secret_key_present`: `INFO missing` until a secret key is generated or
  restored
- `password_store_present`: `OK` once the runtime mount exists
- `password_store_initialized`: `INFO missing` until `pass init ...` creates
  `.password-store/.gpg-id`

After setup or restore, the target state is:

- `gpg_secret_key_present`: `OK present`
- `password_store_initialized`: `OK initialized`

These checks intentionally do not fail fresh environments. They distinguish
structural readiness from restored usable secret material.

## Restore Flow

For a fresh or disposable environment, restore in this order:

1. Start the matching workspace profile once so Dev Fortress creates the mount
   directories.
2. Restore the GPG secret key material into `/home/vscode/.gnupg`.
3. Restore the password store into `/home/vscode/.password-store`.
4. Verify `gpg --list-secret-keys` shows the expected key.
5. Verify `.password-store/.gpg-id` references the restored key.
6. Run `pass show <known-entry>` as the final functional check.

The restore source can be an offline encrypted archive, a private Git remote for
the password store plus separately protected GPG backup material, or a future
`rustic` repository once the backup workflow is formalized.

## Backup Guidance

Minimum backup set:

- exported secret keys or an offline key backup
- ownertrust if you rely on trustdb state
- the password-store Git repository or directory
- recovery notes for key IDs, store remotes, and hardware-token assumptions

Recommended direction for M7a follow-up:

- use the general `rustic`-oriented backup primitive for encrypted, repeatable
  backup and restore of the GPG backup bundle plus password-store state
- keep repository credentials and backup repository credentials outside the
  Docker image
- document one smoke-tested restore path for WSL, local Docker, and disposable
  Ubuntu EC2 workspaces

See [Backup and Restore](../design/backup-restore.md) for the broader operator model.

## Commit Signing

For commit signing inside a workspace, prefer the same mounted GPG home used by
`pass`.

Configure Git inside the workspace after restoring the key:

```zsh
git config --global user.signingkey <gpg-key-id>
git config --global commit.gpgsign true
git config --global gpg.program gpg
```

If signing prompts fail in a TUI, check `GPG_TTY` and pinentry behavior inside
the running shell before changing the container image.
