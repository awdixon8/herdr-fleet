#!/usr/bin/env python3
"""Portable fleet rendering and exact-result integration gate (stdlib only)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def run(argv, cwd=None, check=True):
    result = subprocess.run([str(a) for a in argv], cwd=cwd, capture_output=True, text=True, timeout=5400)
    if check and result.returncode:
        raise ValueError(f"Command failed ({result.returncode}): {argv[0]}: {result.stderr[-2000:]}")
    return result


def git(repo, *args):
    return run(["git", "-C", repo, *args]).stdout.strip()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".fleet-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value):
        raise ValueError("Invalid stable identifier")
    return value


def relpath(value):
    p = PurePosixPath(value)
    if p.is_absolute() or ".." in p.parts or "\\" in value or not p.parts:
        raise ValueError("Scope paths must be repository-relative POSIX paths")
    return value


def profile(path):
    d = load(path)
    if d.get("schema") != 1 or d.get("source_of_truth") not in ("board", "files"):
        raise ValueError("Unknown machine-profile schema/status authority")
    if "role_models" in d:
        if "roles" in d:
            raise ValueError("Use either role_models or legacy roles")
        d["roles"] = {}
        for kind, assignments in d.pop("role_models").items():
            if kind not in KINDS:
                raise ValueError(f"Unknown role kind: {kind}")
            for role, config in assignments.items():
                if role in d["roles"]:
                    raise ValueError(f"Duplicate role name: {role}")
                d["roles"][role] = dict(config, kind=kind)
    names = set()
    for role, config in d.get("roles", {}).items():
        identifier(role)
        kind = role_kind(d, role)
        name = (config["runtime"], identifier(agent_name(d, role)))
        if name in names:
            raise ValueError(f"Duplicate {name[0]} agent name: {name[1]}")
        names.add(name)
        if config["runtime"] == "codex" and ("permission" in config or "opencode_config" in config):
            raise ValueError(f"{role}: remove OpenCode-specific settings before moving to Codex")
    for key in ("workspace", "state_root", "worktree_root"):
        d[key] = str(Path(d[key]).expanduser().absolute())
    for alias, repo in d["repositories"].items():
        identifier(alias)
        repo["path"] = str(Path(repo["path"]).expanduser().absolute())
        for ref in (repo["remote"], repo["base"]):
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", ref) or ".." in ref:
                raise ValueError("Unsafe remote/base")
        if not repo.get("required_checks"):
            raise ValueError("Explicit required CI job names needed, even without branch protection")
    return d


KINDS = ("manager", "lead", "reviewer", "test", "implementer")


def role_kind(p, role):
    """Role responsibility; any role name not itself a kind is an implementer."""
    kind = p["roles"].get(role, {}).get("kind") or (role if role in KINDS else "implementer")
    if kind not in KINDS:
        raise ValueError(f"Unknown role kind: {kind}")
    return kind


def agent_name(p, role):
    return p["roles"].get(role, {}).get("agent") or ("fleet-review" if role == "reviewer" else "fleet-" + role)


def role_body(p, role):
    source = role_kind(p, role)
    return ((ROOT / "POLICY.md").read_text() + "\n" + (ROOT / "roles" / f"{source}.md").read_text()
            + "\n## Machine binding (configuration, not policy)\n"
            + f"Status authority: {p['source_of_truth']}. Workspace: {p['workspace']}.\n"
            + f"Worktree root: {p['worktree_root']}. State root: {p['state_root']}.\n"
            + "Repositories: " + ", ".join(p["repositories"]) + ".\n")


def yaml_front(data):
    """Frontmatter as plain block YAML: scalars and nested string mappings only."""
    lines = []

    def emit(mapping, indent):
        for key, value in mapping.items():
            name = key if re.fullmatch(r"[A-Za-z_]+", key) else json.dumps(key)
            if isinstance(value, dict):
                lines.append(" " * indent + name + ":")
                emit(value, indent + 2)
            else:
                plain = isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_./-]*", value)
                lines.append(" " * indent + f"{name}: {value if plain else json.dumps(value)}")
    emit(data, 0)
    return "---\n" + "\n".join(lines) + "\n---\n"


def front(p, role, permission=None):
    """Starter frontmatter for a machine that has no such agent yet."""
    config = p["roles"][role]
    runtime = config["runtime"]
    if runtime not in ("claude", "opencode"):
        raise ValueError("Runtime adapter not implemented; do not claim support")
    data = {"name": agent_name(p, role)} if runtime == "claude" else {}
    data.update(description=f"Portable fleet {role_kind(p, role)} ({role})")
    if runtime == "claude":
        data.update(model=config["model"], effort=config.get("effort") or "medium", permissionMode="dontAsk",
                    tools="Read, Glob, Grep, Bash, Edit, Write")
    else:
        data.update(mode="primary", model=config["model"])
        if config.get("effort"):
            data["variant"] = config["effort"]
        data["permission"] = permission or {"edit": "deny", "task": "deny"}
    return yaml_front(data)


def render(p, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    rendered = []
    for role, config in p["roles"].items():
        body = role_body(p, role)
        name = agent_name(p, role)
        runtime = config["runtime"]
        # Inspection copy only: deploy.py builds the installed permissions.
        if runtime == "codex":
            text = body
        else:
            text = front(p, role) + "\n" + body
        path = output / runtime / "agents" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        rendered.append(str(path))
    save(output / "manifest.json", {"profile_digest": sha(p), "files": rendered,
         "status": "rendered only; operator must validate runtime permissions before install"})
    return rendered


class Gate:
    def __init__(self, p, alias):
        self.p, self.alias = p, identifier(alias)
        self.config = p["repositories"][alias]
        self.repo = Path(self.config["path"])
        self.root = Path(p["state_root"]) / "gates" / alias
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, ticket):
        return self.root / (identifier(ticket) + ".json")

    @contextmanager
    def lock(self):
        lock = self.root / ".lock"
        try:
            lock.mkdir()
        except FileExistsError:
            raise ValueError("Gate already active; inspect owner before manually clearing stale lock")
        try:
            save(lock / "owner.json", {"pid": os.getpid(), "time": datetime.now(timezone.utc).isoformat()})
            yield
        finally:
            (lock / "owner.json").unlink(missing_ok=True)
            lock.rmdir()

    def remote(self, branch):
        out = git(self.repo, "ls-remote", "--heads", self.config["remote"], f"refs/heads/{branch}")
        if len(out.splitlines()) != 1:
            raise ValueError("Expected one existing remote ref")
        return out.split()[0]

    def oid(self, ref):
        if not re.fullmatch(r"[0-9a-f]{40}", ref):
            raise ValueError("Full exact commit SHA required")
        git(self.repo, "cat-file", "-e", ref + "^{commit}")
        return ref

    def fork(self, base, commit):
        """Where `commit` left the default-branch history that `base` is on."""
        found = run(["git", "-C", str(self.repo), "merge-base", base, commit], check=False).stdout.strip()
        if not found:
            raise ValueError("Commit does not start from the default branch")
        return found

    def changed(self, base, head):
        # No rename/copy pairing and NUL-separated names: every added, deleted or
        # moved path is listed on its own, whatever characters it contains.
        out = git(self.repo, "diff", "--no-renames", "--name-only", "-z", base, head)
        return [name for name in out.split("\0") if name]

    def archive(self, ticket, state):
        save(self.root / "history" / f"{ticket}-{sha(state)}.json", state)

    def test_hashes(self, commit, paths):
        result = {}
        for path in paths:
            relpath(path)
            # ls-tree mode binds regular test files; symlink tests aren't accepted.
            entry = git(self.repo, "ls-tree", commit, "--", path).split()
            if len(entry) < 4 or entry[0] not in ("100644", "100755") or entry[1] != "blob":
                raise ValueError(f"Acceptance test must be an exact tracked regular file: {path}")
            result[path] = entry[2]
        return result

    @contextmanager
    def worktree(self, commit):
        parent = self.root / "scratch"
        parent.mkdir(exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix="candidate-", dir=parent))
        path.rmdir()
        git(self.repo, "worktree", "add", "--detach", str(path), commit)
        try:
            yield path
        finally:
            # Only this gate-created disposable tree is removed. User trees untouched.
            git(self.repo, "worktree", "remove", "--force", str(path))

    def register(self, spec, revise=False):
        ticket = identifier(spec["id"])
        previous = self.state(ticket) if self.path(ticket).exists() else None
        if previous and not revise:
            raise ValueError("Task already registered; revise explicitly without overwriting evidence")
        if previous and previous["stage"] == "merged":
            raise ValueError("Merged story is immutable; register a linked follow-up")
        if spec.get("approved") is not True or not spec.get("approval_evidence"):
            raise ValueError("Explicit approved task and evidence required")
        for key in ("outcome", "implementer_session", "head_branch", "checks", "scope"):
            if not spec.get(key):
                raise ValueError(f"Missing task field: {key}")
        branch = spec["head_branch"]
        if not re.fullmatch(r"fleet/[A-Za-z0-9][A-Za-z0-9._/-]*", branch) or ".." in branch:
            raise ValueError("Expected fleet development head branch")
        if not isinstance(spec.get("pr"), int) or isinstance(spec["pr"], bool) or spec["pr"] <= 0:
            raise ValueError("Existing PR number required")
        for path in spec["scope"]:
            relpath(path)
        self.oid(spec["base"])
        self.oid(spec["head"])
        for check in spec["checks"]:
            if not isinstance(check, list) or not check or not all(isinstance(a, str) for a in check):
                raise ValueError("Checks are nonempty argv arrays, not shell strings")
        exception = spec.get("test_exception")
        if exception:
            if exception.get("kind") not in ("documentation", "configuration", "inherited-candidate", "characterization") or not exception.get("approved_by") or not exception.get("reason"):
                raise ValueError("Test exception must be explicit and justified")
            if exception["kind"] == "characterization":
                # Tests of behavior that already exists pass on the base, so no RED can be
                # observed. The gate can only hold the candidate to test files; whether the
                # tests are worth having rests on the recorded evidence and the reviewer.
                if not exception.get("evidence"):
                    raise ValueError("Characterization needs evidence of the broken versions its tests catch")
                outside = [x for x in self.changed(self.fork(spec["base"], spec["head"]), spec["head"]) if not {"tests", "test"} & set(x.split("/")[:-1])]
                if outside:
                    raise ValueError("Characterization candidate changes files outside test folders: " + ", ".join(outside))
        else:
            contract = spec.get("test_contract", {})
            if not contract.get("session") or contract["session"] == spec["implementer_session"]:
                raise ValueError("Separate test-author session required")
            if not contract.get("paths") or not contract.get("red_expected") or not contract.get("red_command"):
                raise ValueError("Acceptance tests and intended RED evidence required")
            test_commit = self.oid(contract["commit"])
            # The tests were written on the default branch as it then was. That branch may
            # have moved since; the checkpoint is still the same tests-only step if it adds
            # nothing but acceptance files to where it left the default branch. The combined
            # result with the current base is what `stage` builds and review and checks judge.
            anchor = self.fork(spec["base"], test_commit)
            if contract["red_command"] not in spec["checks"]:
                raise ValueError("Acceptance command must be among the candidate checks")
            changed = self.changed(anchor, test_commit)
            if not set(changed) <= set(contract["paths"]):
                raise ValueError("Test-author checkpoint contains changes outside acceptance files")
            tests = self.test_hashes(test_commit, contract["paths"])
            if tests != self.test_hashes(spec["head"], contract["paths"]):
                raise ValueError("Implementation changed acceptance test identity; resolve test dispute first")
            with self.worktree(test_commit) as wt:
                red = run(contract["red_command"], wt, check=False)
                if red.returncode == 0 or contract["red_expected"] not in red.stdout + red.stderr:
                    raise ValueError("RED did not fail for the expected reason")
            spec["red_observed"] = {"exit": red.returncode, "expected": contract["red_expected"], "test_blobs": tests}
        # The candidate's own changes: from where it left the default branch, so commits
        # that reached the default branch afterwards are not counted against its scope.
        if not set(self.changed(self.fork(spec["base"], spec["head"]), spec["head"])) <= set(spec["scope"]):
            raise ValueError("Candidate changes files outside approved scope")
        if previous:
            self.archive(ticket, previous)
        state = {"schema": 1, "spec": spec, "spec_digest": sha(spec), "stage": "registered", "review": None, "checks": None}
        save(self.path(ticket), state)
        return state

    def state(self, ticket):
        state = load(self.path(ticket))
        if sha(state["spec"]) != state["spec_digest"]:
            raise ValueError("Task specification changed; restage/review required")
        return state

    def current(self, state):
        spec = state["spec"]
        if self.remote(self.config["base"]) != spec["base"] or self.remote(spec["head_branch"]) != spec["head"]:
            raise ValueError("Remote base/head changed; stage and review a new exact combined result")

    def stage(self, ticket):
        state = self.state(ticket)
        self.current(state)
        spec = state["spec"]
        with self.worktree(spec["base"]) as wt:
            result = run(["git", "-C", wt, "merge", "--no-commit", "--no-ff", spec["head"]], check=False)
            if result.returncode:
                raise ValueError("Combined result conflicts; writer must repair and obtain renewed review")
            tree = git(wt, "write-tree")
            candidate = git(wt, "commit-tree", tree, "-p", spec["base"], "-p", spec["head"],
                            "-m", f"Integrate approved {ticket}")
        if state.get("review"):
            self.archive(ticket, state)
        state.update(candidate=candidate, tree=tree, review=None, checks=None, stage="staged")
        save(self.path(ticket), state)
        return state

    def check(self, ticket):
        state = self.state(ticket)
        self.current(state)
        candidate = state["candidate"]
        records = []
        # Invalidate old green/review first, including when a later command throws.
        if state.get("review"):
            self.archive(ticket, state)
        state.update(checks=None, review=None, stage="checking")
        save(self.path(ticket), state)
        with self.worktree(candidate) as wt:
            for argv in state["spec"]["checks"]:
                result = run(argv, wt, check=False)
                log = self.root / "logs" / ticket / f"{candidate}-{len(records)}.txt"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(result.stdout + result.stderr, encoding="utf-8")
                records.append({"argv": argv, "exit": result.returncode,
                    "log": str(log),
                    "output_sha256": hashlib.sha256((result.stdout + result.stderr).encode()).hexdigest()})
                if result.returncode:
                    break
            dirty = git(wt, "status", "--porcelain", "--untracked-files=normal")
            if dirty:
                raise ValueError("Check modified/untracked source; results cannot certify the candidate")
        state["checks"] = {"candidate": candidate, "records": records,
                           "passed": len(records) == len(state["spec"]["checks"]) and all(r["exit"] == 0 for r in records)}
        state["stage"] = "checked" if state["checks"]["passed"] else "checks-failed"
        save(self.path(ticket), state)
        return state

    def review(self, ticket, session, verdict, evidence, candidate, spec_digest):
        state = self.state(ticket)
        self.current(state)
        spec = state["spec"]
        # The reviewer states what it inspected; a restaged/revised story since then
        # has another identity and needs another inspection.
        if not candidate or candidate != state.get("candidate") or spec_digest != state["spec_digest"]:
            raise ValueError("Current candidate/specification differs from the inspected identity; inspect it and review again")
        authors = {spec["implementer_session"], spec.get("test_contract", {}).get("session")}
        if not session or session in authors or not evidence or verdict not in ("PASS", "REJECT"):
            raise ValueError("Independent reviewer session, verdict and evidence required")
        if verdict == "PASS" and not (state.get("checks") or {}).get("passed"):
            raise ValueError("Passing candidate checks required before approval")
        state["review"] = {"session": session, "verdict": verdict, "evidence": evidence,
                           "candidate": state["candidate"], "base": spec["base"], "head": spec["head"],
                           "spec_digest": state["spec_digest"]}
        state["stage"] = "reviewed" if verdict == "PASS" else "rejected"
        save(self.path(ticket), state)
        return state

    def approved(self, state):
        self.current(state)
        candidate, spec = state["candidate"], state["spec"]
        r, c = state.get("review") or {}, state.get("checks") or {}
        if r.get("verdict") != "PASS" or r.get("candidate") != candidate or r.get("spec_digest") != state["spec_digest"]:
            raise ValueError("Exact independent review PASS missing")
        if not c.get("passed") or c.get("candidate") != candidate:
            raise ValueError("Exact candidate checks missing")
        if git(self.repo, "rev-parse", candidate + "^{tree}") != state["tree"]:
            raise ValueError("Candidate tree mismatch")
        parents = git(self.repo, "show", "-s", "--format=%P", candidate).split()
        if parents != [spec["base"], spec["head"]]:
            raise ValueError("Candidate does not join the reviewed exact base/head")

    def publish(self, ticket):
        state = self.state(ticket)
        self.approved(state)
        ref = f"fleet/integration/{ticket}-{state['candidate'][:12]}"
        git(self.repo, "push", self.config["remote"], f"{state['candidate']}:refs/heads/{ref}")
        if self.remote(ref) != state["candidate"]:
            raise ValueError("Published candidate identity differs")
        state.update(integration_branch=ref, stage="published")
        save(self.path(ticket), state)
        return state

    def hosted(self, state):
        github = self.config["github"]
        pr = json.loads(run(["gh", "api", f"repos/{github}/pulls/{state['spec']['pr']}"]).stdout)
        # The PR's recorded base commit is not compared: the host keeps the value from when
        # the PR was opened, so it goes stale whenever the default branch moves. The live
        # default-branch tip is checked against the reviewed base in `current`.
        if pr["state"] != "open" or pr["head"]["sha"] != state["spec"]["head"]:
            raise ValueError("PR identity/state changed")
        if pr["base"]["ref"] != self.config["base"] or pr["head"]["repo"]["full_name"] != github:
            raise ValueError("Wrong PR repository/base")
        pages = json.loads(run(["gh", "api", "--paginate", "--slurp",
                              f"repos/{github}/commits/{state['candidate']}/check-runs?per_page=100"]).stdout)
        jobs = [job for page in pages for job in page["check_runs"]]
        for name in self.config["required_checks"]:
            matches = [j for j in jobs if j["name"] == name and j["head_sha"] == state["candidate"]
                       and j.get("app", {}).get("slug") == "github-actions"]
            latest = max(matches, key=lambda j: j["id"], default={})
            if latest.get("status") != "completed" or latest.get("conclusion") != "success":
                raise ValueError(f"Required non-skipped candidate check not green: {name}")
        return {"pr": pr["html_url"], "candidate": state["candidate"], "required": self.config["required_checks"]}

    def merge(self, ticket, hosted=None):
        state = self.state(ticket)
        self.approved(state)
        if not state.get("integration_branch") or self.remote(state["integration_branch"]) != state["candidate"]:
            raise ValueError("Candidate must first be published and tested")
        receipt = (hosted or self.hosted)(state)
        self.current(state)
        # No force/lease/admin. Git's remote fast-forward check rejects a competing
        # divergent base update, even if it happens after the above read.
        git(self.repo, "push", self.config["remote"], f"{state['candidate']}:refs/heads/{self.config['base']}")
        if self.remote(self.config["base"]) != state["candidate"]:
            raise ValueError("Remote moved after publication; inspect before declaring completion")
        state.update(stage="merged", hosted=receipt)
        save(self.path(ticket), state)
        return state


def main():
    os.umask(0o077)
    # The role is the subcommand itself, fixed by the installed wrapper before any
    # caller argument. No option selects a role, and abbreviations are off.
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--profile", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor", allow_abbrev=False)
    r = sub.add_parser("render", allow_abbrev=False); r.add_argument("--output", required=True)
    g = sub.add_parser("gate-lead", allow_abbrev=False)
    g.add_argument("--repo", required=True)
    g.add_argument("operation", choices=["register", "revise", "stage", "check", "publish", "merge", "show"])
    g.add_argument("ticket")
    g.add_argument("--spec")
    g = sub.add_parser("gate-review", allow_abbrev=False)
    g.add_argument("--repo", required=True)
    g.add_argument("operation", choices=["review", "show"])
    g.add_argument("ticket")
    g.add_argument("--session"); g.add_argument("--verdict", choices=["PASS", "REJECT"]); g.add_argument("--evidence")
    g.add_argument("--candidate"); g.add_argument("--spec-digest")
    args = parser.parse_args()
    try:
        p = profile(args.profile)
        if args.action == "doctor":
            print(json.dumps({"python": sys.version.split()[0], "platform": sys.platform,
                  "tools": {n: shutil.which(n) for n in ("git", "gh", "herdr", "claude", "opencode", "codex")},
                  "source_of_truth": p["source_of_truth"], "boundary": "runtime restrictions; same-user soft boundary"}, indent=2))
            return
        if args.action == "render":
            print(json.dumps({"rendered": render(p, args.output)}, indent=2)); return
        gate = Gate(p, args.repo)
        with gate.lock():
            if args.operation in ("register", "revise"):
                spec = load(args.spec)
                if spec["id"] != args.ticket: raise ValueError("Ticket/spec mismatch")
                result = gate.register(spec, revise=args.operation == "revise")
            elif args.operation == "review":
                result = gate.review(args.ticket, args.session, args.verdict, args.evidence, args.candidate, args.spec_digest)
            else:
                result = getattr(gate, "state" if args.operation == "show" else args.operation)(args.ticket)
        print(json.dumps(result, indent=2))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f"BLOCKED: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
