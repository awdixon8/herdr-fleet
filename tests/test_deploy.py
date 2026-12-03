import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deploy
import fleet
import support


class Deployment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fleet adapter ")
        self.home = Path(self.tmp.name)
        self.profile = support.opencode_profile()
        self.profile.update(workspace=str(self.home / "code"), worktree_root=str(self.home / "code/worktrees"),
                            state_root=str(self.home / "state"))
        self.original = support.make_home(self.home, self.profile)

    def tearDown(self): self.tmp.cleanup()

    def test_plan_no_writes_apply_idempotent_rollback_exact(self):
        planned = deploy.deploy(self.profile, self.home / "profile.json", self.home)
        self.assertEqual(planned["action"], "plan")
        self.assertTrue(all(p.read_bytes() == data for p, data in self.original.items()))
        installed = deploy.deploy(self.profile, self.home / "profile.json", self.home, apply=True)
        second = deploy.plan(self.profile, self.home / "profile.json", self.home)
        self.assertTrue(all(path.read_text() == text for path, text in second.items()), "adapter must be idempotent")
        settings = fleet.load(self.home / ".claude/fleet-lead.settings.json")
        self.assertEqual(settings["model"], "existing-model")
        self.assertIn("Read(**/secret)", settings["permissions"]["deny"])
        self.assertIn("*secret*", (self.home / ".config/opencode/agents/fleet-qwen.md").read_text())
        tester = (self.home / ".config/opencode/agents/fleet-test.md").read_text()
        self.assertIn("\nmodel: example/test-model\nvariant: medium\n", deploy.frontmatter(tester))
        self.assertIn('"*": deny', tester)
        # OpenCode matches an edit inside the worktree by its relative path.
        edit = tester.split("\n  edit:\n")[1].split("\n  bash:\n")[0]
        self.assertLess(edit.index('"*": deny'), edit.index('"tests/*": allow'))
        self.assertIn('"test/*": allow', edit)
        self.assertIn("separate", tester)
        deploy.rollback(installed["backup"])
        self.assertTrue(all(p.read_bytes() == data for p, data in self.original.items()))
        self.assertFalse((self.home / ".local/bin/fleet-gate-lead").exists())

    def test_rollback_refuses_unrelated_new_edits(self):
        installed = deploy.deploy(self.profile, self.home / "profile.json", self.home, apply=True)
        path = self.home / ".claude/agents/fleet-lead.md"
        path.write_text(path.read_text() + "new user work\n")
        with self.assertRaisesRegex(ValueError, "Changed since install"):
            deploy.rollback(installed["backup"])
        self.assertTrue(path.read_text().endswith("new user work\n"))

    def test_interrupted_apply_can_be_rolled_back(self):
        (self.home / ".local").mkdir()
        (self.home / ".local/bin").write_text("not a directory")
        with self.assertRaises(OSError):
            deploy.deploy(self.profile, self.home / "profile.json", self.home, apply=True)
        self.assertTrue(any(p.read_bytes() != data for p, data in self.original.items()), "fixture must fail part-way")
        backup, = (self.home / "state/install-backups").iterdir()
        deploy.rollback(backup)
        self.assertTrue(all(p.read_bytes() == data for p, data in self.original.items()))

    def test_unknown_writer_permission_layout_is_refused(self):
        path = self.home / ".config/opencode/agents/fleet-luna.md"
        path.write_text("---\nmodel: m\npermission:\n  bash:\n    '* push*': deny\n  read:\n    '*.env': deny\n  edit:\n    '*secret*': deny\n  task: deny\n---\nbody\n")
        with self.assertRaisesRegex(ValueError, "Unsupported writer frontmatter"):
            deploy.plan(self.profile, self.home / "profile.json", self.home)

    def test_writer_denies_land_inside_their_own_mappings(self):
        head = deploy.frontmatter(deploy.plan(self.profile, self.home / "profile.json", self.home)[self.home / ".config/opencode/agents/fleet-qwen.md"])
        edit, rest = head.split("\n  bash:\n")
        bash = rest.split("\n  task: deny\n")[0]
        self.assertIn(json.dumps(str(fleet.ROOT) + "/*") + ": deny", edit.split("\n  edit:\n")[1])
        self.assertIn('"*fleet-gate-*": deny', bash)
        self.assertNotIn("fleet-gate", rest.split("\n  task: deny\n")[1])

    def test_fresh_machine_gets_restrictive_starters_and_overlays(self):
        fresh = self.home / "fresh"
        overlays = self.home / "machine"
        overlays.mkdir()
        (overlays / "shared.md").write_text("MACHINE-SHARED-RULE\n")
        (overlays / "qwen.md").write_text("QWEN-ONLY-RULE\n")
        profile = copy.deepcopy(self.profile)
        profile["overlays"] = "machine"
        profile["roles"]["qwen"]["opencode_config"] = str(self.home / "missing-overlay.json")
        deploy.deploy(profile, self.home / "profile.json", fresh, apply=True)
        again = deploy.plan(profile, self.home / "profile.json", fresh)
        self.assertTrue(all(path.read_text() == text for path, text in again.items()), "fresh install must be idempotent")
        lead = fleet.load(fresh / ".claude/fleet-lead.settings.json")
        self.assertEqual(lead["permissions"]["defaultMode"], "dontAsk")
        self.assertEqual(len(lead["permissions"]["allow"]), 3, "starter grants only kit reads and its own gate")
        qwen = (fresh / ".config/opencode/agents/fleet-qwen.md").read_text()
        luna = (fresh / ".config/opencode/agents/fleet-luna.md").read_text()
        # OpenCode matches an edit by its path relative to the checkout: inside is whatever does not climb out.
        edit = qwen.split("\n  edit:\n")[1].split("\n  bash:\n")[0]
        self.assertLess(edit.index('"*": allow'), edit.index('"../*": deny'))
        self.assertIn('"/*": deny', edit)
        self.assertNotIn(str(self.home / "code/worktrees/qwen") + '/*": allow', edit, "an absolute allow never matches there")
        reach = qwen.split("\n  external_directory:\n")[1].split("\n  edit:\n")[0]
        self.assertTrue(reach.startswith('    "*": deny\n'), "nothing outside the worktrees and projects is reachable")
        self.assertIn(json.dumps(str(self.home / "code/worktrees/*")) + ": allow", reach)
        self.assertEqual(lead["permissions"]["disableBypassPermissionsMode"], "disable")
        self.assertIn("Read(//**/.env)", lead["permissions"]["deny"])
        self.assertIn("MACHINE-SHARED-RULE", qwen); self.assertIn("QWEN-ONLY-RULE", qwen)
        self.assertIn("MACHINE-SHARED-RULE", luna); self.assertNotIn("QWEN-ONLY-RULE", luna)
        self.assertNotIn("MACHINE-SHARED-RULE", (fleet.ROOT / "deploy.py").read_text())

    def test_only_implementers_may_fast_forward_and_the_grant_follows_every_deny(self):
        fresh = self.home / "fresh-ff"
        deploy.deploy(self.profile, self.home / "profile.json", fresh, apply=True)
        shell = lambda role: (fresh / f".config/opencode/agents/fleet-{role}.md").read_text().split("\n  bash:\n")[1].split("\n  task:")[0]
        for role in ("qwen", "luna"):
            rules = shell(role)
            grant = rules.index('"git merge --ff-only *": allow')
            self.assertGreater(grant, rules.rindex('"*git merge*": deny'), "later rules win, so the grant comes after the deny")
            self.assertGreater(grant, rules.rindex('"*fleet-role-launch*": deny'))
            for narrowed in ('"git merge --ff-only * -*": deny', '"git merge --ff-only *&*": deny', '"git merge --ff-only *;*": deny'):
                self.assertGreater(rules.index(narrowed), grant, "no extra option and no second command")
            self.assertEqual(rules.count("allow\n"), 2, "the shell default and the fast-forward, nothing else")
        self.assertNotIn("--ff-only", shell("test"))
        self.assertNotIn("--ff-only", (fresh / ".claude/fleet-lead.settings.json").read_text())

    def test_secret_read_denies_are_added_to_a_writer_inside_its_read_mapping(self):
        path = self.home / ".config/opencode/agents/fleet-luna.md"
        path.write_text("---\nmodel: m\npermission:\n  read:\n    \"*.env\": deny\n    \"*.env.example\": allow\n"
                        "  edit:\n    \"*credentials*\": deny\n  bash:\n    '* push*': deny\n  task: deny\n---\nbody\n")
        planned = deploy.plan(self.profile, self.home / "profile.json", self.home)
        read = deploy.frontmatter(planned[path]).split("\n  read:\n")[1].split("\n  edit:\n")[0]
        self.assertEqual(read.count('"*.env": deny'), 1, "a rule already there is not repeated")
        self.assertIn('"*credentials*": deny', read, "the same pattern under edit does not count for read")
        self.assertLess(read.index('"*.env.example": allow'), read.index('"*.env.*": deny'), "kit denies go last and win")
        created = deploy.frontmatter(planned[self.home / ".config/opencode/agents/fleet-qwen.md"])
        self.assertIn('\n  read:\n    "*.env": deny\n', created, "a writer without a read mapping gets one")

    def test_manager_is_installed_unconfined_and_keeps_its_own_settings(self):
        profile = copy.deepcopy(self.profile)
        profile["roles"]["manager"] = {"runtime": "claude"}
        path = self.home / "profile.json"
        settings = self.home / ".claude/fleet-manager.settings.json"
        planned = deploy.plan(profile, path, self.home)
        self.assertEqual(json.loads(planned[settings]), deploy.MANAGER_SETTINGS)
        agent = planned[self.home / ".claude/agents/fleet-manager.md"]
        self.assertIn("# Manager", agent); self.assertIn("check.py", agent)
        self.assertNotIn("permissionMode", agent); self.assertNotIn("Do not edit runtime policies", agent)
        settings.write_text('{"permissions": {"defaultMode": "default"}}\n')
        self.assertEqual(deploy.plan(profile, path, self.home)[settings], settings.read_text(), "the operator's file is kept")
        self.assertNotIn(settings, deploy.plan(self.profile, path, self.home), "the Codex manager doesn't write Claude settings")

    def test_codex_manager_launches_with_chatgpt_and_installed_instructions(self):
        path = self.home / "profile.json"
        fleet.save(path, self.profile)
        deploy.deploy(self.profile, path, self.home, apply=True)
        workspace = self.home / "code"
        workspace.mkdir()
        fake = self.home / "fakebin"
        fake.mkdir()
        codex = fake / "codex"
        codex.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "${OPENAI_API_KEY-unset}" "$@"\n')
        codex.chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", OPENAI_API_KEY="test-key")
        launch = [sys.executable, self.home / ".local/bin/fleet-role-launch", "manager"]
        start = subprocess.run(launch, env=env, capture_output=True, text=True, check=True).stdout.splitlines()
        instructions = self.home / ".config/fleet-kit/fleet-manager.md"
        self.assertEqual(start, [str(workspace.resolve()), "unset", "-c", 'model_provider="openai"',
                                 "-c", 'forced_login_method="chatgpt"', "-c",
                                 "developer_instructions=" + json.dumps(instructions.read_text(), ensure_ascii=False),
                                 "--model", "gpt-6.2-sol", "-c", 'model_reasoning_effort="medium"'])
        self.assertIn("# Manager", instructions.read_text())
        resumed = subprocess.run([*launch, "--session", "old-session"], env=env, capture_output=True,
                                 text=True, check=True).stdout.splitlines()
        self.assertEqual(resumed[2:], ["resume", *start[2:], "--", "old-session"])
        self.profile["roles"]["reviewer"]["runtime"] = "codex"
        with self.assertRaisesRegex(ValueError, "No install adapter for reviewer on codex"):
            deploy.plan(self.profile, path, self.home)

    def test_grouped_profile_launches_codex_workers_in_their_assigned_checkouts(self):
        raw = fleet.load(fleet.ROOT / "profiles/example.json")
        for key in ("workspace", "worktree_root", "state_root"):
            raw[key] = self.profile[key]
        path = self.home / "profile.json"
        fleet.save(path, raw)
        profile = fleet.profile(path)
        self.assertEqual([fleet.role_kind(profile, role) for role in ("qwen", "luna")],
                         ["implementer", "implementer"])
        deploy.deploy(profile, path, self.home, apply=True)
        fake = self.home / "fakebin"
        fake.mkdir()
        codex = fake / "codex"
        codex.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@"\n')
        codex.chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}")

        def launch(role, *args):
            return subprocess.run([sys.executable, self.home / ".local/bin/fleet-role-launch", role, *args],
                                  env=env, text=True, capture_output=True)

        for role, model, heading in (("test", "gpt-6.2-sol", "# Test engineer"),
                                     ("luna", "gpt-6-luna", "# Implementer")):
            with self.subTest(role=role):
                tree = Path(raw["worktree_root"]) / role / "repo"
                tree.mkdir(parents=True)
                self.assertIn("takes --cwd", launch(role).stderr)
                self.assertIn("repository checkout", launch(role, "--cwd", tree).stderr)
                (tree / ".git").write_text("gitdir: elsewhere\n")
                started = launch(role, "--cwd", tree, "--session", "existing")
                self.assertEqual(started.returncode, 0, started.stderr)
                args = started.stdout.splitlines()
                self.assertEqual(args[:2], [str(tree), "resume"])
                self.assertEqual(args[args.index("--model") + 1], model)
                self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")
                self.assertEqual(args[args.index("--ask-for-approval") + 1], "never")
                self.assertIn("sandbox_workspace_write.network_access=false", args)
                self.assertIn(heading, (self.home / f".config/fleet-kit/fleet-{role}.md").read_text())
                self.assertEqual(args[-2:], ["--", "existing"])
        self.assertIn("Assigned role worktree", launch("test", "--cwd", tree).stderr)
        raw["role_models"]["test"]["luna"] = raw["role_models"]["test"]["test"]
        fleet.save(path, raw)
        with self.assertRaisesRegex(ValueError, "Duplicate role name: luna"):
            fleet.profile(path)

    def test_opencode_model_change_preserves_existing_permissions(self):
        config = self.profile["roles"]["qwen"]
        config.update(model="local/another-model", effort="high")
        target = self.home / ".config/opencode/agents/fleet-qwen.md"
        head = deploy.frontmatter(deploy.plan(self.profile, self.home / "profile.json", self.home)[target])
        self.assertIn("\nmodel: local/another-model\nvariant: high\n", head)
        self.assertNotIn("example/model", head)
        self.assertIn("'*secret*': deny", head)

    def test_launcher_starts_claude_roles_with_their_own_settings_and_no_prompts(self):
        profile = copy.deepcopy(self.profile)
        profile["roles"]["manager"] = {"runtime": "claude"}
        path = self.home / "profile.json"; fleet.save(path, profile)
        deploy.deploy(profile, path, self.home, apply=True)
        (self.home / "code").mkdir()
        fake = self.home / "fakebin"; fake.mkdir()
        (fake / "claude").write_text("#!/bin/sh\necho \"$PWD\"; printf '%s\\n' \"$@\"; echo key=${ANTHROPIC_API_KEY-unset}\n")
        (fake / "claude").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", ANTHROPIC_API_KEY="secret")
        run = lambda *argv: subprocess.run([sys.executable, self.home / ".local/bin/fleet-role-launch", *argv],
                                           env=env, capture_output=True, text=True)
        lead = run("lead", "--session", "abc", "--verbose").stdout.splitlines()
        self.assertEqual(lead[0], str((self.home / "code").resolve()))
        self.assertEqual(lead[1:], ["--agent", "fleet-lead", "--settings", str(self.home / ".claude/fleet-lead.settings.json"),
                                    "--permission-mode", "dontAsk", "--model", "claude-sonnet-5-5", "--effort", "medium",
                                    "--resume", "abc", "--verbose", "key=unset"])
        reviewer = run("reviewer").stdout
        self.assertIn("fleet-review.settings.json", reviewer); self.assertIn("dontAsk", reviewer)
        manager = run("manager").stdout.splitlines()
        self.assertEqual(manager[1:], ["--agent", "fleet-manager", "--settings", str(self.home / ".claude/fleet-manager.settings.json"),
                                       "--permission-mode", "auto", "key=unset"])
        (self.home / ".claude/fleet-lead.settings.json").unlink()
        self.assertIn("settings file is missing", run("lead").stderr)

    def test_launcher_confines_role_worktree_and_requires_declared_client_config(self):
        profile = copy.deepcopy(self.profile)
        profile["roles"]["qwen"]["opencode_config"] = str(self.home / "missing-overlay.json")
        path = self.home / "profile.json"; fleet.save(path, profile)
        launcher = self.home / "launch.py"
        launcher.write_text(deploy.plan(profile, path, self.home)[self.home / ".local/bin/fleet-role-launch"])
        trees = self.home / "code/worktrees"
        for name in ("qwen/repo", "luna/repo", "luna/not-a-checkout"): (trees / name).mkdir(parents=True)
        for name in ("qwen/repo", "luna/repo"): (trees / name / ".git").write_text("gitdir: elsewhere\n")
        run = lambda *argv: fleet.run([sys.executable, launcher, *argv], check=False)
        self.assertIn("invalid choice", run("nobody", "--cwd", trees / "qwen/repo").stderr)
        self.assertIn("takes --cwd", run("luna").stderr)
        self.assertIn("takes --cwd", run("luna", "--cwd", trees / "luna/repo", "--model", "other").stderr)
        self.assertIn("Assigned role worktree", run("qwen", "--cwd", trees / "luna/repo").stderr)
        self.assertIn("required client configuration", run("qwen", "--cwd", trees / "qwen/repo").stderr)
        # Outside a checkout the client matches paths differently and absolute denies stop applying.
        self.assertIn("repository checkout", run("luna", "--cwd", trees / "luna/not-a-checkout").stderr)

    def test_opencode_role_gets_a_private_server_and_its_agent_from_configuration(self):
        path = self.home / "profile.json"; fleet.save(path, self.profile)
        launcher = self.home / "launch.py"
        launcher.write_text(deploy.plan(self.profile, path, self.home)[self.home / ".local/bin/fleet-role-launch"])
        tree = self.home / "code/worktrees/luna/repo"; tree.mkdir(parents=True); (tree / ".git").write_text("gitdir: x\n")
        fake = self.home / "fakebin"; fake.mkdir()
        (fake / "opencode").write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"; echo \"content=$OPENCODE_CONFIG_CONTENT\"\n")
        (fake / "opencode").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", OPENCODE_CONFIG_CONTENT='{"default_agent": "build"}')
        out = subprocess.run([sys.executable, launcher, "luna", "--cwd", tree, "--session", "ses_1"], env=env,
                             capture_output=True, text=True).stdout.splitlines()
        # A shared server would ignore the role's configuration; the caller's own configuration never carries over.
        self.assertEqual(out, ["--standalone", "--session", "ses_1", 'content={"default_agent": "fleet-luna"}'])

    def test_no_project_or_machine_text_in_portable_sources(self):
        for name in ("deploy.py", "fleet.py", "boundary.py", "check.py", "POLICY.md", "BOUNDARIES.md", "README.md", "docs/GATE-USAGE.md",
                     "roles/lead.md", "roles/reviewer.md", "roles/test.md", "roles/implementer.md", "roles/manager.md"):
            text = (fleet.ROOT / name).read_text()
            for word in ("Luna", "Qwen", "qwen", "luna", *support.machine_words()):
                self.assertNotIn(word, text, f"{word} in {name}")


if __name__ == "__main__": unittest.main()
