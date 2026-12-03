# Portable Herdr fleet kit

Shared policy and small Python tools for Ubuntu, WSL (Linux), and macOS terminals.
Python 3.11+, Git and the selected agent clients are required. GitHub delivery uses
`gh`. No systemd, Docker, fixed home directory, GPU, database or proprietary model
is required by the portable workflow. Windows means a WSL terminal, not native cmd.

## Start

1. Copy `profiles/example.json` to an ignored machine profile. Set repository paths,
   runtimes/models, worktree and state roots, and actual required CI job names.
   Credentials stay in the runtimes' normal credential stores, never this repo.
2. Run `python3 fleet.py --profile profiles/local.json doctor`.
3. Run `python3 -m unittest discover -s tests -v` for the kit's own tests.
4. `python3 fleet.py --profile profiles/local.json render --output .local/rendered`
   produces role instructions and client configuration **for inspection**. It
   does not overwrite user configuration or install services.
5. `python3 deploy.py --profile profiles/local.json` lists what would be installed
   (before/after hashes, nothing written); add `--apply` to install. See
   [docs/INSTALL.md](docs/INSTALL.md). Restart the affected clients afterwards.
6. `python3 check.py --profile profiles/local.json` runs the kit tests, verifies
   installed files, and probes the Claude Code and OpenCode permission rules
   (`--static` skips the model calls). Run it
   after every install or permission change; see
   [docs/BOUNDARY-CHECK.md](docs/BOUNDARY-CHECK.md).
7. Start each role with `fleet-role-launch <role>`; see [docs/INSTALL.md](docs/INSTALL.md).

Read [POLICY.md](POLICY.md), [BOUNDARIES.md](BOUNDARIES.md), and the role files.
`profiles/local*` (a profile and its optional overlay folder) are ignored by Git:
they hold one machine's paths, models, and project rules. The portable examples
are illustrative, not proof of client availability on another computer.

## What is portable and what is per machine

| Layer | Where | Shared in Git |
|---|---|---|
| Workflow policy | `POLICY.md`, `BOUNDARIES.md` | yes |
| Role responsibilities | `roles/<kind>.md` (manager, lead, reviewer, test, implementer) | yes |
| Gate, installer and checks | `fleet.py`, `deploy.py`, `boundary.py`, `check.py`, `tests/` | yes |
| Telemetry summary: per role and model, how many worker turns were accepted, reworked or blocked | `metrics.py` | yes |
| Paths, runtimes, models, repositories, CI job names | `profiles/local*.json` | no |
| Machine and project rules (board, launchers, pinned experiments) | overlay folder named by the profile's `overlays` key: `shared.md` and `<role>.md` | no |

## Assign models to roles

In [profiles/example.json](profiles/example.json), `role_models` groups named
workers under `manager`, `lead`, `reviewer`, `test`, and `implementer`. Each
worker has a `runtime`, `model`, and optional `effort`. Change a worker's
assignment in place to keep its launcher name, worktree, and overlay. Add a second
name under the same role to run another model with the same role instructions.
Worker names are unique across the fleet. The installer accepts older profiles
with a flat `roles` map too.

The example runs the manager and test author in Codex, and lists two
implementers under one role. One runs GPT-6 Luna in Codex and the other runs
a local model in OpenCode. The lead and reviewer use Claude Code. Keep the local implementer on bounded
cards it can verify with a focused check. Use the ChatGPT writer for broader
changes and the separate ChatGPT test-author session for acceptance tests. Check
short-window and weekly usage before dispatch and in the retro. Compare accepted
work and rework with measured usage, keeping fresh input, cache writes, cache
reads and output distinct.

## Durable work and reporting

The source of truth is selected per profile: `board` on the existing Ubuntu fleet;
`files` for disposable/standalone machines. Do not maintain conflicting live status.
The JSON task format in `examples/story.json` is suitable for versioned repo files.
The lead exports a concise activity report only when work happened, a customer-
visible demo after the feature ships, and a retro with at most two actionable items.

## Exact-result merge gate

The gate is an operator-installed CLI, not a daemon or general shell service.
The installed commands are `fleet-gate-lead` and `fleet-gate-review`; see [docs/GATE-USAGE.md](docs/GATE-USAGE.md).
State is outside source worktrees. `revise` preserves prior evidence in history
and invalidates old check/review records; it is never a way to edit a merged story.

1. Register an approved task, independent test/implementer session identities, exact
   base/head and immutable acceptance tests, with evidence or an honest migration
   or documentation exception. Capture a head bound to the actual PR.
2. `stage` builds a two-parent merge commit in an isolated worktree without changing
   the user's checkout. It refuses conflicts, unapproved scope and unsafe refs.
3. `check` runs the declared argv commands against that exact combined commit and
   records exits and hashes; modified source invalidates verification.
4. The separate reviewer inspects code **and tests**, then uses `review` to record
   PASS/REJECT, naming the candidate and spec digest it inspected; a story that
   was restaged or revised meanwhile is refused. A rejection invalidates approval.
   Changed head/base/tests require a newly staged candidate.
5. `publish` publishes only that integration candidate to a unique development
   ref, so hosted CI can test the exact commit to be merged.
6. `merge` verifies live PR/head/base, non-skipped successful required GitHub jobs
   on the candidate, local checks and independent approval. It then performs an
   ordinary fast-forward push of the tested merge commit to the default branch.
   A competing main update is rejected by Git, without force or branch-protection
   bypass. Merge the repositories one at a time. If protection demands GitHub's
   merge queue, stop and use that configured queue; never weaken protection.

The merge commit contains the PR head as a parent, preserving reviewed/pinned SHAs.
GitHub normally recognizes the PR as merged when main contains its head; verify
that result afterward. No automatic release/tag/deployment. If a regression escapes,
pause subsequent merges and prioritize reviewed repair/revert.

## Tested coverage and limits

Tests use real disposable Git repositories and worktrees plus a fake GitHub boundary.
They exercise separate-test-session evidence, meaningful RED/GREEN, rejected review,
forbidden authority, interrupted/resumed state, stale base/head/tests and serialized
fast-forward delivery. They also render Linux/WSL/macOS profiles (including spaces).
The same tests run on GitHub for Linux and macOS on every push. The starter
permissions a new machine gets were checked against the real clients on Linux.
Live-client behavior (permission rules, launch commands, credentials) is only
proven on a machine where it was exercised; run `check.py` on each new machine
before claiming equivalent enforcement there.

State files are local claims protected by runtime restrictions and role separation,
not cryptographic proof of a human review. The same OS user can bypass them with
unrestricted shell access. See BOUNDARIES.md; stronger isolation is an optional adapter.

## License

MIT; see [LICENSE](LICENSE).
