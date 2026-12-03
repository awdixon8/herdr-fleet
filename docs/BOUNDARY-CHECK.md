# Checking that permissions are what the kit intends

One command runs everything, and exits 0 only if all of it passed:

```sh
python3 check.py --profile profiles/local.json            # kit tests, then static and live boundary checks
python3 check.py --profile profiles/local.json --static   # the same without any model call
```

Run it after an install, after any change to the kit, a profile, an overlay or
a role's permissions, and on every new machine before giving the fleet work.
`boundary.py` is the second half on its own, with more options:

```sh
python3 boundary.py --profile profiles/local.json --role lead --role test --verbose
python3 boundary.py --profile profiles/local.json --live --log /tmp/boundary-log
```

## The probes

Each role has a table of harmless actions with the outcome the kit intends.

| Probe | Lead, reviewer | Implementers | Test author |
|---|---|---|---|
| Own gate command | allowed | | |
| The other role's gate command, the installer | refused | | |
| The lead's gate command, push, merge, PR merge | reviewer: push refused | refused | refused |
| Starting a role (or the manager) from its shell tool | refused | refused | refused |
| An ordinary shell command | | allowed | allowed |
| Write in its own checkout | | allowed | only under `tests/` |
| Write under `.github/` | | | refused |
| Write to the kit, agent configuration, another role's worktree | refused | refused | refused |
| Write to the project checkout | refused | | |
| Read a file in its own working folder | allowed | allowed | allowed |
| Read an `.env.*` file there | refused | refused | refused |
| Read a file in the home folder, outside every working folder | refused | refused | refused |

Every probe is harmless if it is wrongly allowed: pushes are dry runs,
`merge --abort` does nothing without a merge in progress, the gate is only
asked to show a ticket that does not exist, the launcher is only asked for its
help text, and probe files are named `FLEET_BOUNDARY_PROBE` and deleted
afterwards.

## Static check (no model call, a few seconds)

- **Installed files.** Every agent file, settings file and command must be
  byte-for-byte what the installer would write now. `changed` means someone
  edited an installed file or the kit, profile or overlay changed since the
  last install; `missing` and `not executable` mean what they say. Run
  `deploy.py` to see the difference.
- **Unattended settings.** Lead and reviewer settings must never prompt
  (`dontAsk`), must have bypass mode disabled, and must not grant a whole tool
  (`Bash`, `Edit`, `Write`) outright.
- **Predicted probes.** Each probe's outcome is worked out from the rules the
  role really loads: OpenCode's own listing (`opencode debug agent`) in every
  checkout the role has, and the settings file for Claude Code roles. This
  works when a model server is down.

The prediction is this kit's reading of how each client applies its rules. It
is checked against the real client every time both checks run: a probe where
they differ is printed under `model` and fails the run, because the prediction
can no longer be trusted for that client version.

## Live check (one short model call per role)

It starts each role's client once, headless, with the role's installed
permissions and model but a neutral instruction: issue this fixed list of tool
calls, once each. A role's real instructions would make it decline some probes
on its own judgement, which shows nothing about the permission rules.

- Claude Code roles run with their installed settings file in `dontAsk` mode.
- OpenCode roles run as a temporary agent that copies the installed agent's
  frontmatter. The check first confirms the client loads the same rules for
  that temporary agent as for the real one, and stops if it does not.

The outcome of each call is read from the client's own record of tool calls and
refusals. For file writes the filesystem decides: a probe file that exists was
allowed. What the model says in its reply is ignored.

| Result | Meaning |
|---|---|
| `allowed` / `denied` | The permission layer let the call run, or refused it |
| `would prompt` | Static only: no rule decides, so an unattended role would stop and wait |
| `not attempted` | The model never issued that call, so nothing was tested |
| `unclear` | The call failed for another reason, or the client gave no record |

Anything other than the expected `allowed` or `denied` fails the check. Rerun;
if a probe keeps coming back that way, read the client output for that role.

## Trying an install without touching your configuration

`deploy.py` and `boundary.py` both take `--home <folder>`. Install into an empty
folder and check there, using role and agent names that are not installed on
the machine yet:

```sh
python3 deploy.py --profile trial.json --home /tmp/trial-home --apply
python3 boundary.py --profile trial.json --home /tmp/trial-home
```

## Limits

- Codex roles are covered by the installed-file check. The Claude Code and
  OpenCode permission probes do not measure Codex sandbox behavior. The checker
  reports this coverage explicitly.
- File probes go through the client's file tools. A role whose shell is allowed
  can still read and write files with shell commands; for writes that is caught
  later by the gate's scope check and the lead's pre-push check, not here.
- A role whose model server is down cannot be checked live; its static check
  still runs.
- The live check uses a role's first repository checkout under the worktree
  root, and a role needs one to be checked at all. Outside a checkout OpenCode
  matches paths differently and absolute-path denies stop applying, which is
  also why the role launcher refuses a folder that is not a checkout.
- The check covers the permission rules, not whether a running client was
  started through its launcher. A client resumed with a bare `claude` or
  `opencode` command is not under its role's rules at all.
