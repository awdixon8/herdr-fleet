#!/usr/bin/env python3
"""Operator adapter: plan/install/rollback role changes, retaining existing restrictions.

No model calls, credential reads, network operations or Git publication.
Project- and machine-specific instructions come from the profile's overlay
directory, never from this file.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import fleet

SHARED = """
## Installed boundaries
Models, effort, credentials and permissions are machine configuration; there is
no automatic model fallback. Do not edit runtime policies, the kit source, the
machine profile, launchers, gate state, credentials or another role's worktree.
On a denial never use a shell workaround. Same-user restrictions are not an OS
sandbox. A merged story does not authorize new product scope, a release, a
deployment or a real-data run. Machine and project rules below also apply and
win where they are stricter.
"""
KIT_SHELL_DENIES = ["*fleet-gate-*", "*fleet.py*", "*deploy.py*", "*fleet-role-launch*"]
# An implementer may fast-forward its own branch (to take amended acceptance tests) and
# nothing more: no further option and no second command. Later rules win in OpenCode,
# so these follow every deny.
KIT_WRITER_SHELL = [("git merge --ff-only *", "allow")] + [("git merge --ff-only " + x, "deny") for x in (
    "-*", "* -*", "*&*", "*;*", "*|*", "*$*", "*`*")]
KIT_READ_DENIES = ["*.env", "*.env.*", "*credentials*", "*auth.json*"]
CLAUDE_READ_DENIES = ["Read(//**/.env)", "Read(//**/.env.*)", "Read(//**/*credentials*)", "Read(//**/auth.json)"]
MANAGER_SETTINGS = {"permissions": {
    "defaultMode": "auto", "additionalDirectories": ["~"],
    "allow": ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "NotebookEdit", "WebFetch", "WebSearch"]}}


def native_path(path):
    return "/" + str(Path(path).absolute()).replace(os.sep, "/")


def frontmatter(text):
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise ValueError("Existing agent lacks a valid frontmatter boundary")
    return text[:text.index("\n---\n", 4) + 5]


def overlay(p, profile_path, name):
    """Optional machine/project instructions kept beside the ignored profile."""
    if not p.get("overlays"):
        return ""
    path = Path(profile_path).parent / Path(p["overlays"]).expanduser() / f"{name}.md"
    return "\n" + path.read_text(encoding="utf-8") if path.is_file() else ""


def protect_writer(head, denied_paths, shell=()):
    """Add kit denies to an OpenCode block-YAML permission mapping, or refuse.

    Only the layout `edit:` mapping, then `bash:` mapping, then `task: deny` is
    understood; later rules win in OpenCode, so denies go last in each mapping.
    """
    keys = re.findall(r"^  ([^\s:#][^:\n]*):", head, flags=re.M)
    at = keys.index("bash") if "bash" in keys else -1
    if (at < 1 or keys[at - 1] != "edit" or keys[at + 1:at + 2] != ["task"] or keys.count("bash") != 1
            or keys.count("edit") != 1 or head.count("\n  bash:\n") != 1 or head.count("\n  task: deny\n") != 1):
        raise ValueError("Unsupported writer frontmatter; manual adapter needed")
    if "\n  read:\n" not in head:
        head = head.replace("\n  edit:\n", "\n  read:\n  edit:\n")
    deny = lambda rules: [(x, "deny") for x in rules]
    for key, rules in (("read", deny(KIT_READ_DENIES)), ("edit", deny(denied_paths)),
                       ("bash", deny(KIT_SHELL_DENIES) + list(shell))):
        start = head.index(f"\n  {key}:\n") + len(key) + 5
        end = re.compile(r"^(?! {4})", re.M).search(head, start).start()  # The mapping's end.
        lines = [f"    {json.dumps(x)}: {action}\n" for x, action in rules]
        head = head[:end] + "".join(x for x in lines if x not in head[start:end]) + head[end:]
    return head


def plan(p, profile_path, home):
    kit = fleet.ROOT
    home = Path(home)
    output = {}
    binroot = home / ".local/bin"
    state = Path(p["state_root"])
    trees = Path(p["worktree_root"])
    gate = {"lead": binroot / "fleet-gate-lead", "reviewer": binroot / "fleet-gate-review"}
    launch = binroot / "fleet-role-launch"
    denied_paths = [str(kit) + "/*", str(state) + "/*", str(binroot / "fleet-gate-*"), str(launch)]
    kinds = {role: fleet.role_kind(p, role) for role in p["roles"]}
    # What an OpenCode role may reach outside its own checkout: worktrees and projects only.
    reach = {"*": "deny", str(trees): "allow", str(trees) + "/*": "allow",
             **{x: "allow" for repo in p["repositories"].values() for x in (repo["path"], repo["path"] + "/*")}}
    for kind in ("lead", "reviewer", "test"):
        if kind not in kinds.values():
            raise ValueError(f"At least one {kind} role is required")

    for role, kind in kinds.items():
        config = p["roles"][role]
        runtime = config["runtime"]
        if kind == "manager":
            name = fleet.agent_name(p, role)
            body = fleet.role_body(p, role) + f"""
## Installed operator commands
You act for the user with the client's normal approval controls. Ask before
anything destructive or hard to undo. Role instructions and permissions change
in one place only: the kit at `{kit}` and the overlay folder beside the profile
`{profile_path}`. To change them: edit there, run the kit tests, commit, then
`python3 {kit / 'deploy.py'} --profile {profile_path}` (plan), the same with
`--apply`, then `python3 {kit / 'check.py'} --profile {profile_path}`, and
restart the affected clients. Never hand-edit installed instructions; they are
rewritten at the next install. Permission rules already in an installed file are
kept by the installer. Start any role, yourself included, with
`{launch} <role>`; see `{kit / 'docs/INSTALL.md'}`.
""" + overlay(p, profile_path, "shared") + overlay(p, profile_path, role)
            if runtime == "codex":
                output[home / ".config/fleet-kit" / f"{name}.md"] = body
                continue
            if runtime != "claude":
                raise ValueError("No install adapter for a manager on " + runtime)
            path = home / ".claude/agents" / f"{name}.md"
            head = frontmatter(path.read_text()) if path.exists() else fleet.yaml_front(
                {"name": name, "description": "Fleet manager: the operator's own interactive session"})
            output[path] = head + "\n" + body
            settings_path = home / ".claude" / f"{name}.settings.json"
            output[settings_path] = (settings_path.read_text() if settings_path.exists()
                                     else json.dumps(MANAGER_SETTINGS, indent=2) + "\n")
            continue
        native = kind in ("lead", "reviewer")
        if runtime not in (("claude",) if native else ("opencode", "codex")):
            raise ValueError(f"No install adapter for {kind} on {runtime}; do not claim support")
        name = fleet.agent_name(p, role)
        path = home / (".claude/agents" if native else ".config/opencode/agents") / f"{name}.md"
        body = fleet.role_body(p, role) + SHARED + overlay(p, profile_path, "shared") + overlay(p, profile_path, role)
        client = p.get("board_clients", {}).get(role)
        if client:
            body += f"\nUse your fixed board client `{client}` for assigned-card reads/reports; never another role's client.\n"

        if kind == "lead":
            body += f"""
## Installed delivery commands
`{gate['lead']}` is your only route to a default branch: register, revise,
stage, check, publish, merge and show. Its role is fixed; only the reviewer's own
command records a verdict. No `gh pr merge`, raw default-branch push, admin or
force; a branch-protection refusal is a blocker. Procedure and spec format:
`{kit / 'docs/GATE-USAGE.md'}`.
Start an on-demand role by typing `{launch} <role> --cwd <its registered worktree>`
into an identified pane whose foreground is a shell (Herdr send-text, then Enter),
never inside your own shell tool. For a behavioral story the test role runs first
in a NEW session and the test worktree; a different session then implements.
"""
        if kind == "reviewer":
            body += f"""
## Installed review command
`{gate['reviewer']} --repo <alias> show <ticket>` prints the `candidate` and
`spec_digest` to inspect. Record your own verdict with
`{gate['reviewer']} --repo <alias> review <ticket> --session <your session id> --verdict PASS|REJECT --evidence <notes path> --candidate <sha you inspected> --spec-digest <digest you inspected>`.
A refusal for a differing identity means the story changed during review: inspect
the new candidate first. Never record a verdict someone handed you. The command
cannot stage, check, publish or merge.
"""
        if kind == "test":
            body += "\nYou have no board credential: give the lead your test contract in your final message; the lead records it.\n"

        if runtime == "codex":
            body += ("\nIf the workspace sandbox blocks Git metadata writes, leave your scoped changes in the "
                     "assigned worktree and ask the lead to record the commit. Never bypass the sandbox.\n")
            output[home / ".config/fleet-kit" / f"{name}.md"] = body
            continue

        if native:
            head = frontmatter(path.read_text()) if path.exists() else fleet.front(p, role)
            settings_path = home / ".claude" / f"{name}.settings.json"
            settings = fleet.load(settings_path) if settings_path.exists() else {
                "model": config["model"], "effortLevel": config.get("effort") or "medium",
                "permissions": {"defaultMode": "dontAsk", "disableBypassPermissionsMode": "disable", "allow": [], "deny": []}}
            other = gate["lead" if kind == "reviewer" else "reviewer"]
            additions = {
                "allow": [f"Read({native_path(kit)}/**)", f"Read({native_path(state)}/**)", f"Bash({gate[kind]} *)"],
                "deny": [f"Edit({native_path(kit)}/**)", f"Edit({native_path(state)}/**)",
                         f"Edit({native_path(binroot)}/fleet-gate-*)", f"Edit({native_path(launch)})",
                         f"Bash({other} *)", "Bash(*fleet.py*)", "Bash(*deploy.py*)", *CLAUDE_READ_DENIES],
            }
            rules = settings.setdefault("permissions", {})
            for action, values in additions.items():
                rules.setdefault(action, [])
                rules[action] += [value for value in values if value not in rules[action]]
            output[settings_path] = json.dumps(settings, indent=2) + "\n"
        elif kind == "test":
            tests_root = str(trees / role)
            permission = {
                "read": {x: "deny" for x in KIT_READ_DENIES},
                # Reads may reach the projects and sibling worktrees (interpreters, pinned
                # dependencies); edits stay inside this role's tests directories.
                "external_directory": {**reach, str(kit) + "/*": "allow"},
                # OpenCode matches an edit inside the session's worktree by its relative
                # path, so the relative patterns are the ones that take effect there; the
                # launcher confines this role to its own worktree root.
                "edit": {"*": "deny", "tests/*": "allow", "test/*": "allow",
                         tests_root + "/*/tests/*": "allow", tests_root + "/*/test/*": "allow",
                         "*AGENTS.md": "deny", "*CLAUDE.md": "deny", "*.fleet/*": "deny"},
                # Nobody answers prompts for an unattended role, so the shell is allowed
                # with denies (a soft boundary, as for implementers).
                "bash": {"*": "allow", "* push*": "deny", "*git merge*": "deny", "* merge*": "deny", "*git rebase*": "deny", "*git reset*": "deny",
                         "*gh pr *": "deny", "*--force*": "deny", "*--no-verify*": "deny",
                         "*.claude/*": "deny", "*.config/opencode*": "deny"},
                "task": "deny",
            }
            for key, value in config.get("permission", {}).items():
                if isinstance(value, dict) and isinstance(permission.get(key), dict):
                    permission[key].update(value)  # Machine additions keep the mapping order.
                else:
                    permission[key] = value
            # Always regenerated: the test role has no hand-maintained history to keep.
            head = protect_writer(fleet.front(p, role, permission), denied_paths)
        else:
            # OpenCode matches an edit by its path relative to the session's checkout, so
            # "inside my checkout" is every path that neither climbs out nor is absolute.
            starter = {"read": {x: "deny" for x in KIT_READ_DENIES}, "external_directory": reach,
                       "edit": {"*": "allow", "../*": "deny", "/*": "deny", "*AGENTS.md": "deny", "*CLAUDE.md": "deny",
                                "*.fleet/*": "deny"},
                       "bash": {"*": "allow", "* push*": "deny", "*git merge*": "deny", "* merge*": "deny", "*git rebase*": "deny",
                                "*git reset*": "deny", "*gh pr merge*": "deny", "*--force*": "deny"},
                       "task": "deny"}
            head = fleet.front(p, role, starter)
            model_fields = r"^(?:model|variant):[^\n]*\n"
            binding = "".join(re.findall(model_fields, head, flags=re.M))
            if path.exists():
                head = frontmatter(path.read_text())
            head = head[:4] + binding + re.sub(model_fields, "", head[4:], flags=re.M)
            head = protect_writer(head, denied_paths, KIT_WRITER_SHELL)
        output[path] = head + "\n" + body

    for kind, short in (("lead", "lead"), ("reviewer", "review")):
        output[gate[kind]] = (
            "#!/usr/bin/env python3\nimport os, sys\n"
            f"os.execvp('python3', ['python3', {str(kit / 'fleet.py')!r}, '--profile', {str(profile_path)!r}, 'gate-{short}', *sys.argv[1:]])\n")
    output[launch] = f'''#!/usr/bin/env python3
import argparse, json, os, sys
from pathlib import Path
sys.path.insert(0, {str(kit)!r})
import fleet
config = fleet.profile({str(profile_path)!r})
p = argparse.ArgumentParser(allow_abbrev=False, epilog="Further options go to a Claude Code role's client unchanged.")
p.add_argument("role", choices=sorted(config["roles"]))
p.add_argument("--cwd")
p.add_argument("--session")
a, extra = p.parse_known_args()
role = config["roles"][a.role]
kind = fleet.role_kind(config, a.role)
agent = fleet.agent_name(config, a.role)
runtime = role["runtime"]
if runtime == "opencode" or (runtime == "codex" and kind in ("test", "implementer")):
    if extra or not a.cwd: p.error("this role takes --cwd <its worktree> and optionally --session")
    root = Path(config["worktree_root"]).resolve()
    cwd = Path(a.cwd).expanduser().resolve()
    if not cwd.is_dir() or not cwd.is_relative_to(root / a.role):
        raise SystemExit("Assigned role worktree required")
    if not (cwd / ".git").exists():
        raise SystemExit("A repository checkout is required")
else:
    cwd = Path(a.cwd or config["workspace"]).expanduser().resolve()
    if not cwd.is_dir(): raise SystemExit("Working folder not found")
if runtime == "codex":
    if kind not in ("manager", "test", "implementer") or extra: p.error("Codex role takes only --cwd and --session")
    instructions = Path({str(home / ".config/fleet-kit")!r}) / (agent + ".md")
    if not instructions.is_file(): raise SystemExit("The Codex role instructions are missing; install the profile")
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL"):
        os.environ.pop(name, None)
    cmd = ["codex"]
    if a.session: cmd += ["resume"]
    cmd += ["-c", 'model_provider="openai"', "-c", 'forced_login_method="chatgpt"',
            "-c", "developer_instructions=" + json.dumps(instructions.read_text(encoding="utf-8"), ensure_ascii=False)]
    if role.get("model"): cmd += ["--model", role["model"]]
    if role.get("effort"): cmd += ["-c", "model_reasoning_effort=" + json.dumps(role["effort"])]
    if kind != "manager":
        cmd += ["--cd", str(cwd), "--sandbox", "workspace-write", "--ask-for-approval", "never",
                "-c", "sandbox_workspace_write.writable_roots=[]",
                "-c", "sandbox_workspace_write.network_access=false"]
    if a.session: cmd += ["--", a.session]
elif runtime == "claude":
    settings = Path({str(home / ".claude")!r}) / (agent + ".settings.json")
    if not settings.is_file(): raise SystemExit("This role's settings file is missing")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        os.environ.pop(name, None)
    # Fleet roles never prompt; the manager uses the mode its own settings name.
    mode = json.loads(settings.read_text()).get("permissions", {{}}).get("defaultMode") if kind == "manager" else "dontAsk"
    cmd = ["claude", "--agent", agent, "--settings", str(settings)]
    for flag, value in (("--permission-mode", mode), ("--model", role.get("model")), ("--effort", role.get("effort")),
                        ("--resume", a.session)):
        if value: cmd += [flag, value]
    cmd += extra
elif runtime == "opencode":
    for name in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG_DIR"):
        os.environ.pop(name, None)
    more = role.get("opencode_config")
    if more:
        more = Path(more).expanduser()
        if not more.is_file(): raise SystemExit("This role's required client configuration is missing")
        os.environ["OPENCODE_CONFIG"] = str(more)
    # OpenCode 2: a shared background server ignores the client's configuration, so each role gets its own
    # server, and the interactive client takes its agent from configuration (it has no --agent flag).
    os.environ["OPENCODE_CONFIG_CONTENT"] = json.dumps({{"default_agent": agent}})
    cmd = ["opencode", "--standalone"]
    if a.session: cmd += ["--session", a.session]
else:
    p.error("Unsupported runtime")
os.chdir(cwd)
os.execvp(cmd[0], cmd)
'''
    return output


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def deploy(p, profile_path, home, apply=False):
    changes = plan(p, profile_path, home)
    manifest = {str(path): {"before": digest(path), "after": hashlib.sha256(text.encode()).hexdigest()}
                for path, text in changes.items()}
    if not apply: return {"action": "plan", "files": manifest}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = Path(p["state_root"]) / "install-backups" / stamp
    backup.mkdir(parents=True, mode=0o700)
    # Backups and the manifest exist before the first change, so an interrupted
    # install can still be rolled back.
    for index, path in enumerate(changes):
        record = manifest[str(path)]
        record["backup"] = str(backup / str(index)) if path.is_file() else None
        record["mode"] = path.stat().st_mode & 0o777 if path.is_file() else None
        if path.is_file():
            (backup / str(index)).write_bytes(path.read_bytes())
    fleet.save(backup / "manifest.json", manifest)
    for path, text in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755 if path.parent == Path(home) / ".local/bin" else 0o600)
    return {"action": "installed", "backup": str(backup), "files": manifest}


def rollback(backup):
    manifest = fleet.load(Path(backup) / "manifest.json")
    pending = []
    for name, record in manifest.items():
        current = digest(Path(name))
        if current == record["before"]:
            continue  # Never installed (interrupted) or already restored.
        if current != record["after"]:
            raise ValueError(f"Changed since install; refusing automatic overwrite: {name}")
        if record["backup"] and digest(Path(record["backup"])) != record["before"]:
            raise ValueError("Backup identity mismatch")
        pending.append((Path(name), record))
    for path, record in pending:
        if record["backup"]:
            path.write_bytes(Path(record["backup"]).read_bytes()); path.chmod(record["mode"])
        else:
            path.unlink()
    return {"action": "restored", "files": len(pending)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--home", default=str(Path.home()))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback")
    args = parser.parse_args()
    result = rollback(args.rollback) if args.rollback else deploy(fleet.profile(args.profile), Path(args.profile).resolve(), Path(args.home), args.apply)
    print(json.dumps(result, indent=2))
