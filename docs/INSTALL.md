# Install, update and roll back

The installer needs Python 3.11+ and Git only. It never calls a model, reads a
credential or touches the network.

```sh
python3 deploy.py --profile profiles/local.json            # plan: hashes only, no writes
python3 deploy.py --profile profiles/local.json --apply    # install, with private backups
python3 deploy.py --profile profiles/local.json --rollback <backup-dir printed by --apply>
```

What it writes, under the home directory given by `--home` (default: yours):

- Claude Code agents for the lead and reviewer. Test authors and implementers
  use Codex Markdown instructions under `~/.config/fleet-kit/` or OpenCode
  agent files, depending on their runtime.
- `fleet-<lead|review>.settings.json` for the two Claude Code roles.
- `~/.local/bin/fleet-gate-lead`, `fleet-gate-review` and `fleet-role-launch`.
- If the profile has a `manager` role, the installer writes the policy, manager
  role and operator commands. With `"runtime": "codex"` it writes a Markdown
  file under `~/.config/fleet-kit/`. With `"runtime": "claude"` it writes a
  `fleet-manager` agent and creates `fleet-manager.settings.json` only if
  missing, with all tools allowed in `auto` mode. `model` and `effort` are
  optional for either manager runtime.

**Existing machine.** The profile sets the model and effort. The installer
keeps credentials and existing frontmatter outside managed fields, and adds
kit permissions to existing Claude Code and OpenCode writer rules. The instruction body is
replaced by policy + role + the profile's overlay files, so anything a role must
still know about this machine or its projects belongs in the overlay folder
(`shared.md`, `<role>.md`). An OpenCode writer whose permission block is not laid
out as `edit:`, `bash:`, `task: deny` is refused; adapt it by hand.

**New machine.** Missing files get restrictive starters. Claude Code roles run in
`dontAsk` with only kit reads and their own gate command allowed. OpenCode
implementers and test authors can reach only the worktree root and the profile's
repositories; an implementer may edit only inside the checkout its session runs
in, the test author only under `tests/` or `test/` there. Add the grants your
projects need (Git, test runners, Herdr) to the installed files yourself, then
re-run the plan: the installer keeps what you added.

**Every machine.** Claude Code and OpenCode role rules include kit-managed denies
for protected files or commands. Codex workers use the workspace-write sandbox,
with approvals disabled and shell network access turned off. Their instructions
define test-only edits and Git command limits. The lead checks the changed paths
before publication and the gate checks scope. If Codex blocks Git metadata writes
in a linked worktree, the worker leaves the patch there for the lead to commit.

`--rollback` restores the backups and refuses to overwrite a file changed since
the install. An interrupted `--apply` can be rolled back the same way.

Running clients keep their old configuration: restart or resume each one in its
existing pane after an install. Check afterwards, on this machine, that each
client loaded what was installed (for OpenCode: `opencode debug agents --standalone`
in the role's checkout).

After every install run `python3 check.py --profile profiles/local.json`
([BOUNDARY-CHECK.md](BOUNDARY-CHECK.md)).

## Restarting with context

For an interrupted turn on the same card, use the same worktree and resume its
session ID. A launcher restart preserves the conversation when you resume it.
If the conversation has grown large, use the client's compaction at a safe
handoff or start a fresh session with the checkpoint in [POLICY.md](../POLICY.md).
Include the relevant decisions and evidence paths in that checkpoint so the
worker can read the few source files and log excerpts it needs. Verify the
branch, HEAD, working changes and assigned scope before it continues.

## Launching roles

Use the launcher to load the selected worker's instructions, model and permission settings.

- `fleet-role-launch <role> --cwd <worktree>` starts an OpenCode role (test
  author, implementers) in its own repository checkout under
  `<worktree_root>/<role>/`; `--session <id>` resumes. A role with
  `"opencode_config"` in the profile is started with that extra client
  configuration file and refuses to start without it. OpenCode 2 is required:
  each role runs its own private server (`--standalone`), because the shared
  background server ignores a client's configuration, and the agent is chosen
  through configuration because the interactive client has no `--agent`.
  OpenCode 2 does not run v1 plugins (`server` hooks); a role whose
  configuration loads one must have it ported before that role is used.
- `fleet-role-launch lead`, `reviewer` or `manager` starts a Claude Code role
  when configured for Claude. It uses its own agent and settings file, in the
  workspace unless `--cwd` is given. The lead and reviewer always run without
  prompts. The Claude manager uses the mode in its settings file.
  `--session <id>` resumes, and further options go to the client unchanged.
- `fleet-role-launch manager` with `"runtime": "codex"` uses the existing
  ChatGPT login and loads the installed manager instructions. It uses the
  configured workspace unless `--cwd` is given, and honors Codex's normal
  sandbox and approval settings. `--session <id>` takes a Codex session ID.
  When switching from Claude, start a new session with a short board and
  worktree handoff, and keep the Claude session available for reference.
- `fleet-role-launch <worker> --cwd <worktree>` starts a Codex test author or
  implementer in its own checkout under `<worktree_root>/<worker>/`. It uses the
  existing ChatGPT login, like the manager. `--session <id>` takes a Codex session ID.

To move an OpenAI worker from OpenCode to Codex, set its `runtime` to `codex`
and use the Codex model ID without the `openai/` prefix. Remove that worker's
OpenCode-specific `permission` and `opencode_config` entries after checking the
Codex boundaries above. Reinstall, start a fresh Codex session in the existing
worktree, and hand off the card and checkpoint. Keep the OpenCode session ID
for reference.

No role may run the launcher from its own shell tool. The lead types the command
into a pane that is at a shell.
