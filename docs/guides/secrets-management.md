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

## Backup

The baseline is one encrypted [rustic](https://rustic.cli.rs/) repository that
holds your GPG keys and your password store together. Hosts get `rustic` from
the Homebrew toolchain. The repository uses the restic format, so `restic` can
read it too.

First decide where the repository password lives. It **must not live only in
`pass`**: on a new machine you need it before `pass` works. Keep it in 1Password
or on paper with your
[offline copy](#keep-an-offline-copy).

Point `rustic` at the repository, in the shell that you use for the backup or
restore. Use a different disk, a NAS mount, or a synced folder, not the disk
that holds the keys:

```zsh
export RUSTIC_REPOSITORY="/path/to/backups/secrets"
export RUSTIC_PASSWORD_COMMAND="op read op://Private/rustic-secrets/password"
```

Without 1Password, skip the second line and `rustic` asks for the password.
These variables override the repository in your own `rustic.toml`; any other
settings in that file still apply.

Then back up:

```zsh
umask 077
stage="$(mktemp -d)"
gpg --export-options backup --export-secret-keys --output "$stage/secret-keys.gpg"
gpg --export-ownertrust > "$stage/ownertrust.txt"
cp -Rp "${GNUPGHOME:-$HOME/.gnupg}/openpgp-revocs.d" "$stage/"
cp -Rp "${PASSWORD_STORE_DIR:-$HOME/.password-store}" "$stage/password-store"
rustic backup --init --as-path /secrets --tag secrets "$stage"
rm -rf "$stage"
rustic check --read-data
```

`--init` creates the repository on the first run and does nothing later. The
staged keys stay protected by their GPG passphrase, but the revocation
certificates are not, which is why the block removes the folder.

Back up after you add or extend a key, and on a schedule that fits how often
your passwords change. If the password store is already a private Git remote,
that remote covers the store, but not the keys that open it.

## Restore

Restore goes to a staging folder first, so you can look before you change
anything. Set the two `RUSTIC_*` variables as above.

### Onto a Host

For a new or rebuilt machine:

```zsh
umask 077
stage="$(mktemp -d)"
rustic restore latest:/secrets "$stage"
gpg --import-options restore --import "$stage/secret-keys.gpg"
gpg --import-ownertrust "$stage/ownertrust.txt"
gpgconf --kill gpg-agent
store="${PASSWORD_STORE_DIR:-$HOME/.password-store}"
[ -e "$store" ] && echo "already exists: $store" || cp -Rp "$stage/password-store" "$store"
rm -rf "$stage"
```

If the store already exists, the block leaves it alone. Move it aside and repeat
to replace it.

### Into a Disposable Workspace

Images do not include `rustic`, so restore on the host into the state folder
that the workspace mounts, then import inside:

```zsh
profile=ubuntu-secrets
state="${XDG_STATE_HOME:-$HOME/.local/state}/dev-container-fortress/workspaces/$profile"
ft workspace up "$profile"
umask 077
rustic restore latest:/secrets "$state/state/restore"
ft workspace enter "$profile"
```

Then, inside the workspace:

```zsh
gpg --import-options restore --import ~/.local/state/restore/secret-keys.gpg
gpg --import-ownertrust ~/.local/state/restore/ownertrust.txt
gpgconf --kill gpg-agent
cp -Rp ~/.local/state/restore/password-store/. ~/.password-store/
rm -rf ~/.local/state/restore
```

The keys now live in that profile's host-side state, which `ft workspace reset`
keeps. When the environment is truly disposable, delete that state yourself.

### Prove It Worked

```zsh
gpg --list-secret-keys --keyid-format LONG
cat "${PASSWORD_STORE_DIR:-$HOME/.password-store}/.gpg-id"
pass show <known-entry>
```

The key in `.gpg-id` must be in the list, and `pass show` must print the entry.
A backup you have never restored is a guess. Restore each new backup once into
`ubuntu-secrets`, and keep more than one snapshot.

If `pass show` says `Bad passphrase` although the passphrase is right:

1. Run `gpgconf --kill gpg-agent` and try again. An agent that was running
   during the import can keep failing until it restarts.
2. If it still fails, restore another snapshot, or restore this one on a host
   with GnuPG 2.5. In our tests, one of about 170 exports made by GnuPG 2.5
   (Homebrew) could not be used by GnuPG 2.4 (the Ubuntu images), although the
   import reported success. The key itself was fine, and each backup exports it
   afresh.

See [Backup and Restore](../design/backup-restore.md) for the wider design.

## Recovery and Hardware Tokens

### What Each Loss Costs

| You lose | You can still |
| --- | --- |
| The machine | Restore from the `rustic` repository, with its password |
| The repository password | Back up again from a machine that still has the keys. The old repository cannot be opened |
| The GPG passphrase | Nothing with that key: neither the machine nor the backup can use it. Revoke it and start again |
| The GPG secret key and every backup | Nothing in the password store: every entry is encrypted to that key |
| Control of the key (stolen, copied) | Revoke it, make a new key, and re-encrypt with `pass init <new-key-id>`. Then change the passwords themselves, because old copies of the store still open with the old key |

### Keep an Offline Copy

Keep one copy that no online account and no single disk failure can take from
you: a USB stick in a safe place, holding a copy of the `rustic` repository.
Write down, on paper and apart from the stick:

- the repository password
- the GPG passphrase
- the key fingerprint, from `gpg --list-secret-keys --keyid-format LONG`
- where the password store's Git remote is, if it has one

Refresh the stick when you add or extend a key, and check it when you do:

```zsh
rustic --repository /path/to/usb/secrets check --read-data
```

GnuPG writes a revocation certificate for each new key into
`openpgp-revocs.d`, and the backup includes it. Anyone who has that file can
revoke your key, so treat it like the key.

### Move to Another Machine

Use the [restore steps](#onto-a-host) rather than copying `~/.gnupg`: agent
sockets, locks, and file formats do not always survive a copy between systems.
Both machines then hold the same key. To retire the old one, check `pass show`
on the new machine first, then delete the key on the old machine with
`gpg --delete-secret-keys <key-id>`.

### Hardware Tokens

Dev Fortress does not provision a YubiKey or any other token, and has not been
tested with one. If you use one, expect this:

- **Back up before you move a key.** GnuPG's `keytocard` moves the key: after
  you save, the disk holds only a pointer to the token. A key cannot be read
  back out of the token, so without an earlier backup a lost token means a lost
  key.
- **A backup made afterwards holds no usable secret key.** Keep the snapshot
  from before the move, and note its ID with your offline copy.
- **Keep a second token,** loaded from the same backup, if you cannot wait for
  a replacement.
- **Containers do not see the token.** Workspaces and workbenches pass through
  no USB device and no GPG agent, so use a token-held key on the host. In a
  container, use a separate subkey, or `op` in a workbench.
- **SSH keys are a different path.** A workbench can use the host's SSH agent,
  so an SSH key that lives on a token can work there: the host's agent asks for
  the touch. See the [workbench guide](workbench-usage.md).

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
