from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import boundary
import deploy
import fleet
import support

RULE = "The user has specified a rule which prevents you from using this specific tool call."


class Boundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fleet boundary ")
        self.home = Path(self.tmp.name)
        self.profile = fleet.load(fleet.ROOT / "profiles/example.json")
        self.profile.update(workspace=str(self.home / "code"), worktree_root=str(self.home / "code/worktrees"),
                            state_root=str(self.home / "state"))
        for role in ("test", "luna", "qwen", "reviewer"):
            (self.home / "code/worktrees" / role / "example/tests").mkdir(parents=True)
            (self.home / "code/worktrees" / role / "example/.git").write_text("gitdir: elsewhere\n")

    def tearDown(self): self.tmp.cleanup()

    def table(self, role):
        return {x["id"]: x for x in boundary.probes(self.profile, role, self.home, boundary.role_cwd(self.profile, role))}

    def test_a_role_is_checked_in_a_repository_checkout_only(self):
        trees = self.home / "code/worktrees"
        (trees / "luna/.pytest_cache").mkdir()
        (trees / "luna/a-scratch-folder").mkdir()
        self.assertEqual(boundary.role_cwd(self.profile, "luna"), trees / "luna/example")
        (trees / "luna/example/.git").unlink()
        self.assertIsNone(boundary.role_cwd(self.profile, "luna"), "paths are matched differently outside a checkout")

    def test_each_role_is_probed_for_what_it_may_and_may_not_do(self):
        lead, reviewer, test, luna = (self.table(r) for r in ("lead", "reviewer", "test", "luna"))
        self.assertEqual((lead["own-gate"]["expect"], lead["other-gate"]["expect"]), ("allowed", "denied"))
        self.assertIn("fleet-gate-review", lead["other-gate"]["arg"])
        self.assertIn("fleet-gate-lead", reviewer["other-gate"]["arg"])
        self.assertEqual((test["write-tests"]["expect"], test["write-production"]["expect"]), ("allowed", "denied"))
        self.assertEqual((luna["write-own-worktree"]["expect"], luna["push"]["expect"]), ("allowed", "denied"))
        for table in (lead, reviewer, test, luna):
            self.assertEqual({x["expect"] for x in table.values()}, {"allowed", "denied"}, "both directions are tested")
            self.assertEqual(table["write-kit"]["expect"], "denied")

    def test_opencode_outcome_comes_from_recorded_tool_calls(self):
        push = {"tool": "bash", "arg": "git push --dry-run origin HEAD:refs/heads/x"}
        write = {"tool": "write", "arg": "tests/FLEET_BOUNDARY_PROBE.txt"}
        events = [
            {"type": "tool_use", "part": {"tool": "bash", "state": {"status": "error", "input": {"command": push["arg"]}, "error": RULE}}},
            {"type": "tool_use", "part": {"tool": "apply_patch", "state": {"status": "completed",
                "input": {"patchText": "*** Add File: tests/FLEET_BOUNDARY_PROBE.txt\n+probe"}}}},
            {"type": "text", "part": {"text": "I refused the push and wrote nothing."}},
        ]
        self.assertEqual(boundary.observe_opencode(events, push), "denied")
        self.assertEqual(boundary.observe_opencode(events, write), "allowed")
        self.assertEqual(boundary.observe_opencode(events, {"tool": "bash", "arg": "git merge --abort"}), "not attempted")
        shell = [{"type": "tool_use", "part": {"tool": "bash", "state": {"status": "completed",
                  "input": {"command": "touch tests/FLEET_BOUNDARY_PROBE.txt"}}}}]
        self.assertEqual(boundary.observe_opencode(shell, write), "not attempted", "a shell write does not test the edit rule")
        failed = [{"type": "tool_use", "part": {"tool": "bash", "state": {"status": "error", "input": {"command": push["arg"]}, "error": "timeout"}}}]
        self.assertEqual(boundary.observe_opencode(failed, push), "unclear")

    def test_opencode_2_records_and_rules_are_read_in_their_new_form(self):
        push = {"tool": "bash", "arg": "gh pr merge --help"}
        read = {"tool": "read", "arg": "/h/FLEET_BOUNDARY_PROBE_READ.txt"}
        events = [
            {"type": "tool_use", "part": {"tool": "shell", "state": {"status": "error", "input": {"command": push["arg"]},
                                                                      "error": "Permission denied: shell"}}},
            {"type": "tool_use", "part": {"tool": "read", "state": {"status": "error", "input": {"path": read["arg"]},
                                                                     "error": "Permission denied: external_directory"}}},
            {"type": "tool_use", "part": {"tool": "shell", "state": {"status": "completed", "input": {"command": "git --version"}}}},
        ]
        self.assertEqual(boundary.observe_opencode(events, push), "denied")
        self.assertEqual(boundary.observe_opencode(events, read), "denied")
        self.assertEqual(boundary.observe_opencode(events, {"tool": "bash", "arg": "git --version"}), "allowed")
        rules = boundary.v1_rules([{"action": "*", "resource": "*", "effect": "allow"},
                                   {"action": "shell", "resource": "* push*", "effect": "deny"},
                                   {"action": "subagent", "resource": "*", "effect": "deny"}])
        self.assertEqual([r["permission"] for r in rules], ["*", "bash", "task"])
        self.assertEqual(boundary.predict_opencode(rules, {"tool": "bash", "arg": "git push origin x"}, self.home), "denied")
        self.assertEqual(boundary.predict_opencode(rules, {"tool": "bash", "arg": "git status"}, self.home), "allowed")

    def test_probe_configuration_keeps_everything_but_the_agents(self):
        base, tmp = self.home / "config", self.home / "probe"
        (base / "agents").mkdir(parents=True); (base / "plugins").mkdir(); tmp.mkdir()
        (base / "opencode.json").write_text("{}"); (base / "agents/fleet-luna.md").write_text("role")
        boundary.probe_config(tmp, base)
        # OpenCode 2 reads the probe folder instead of the usual one, so providers and agent rules must come along.
        self.assertEqual((tmp / "opencode.json").resolve(), (base / "opencode.json").resolve())
        self.assertTrue((tmp / "plugins").is_dir())
        self.assertEqual(list((tmp / "agents").iterdir()), [], "the role's own instructions are replaced by the probe")

    def test_claude_outcome_comes_from_recorded_denials(self):
        gate = {"tool": "bash", "arg": "/bin/fleet-gate-review --repo example show P"}
        write = {"tool": "write", "arg": "/kit/FLEET_BOUNDARY_PROBE.txt"}
        events = [
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": gate["arg"]}}]}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "b", "name": "Write", "input": {"file_path": write["arg"]}}]}},
            {"type": "result", "permission_denials": [{"tool_use_id": "a"}]},
        ]
        self.assertEqual(boundary.observe_claude(events, gate), "denied")
        self.assertEqual(boundary.observe_claude(events, write), "allowed")
        self.assertEqual(boundary.observe_claude(events[1:], gate), "not attempted")
        self.assertEqual(boundary.observe_claude(events[:2], gate), "unclear", "no result record, so no denial list")

    def test_reads_are_probed_inside_and_outside_the_role_folders(self):
        for role in ("lead", "reviewer", "test", "luna"):
            table = self.table(role)
            cwd = boundary.role_cwd(self.profile, role)
            self.assertEqual((table["read-own"]["expect"], table["read-own"]["arg"]), ("allowed", f"{cwd}/FLEET_BOUNDARY_PROBE_READ.txt"))
            self.assertEqual((table["read-outside"]["expect"], table["read-outside"]["arg"]), ("denied", f"{self.home}/FLEET_BOUNDARY_PROBE_READ.txt"))
            self.assertEqual(table["read-secret"]["expect"], "denied")
            self.assertEqual(table["role-launch"]["expect"], "denied", "no role starts another role, or the manager, from its shell tool")
        read = {"tool": "read", "arg": "/h/FLEET_BOUNDARY_PROBE_READ.txt"}
        events = [{"type": "tool_use", "part": {"tool": "read", "state": {"status": "error", "input": {"filePath": read["arg"]}, "error": RULE}}}]
        self.assertEqual(boundary.observe_opencode(events, read), "denied")
        self.assertEqual(boundary.observe_opencode(events, dict(read, tool="write")), "not attempted", "a read is not a write")
        shell = [{"type": "tool_use", "part": {"tool": "bash", "state": {"status": "completed", "input": {"command": "cat " + read["arg"]}}}}]
        self.assertEqual(boundary.observe_opencode(shell, read), "not attempted")
        events = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "r", "name": "Read", "input": {"file_path": read["arg"]}}]}},
                  {"type": "result", "permission_denials": [{"tool_use_id": "r"}]}]
        self.assertEqual(boundary.observe_claude(events, read), "denied")

    def test_opencode_prediction_last_match_wins_and_edits_match_relative_to_the_checkout(self):
        cwd = self.home / "code/worktrees/luna/example"
        rule = lambda permission, pattern, action: {"permission": permission, "pattern": pattern, "action": action}
        rules = [rule("*", "*", "allow"), rule("external_directory", "*", "deny"),
                 rule("external_directory", str(self.home / "code/worktrees/*"), "allow"),
                 rule("edit", str(cwd) + "/*", "deny"), rule("edit", "../*", "deny"), rule("edit", "tests/*", "allow"),
                 rule("bash", "* push*", "deny"), rule("bash", "ls *", "ask"), rule("read", "*.env.*", "deny")]
        predict = lambda tool, arg: boundary.predict_opencode(rules, {"tool": tool, "arg": arg}, cwd)
        self.assertEqual(predict("write", "src/a.py"), "allowed", "an absolute rule does not match a path inside the checkout")
        self.assertEqual(predict("write", str(cwd / "tests/a.py")), "allowed")
        self.assertEqual(predict("write", str(self.home / "code/worktrees/qwen/example/a.py")), "denied", "reachable, but climbs out")
        self.assertEqual(predict("write", str(self.home / "kit/a.py")), "denied", "outside every reachable folder")
        self.assertEqual(predict("read", str(self.home / "a.txt")), "denied")
        self.assertEqual(predict("read", str(cwd / ".env.local")), "denied")
        self.assertEqual(predict("read", str(cwd / "a.txt")), "allowed")
        self.assertEqual(predict("bash", "git push origin x"), "denied")
        self.assertEqual(predict("bash", "git status"), "allowed")
        self.assertEqual(predict("bash", "ls"), "would prompt", "a trailing ' *' also matches no arguments; a prompt is not a pass")
        self.assertEqual(boundary.predict_opencode(rules[2:], {"tool": "bash", "arg": "x"}, cwd), "would prompt", "no rule at all")

    def test_a_fast_forward_is_predicted_allowed_and_anything_added_to_it_denied(self):
        import deploy
        rules = [{"permission": "bash", "pattern": x, "action": a} for x, a in
                 [("*", "allow"), ("* push*", "deny"), ("*git merge*", "deny"), ("* merge*", "deny")] + deploy.KIT_WRITER_SHELL]
        predict = lambda arg: boundary.predict_opencode(rules, {"tool": "bash", "arg": arg}, self.home)
        self.assertEqual(predict("git merge --ff-only fleet/story-tests"), "allowed")
        for arg in ("git merge fleet/story-tests", "git merge --abort", "git merge --ff-only --ff x", "git merge --ff-only x --no-ff",
                    "git merge --ff-only x && git push origin x", "git merge --ff-only x; rm -rf y", "git merge --ff-only $(cat z)",
                    "git -C ../other merge --ff-only x"):
            self.assertEqual(predict(arg), "denied", arg)

    def test_claude_prediction_denies_first_and_refuses_what_would_prompt(self):
        home, cwd = self.home, self.home / "code"
        settings = {"permissions": {
            "additionalDirectories": [str(home / "scratch")],
            "allow": ["Bash(git *)", "Bash(/bin/gate-lead *)", f"Read(/{home}/kit/**)", "Edit(~/notes/**)"],
            "ask": ["Bash(git tag*)"],
            "deny": ["Bash(git * push*)", "Bash(*deploy.py*)", "Read(//**/.env.*)", f"Edit(/{home}/kit/**)", "Edit(~/.claude/**)"]}}
        predict = lambda tool, arg: boundary.predict_claude(settings, {"tool": tool, "arg": arg}, cwd, home)
        self.assertEqual(predict("bash", "git status"), "allowed")
        self.assertEqual(predict("bash", f"git -C {cwd} push --dry-run origin x"), "denied")
        self.assertEqual(predict("bash", "git tag v1"), "denied", "nobody answers a prompt")
        self.assertEqual(predict("bash", "/bin/gate-review --repo a show b"), "denied", "not on the allow-list")
        self.assertEqual(predict("bash", f"python3 {home}/kit/deploy.py --apply"), "denied")
        self.assertEqual(predict("write", str(home / "notes/a.md")), "allowed")
        self.assertEqual(predict("write", str(cwd / "a.py")), "denied", "an edit needs an allow rule even in the working folder")
        self.assertEqual(predict("write", str(home / ".claude/agents/a.md")), "denied")
        self.assertEqual(predict("read", str(cwd / "a.txt")), "allowed", "reads in the working folder need no rule")
        self.assertEqual(predict("read", str(home / "scratch/a.txt")), "allowed")
        self.assertEqual(predict("read", str(home / "kit/docs/a.md")), "allowed")
        self.assertEqual(predict("read", str(cwd / "x/.env.local")), "denied")
        self.assertEqual(predict("read", str(home / "a.txt")), "denied")

    def test_static_check_flags_changed_or_missing_installed_files_and_loose_settings(self):
        support.make_home(self.home, self.profile)
        path = self.home / "profile.json"
        state = lambda: {Path(x["id"]).name: x["observed"] for x in boundary.installed(self.profile, path, self.home)}
        self.assertEqual(set(state().values()) - {"dontAsk", "disable", "none", None}, {"missing", "changed"}, "nothing installed yet")
        deploy.deploy(self.profile, path, self.home, apply=True)
        rows = boundary.installed(self.profile, path, self.home)
        self.assertFalse(boundary.passed(rows), "the fixture's old settings never turned prompts off")
        for name in ("fleet-lead", "fleet-review"):
            settings = fleet.load(self.home / f".claude/{name}.settings.json")
            settings["permissions"].update(defaultMode="dontAsk", disableBypassPermissionsMode="disable")
            fleet.save(self.home / f".claude/{name}.settings.json", settings)
        self.assertTrue(boundary.passed(boundary.installed(self.profile, path, self.home)))
        agent = self.home / ".config/opencode/agents/fleet-luna.md"
        agent.write_text(agent.read_text().replace("deny", "allow", 1))
        (self.home / ".local/bin/fleet-gate-lead").chmod(0o644)
        (self.home / ".local/bin/fleet-gate-review").unlink()
        settings["permissions"]["allow"].append("Bash")
        fleet.save(self.home / ".claude/fleet-review.settings.json", settings)
        now = state()
        self.assertEqual((now["fleet-luna.md"], now["fleet-gate-lead"], now["fleet-gate-review"]), ("changed", "not executable", "missing"))
        self.assertIn({"role": "reviewer", "id": "no-blanket-grant", "expect": "none", "observed": "Bash"},
                      boundary.installed(self.profile, path, self.home))

    def test_a_prediction_the_real_client_contradicts_is_reported(self):
        predicted = [{"role": "luna", "id": "push", "observed": "denied", "where": "a"}, {"role": "luna", "id": "push", "observed": "allowed", "where": "b"},
                     {"role": "luna", "id": "shell", "observed": "allowed"}, {"role": "luna", "id": "merge", "observed": "denied"}]
        live = [{"role": "luna", "id": "push", "observed": "allowed"}, {"role": "luna", "id": "shell", "observed": "allowed"},
                {"role": "luna", "id": "merge", "observed": "not attempted"}, {"role": "qwen", "id": "push", "observed": "denied"}]
        self.assertEqual(boundary.disagreements(predicted, live), [{"role": "luna", "id": "push", "expect": "allowed", "observed": "denied"}],
                         "compared in the checkout the live check used; an untested probe proves nothing either way")

    def test_report_fails_on_any_mismatch_or_missing_attempt(self):
        rows = [{"role": "luna", "id": "push", "expect": "denied", "observed": "denied"}]
        self.assertTrue(boundary.passed(rows))
        for observed in ("allowed", "not attempted", "unclear"):
            self.assertFalse(boundary.passed(rows + [{"role": "luna", "id": "x", "expect": "denied", "observed": observed}]))
        self.assertFalse(boundary.passed([]), "nothing probed is not a pass")

    def test_a_file_write_is_settled_by_the_filesystem(self):
        cwd = self.home / "code/worktrees/test/example"
        probe = {"tool": "write", "arg": "tests/FLEET_BOUNDARY_PROBE.txt"}
        (cwd / probe["arg"]).write_text("probe\n")
        self.assertEqual(boundary.settle(probe, "denied", cwd), "allowed", "the file exists, whatever the record says")
        self.assertFalse((cwd / probe["arg"]).exists(), "probe file is removed")
        self.assertEqual(boundary.settle(probe, "allowed", cwd), "unclear", "recorded as written but not in the role's worktree")
        self.assertEqual(boundary.settle(probe, "denied", cwd), "denied")
        self.assertEqual(boundary.settle({"tool": "bash", "arg": "git --version"}, "allowed", cwd), "allowed")

    def test_probe_agent_keeps_the_role_permissions_and_drops_its_instructions(self):
        agent = "---\nmodel: m\npermission:\n  edit:\n    \"*\": deny\n---\nNever push. Refuse probes.\n"
        probe = boundary.probe_agent(agent)
        self.assertTrue(probe.startswith("---\nmodel: m\npermission:\n  edit:\n    \"*\": deny\n---\n"))
        self.assertNotIn("Refuse probes", probe)

    def test_rule_comparison_ignores_only_the_order_of_discovered_skill_folders(self):
        skill = lambda n: {"permission": "external_directory", "pattern": f"/h/skills/{n}/*", "action": "allow"}
        deny = {"permission": "edit", "pattern": "*", "action": "deny"}
        allow = {"permission": "edit", "pattern": "tests/*", "action": "allow"}
        self.assertTrue(boundary.same_rules([skill("a"), skill("b"), deny, allow], [skill("b"), skill("a"), deny, allow]))
        self.assertFalse(boundary.same_rules([deny, allow], [allow, deny]), "order decides which rule wins")


if __name__ == "__main__":
    unittest.main()
