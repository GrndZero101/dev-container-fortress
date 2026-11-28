---
name: taskplan
description: How to plan and track work with the `tp` CLI — the status → next → start → implement → verify → done loop, the JSON contract, writing verify commands and acceptance criteria, breaking a spec into tasks with `tp add --from-file`, and when to block instead of retrying. Use at the start of every session, after compaction, and whenever you plan, start, finish or get stuck on a task.
---

# Working with `tp`

`tp` is this repo's task and plan store. State lives in `.plan/` and is committed with the code,
so it survives compaction, `/clear` and fresh sessions. Never keep the plan only in context, and
never edit `.plan/*.jsonl` by hand.

## The loop

1. `tp status` — counts, what is `doing`, how many are ready, what is blocked.
2. `tp next` — the single highest-priority ready task. Exit code 3 means nothing is ready.
3. `tp start ID` — claim it. Work on one task at a time. Where the project works a branch per
   task, `tp start ID --branch` cuts it from a clean tree, named by `branch_template` (`{type}`
   in it is `fix` for a bug, `chore` for a chore, `feat` otherwise, or the task's `meta.type`;
   `tp edit ID --meta type=docs` before starting); `tp preflight` checks the
   preconditions (a clean tree, not on main, the project's own checks) before you begin.
4. Implement. Record decisions and dead ends as you go: `tp note ID "tried X; failed because Y"`.
   Record files you touch: `tp edit ID --add-file src/x.py`. Notes are committed, so they hold no
   data values: describe a result, never paste amounts, account numbers or test output.
5. Run the verify command yourself (`tp verify ID`) until it passes.
6. Commit with the task's trailer in the message, so the work can be found after a squash merge:
   `git commit -m "feat(x): ..." -m "$(tp --no-json trailer ID)"`. Then
   `tp done ID --commit-head`. `done` runs the verify command again and refuses to close the task
   unless it exits 0 (exit code 2, `E_VERIFY_FAILED`, output tail in `details`). `--commit-plan`
   then commits `.plan/` alone, so the merge carries the task's state.
7. Back to step 1.

If a `doing` task is already in `tp status` when you start, resume it rather than taking a new one.

## Checkpoints are a person's

A checkpoint (`C-0001`, kind `checkpoint`) is where the run stops until the owner has reviewed
it. `tp next` never returns one. When it exits 3 and its `details.awaiting_approval` names
checkpoints, the work up to them is done: say which checkpoints wait, then stop. A project may
require a checkpoint after work carrying some tags: `tp check` reports `missing-checkpoint`, and
when planning such work, add the checkpoint after its milestone yourself
(`tp add "Review ..." --kind checkpoint --dep M-ID`). `tp done` may add one itself
(`added_checkpoint`). Never try to close,
cancel, reopen or route around a checkpoint: `tp approve` is the owner's, run by hand in a
terminal, and `tp done` refuses a checkpoint.

## JSON contract

With `TP_JSON=1` (which `tp init --claude` sets in the project's Claude Code settings file) or
`--json`, every command prints exactly one object: `{"ok": true, "data": ...}` or
`{"ok": false, "error": {"code", "message", "details"}}`.

| Exit | Meaning |
| --- | --- |
| 0 | success |
| 1 | validation or usage error (`E_USAGE`, `E_TRANSITION`, `E_NO_VERIFY`, ...) |
| 2 | verify gate failed (`E_VERIFY_FAILED`) |
| 3 | nothing to return (`tp next` with no ready task; `details.awaiting_approval` lists checkpoints waiting for a person) |
| 4 | not found |
| 5 | store locked or corrupt |

A write refused with `E_STORE_FEATURE` or `E_TP_TOO_OLD` means the installed `tp` is older than the
store needs. Reads still work. Stop and tell the owner to upgrade `tp`; never edit
`.plan/config.toml` to get past it.

## Verify commands

- Fast and specific: `uv run pytest tests/test_auth.py -q`, not the whole suite.
- Deterministic: no network, no sleeps, no dependence on the order tests run in.
- Exit 0 must mean the acceptance criteria hold. A command that always passes is a lie.
- A milestone's verify runs the full gate, e.g. `uv run pytest -q && prek run --all-files`.
  A milestone is never started: once its children are closed, `tp done M-ID` closes it from todo.
- Never weaken a verify command to get a task closed. If it is wrong, fix it with
  `tp edit ID --verify "..."` and say why in a note.

## Refs to the repository's docs

`refs` names the repository's own files a task implements, such as
`docs/04-design.md#fifo`. Read every ref of a task before you start it: `tp brief ID` prints the
task with the section each ref names, its linked docs and done dependencies, in one read, so you
need not open whole documents (`--blind` for a verifier).
Add them with `--ref` on `tp add` (repeatable), `refs:` in a bulk file, or
`tp edit ID --add-ref PATH#anchor`. `tp check` reports a ref whose file or heading is gone.

## Protected paths

A project may protect paths, such as fixtures holding agreed expected values, and tag a task by
the paths it changed. `tp changes ID` shows what your branch changed and which rules each file
matches. If `tp done` refuses with `E_PROTECTED_PATH`, undo your change to those files; if the
change is genuinely needed, block the task and say why. Never try `--allow-path`: only a person at
a terminal may allow one. A tag `tp done` adds (`implied_tags`) may mean the task now needs
sign-offs or a checkpoint.

## Sign-offs

Some tags need sign-offs from named roles before `tp done` closes a task. A verifier runs
`tp attest ID --role ROLE --result pass|fail --note "why"` on a doing task; it must not be the
agent that started the task (`E_SIGNOFF_ACTOR`). Read the task with `tp show ID --blind`, so you
judge the work, not the builder's notes or another verifier's verdict. `E_SIGNOFF_MISSING` from
`tp done` lists each role as `missing`, `failed` or `stale`: a sign-off goes stale when the work
changes after it, so a fix needs a fresh review. `tp status` lists `awaiting_signoff`.

## Acceptance criteria

Each is one checkable statement: "`tp next` exits 3 when no task is ready", not "next works". Add
them with `--accept` (repeatable) on `tp add`, or `tp edit ID --add-accept "..."`.

## Breaking a spec into tasks

Write the spec as a doc (`tp doc new "Auth spec" --kind spec --from-file spec.md`), then create
its tasks in one go from a YAML file. `key` gives a task a name that `parent` and `depends_on`
can refer to before ids exist:

```yaml
tasks:
  - key: auth
    title: Auth
    kind: milestone
    verify: uv run pytest -q
  - key: session
    title: Session model
    parent: auth
    verify: uv run pytest tests/test_session.py -q
    acceptance: ["sessions expire after 24h"]
    docs: [D-0001]
    refs: [docs/auth.md#sessions]
  - title: OAuth callback
    parent: auth
    depends_on: [session]
    verify: uv run pytest tests/test_oauth.py -q
```

`meta` is a mapping (`meta: {owner: alice}`) or, as `--meta` takes it, a list of `key=value`
strings (`meta: [owner=alice]`). `tp add --from-file tasks.yaml` prints the new ids; nothing is
created if any item is invalid.

## Never ask; record the question

In an unattended run, do not stop to ask the owner. Proceed on your own recommendation and record
the question: `tp ask ID "Which rounding? Proceeding with half up"`. When you genuinely cannot
proceed without the answer, `tp ask` first, then `tp block ID --needs-decision --reason "..."` and
move to `tp next`. Never unblock such a task yourself; it waits for `tp answer`. When the owner
answers in an attended session, record it: `tp answer ID N "their answer"`.

## Block or retry?

- Retry when the failure is yours and you have a new idea: a bug, a missed case, a wrong path.
- After two failed attempts at the same problem, stop:
  `tp block ID --reason "what is missing and who or what could unblock it"`, then `tp next`.
- Block at once on anything outside the repo: missing credentials, a decision only a human can
  make, an external service down.
- A project may set `max_rounds`: each `tp done` refused by a failing verify or a failed
  sign-off counts a round, and the last one blocks the task (`details.blocked: true`). Iterate
  with `tp verify`, which counts nothing, and run `tp done` when you expect it to pass. Never try
  `tp unblock --reset-rounds`; it is the owner's.
- `tp done --skip-verify --reason "..."` exists, but only for a task whose verify genuinely cannot
  run here; it tags the task `verify-skipped` for review. Some projects disable it.

## Other projects

When the host has a project registry (`tp projects list`), other repositories' plans are in
reach by name. Use them only when the task is about that project's work.

- Read: `tp --project api status`, `tp show api:T-0012`. Over all projects:
  `tp status --all-projects`, `tp list --all-projects --ready`.
- Write: `tp note api:T-0012 "..."`, `tp --project api add "..." --verify "..."`. The other
  project's own rules apply, your `TP_*` variables do not, and its verify runs in its root. The
  change is left **uncommitted** in that repository; tell the user, and never commit there
  yourself. A write is refused while that repository is mid-merge or rebase.
- Wait: `tp add "..." --wait api:T-0012` holds the task until `api:T-0012` is done and committed
  on that project's main. A held task is never ready, and `tp start` refuses it. Do not work
  around a wait with `--force`; work on something else, or ask in the other project.
- `--wait` refuses this store's own project (use `--dep`) and, from a public store, any private
  project: `E_VISIBILITY` means the link must not be committed here at all.

## Useful commands

| Command | Purpose |
| --- | --- |
| `tp show ID` | one task in full, with notes and the last verify result |
| `tp show ID --blind` | only what the task asks for; what a verifier reads, so it judges the work, not the builder's notes |
| `tp list --status todo --ready` | filtered list |
| `tp add "Title" --verify "CMD" --accept "..." --parent M-0001 --dep T-0003` | add a task |
| `tp edit ID --parent M-0002` | move a task to another milestone, keeping its id and history |
| `tp check` | dangling dependencies, cycles, schema errors |
| `tp export plan -o PLAN.md` | regenerate the human-readable plan |
| `tp log --task ID` | audit trail |
| `tp stats --by actor` | per-group measures of closed tasks: time, rounds, failed sign-offs, meta sums |
| `tp run show R-ID` | what a run did, and what waits for a person; `tp export run` writes it as a page |
| `tp questions --open` | questions still waiting for the owner |
| `tp status --all-projects` | one row per registered project; `--group G` narrows it |
