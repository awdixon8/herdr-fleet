import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deploy
import fleet
import support


class Workflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fleet trial with spaces ")
        self.root = Path(self.tmp.name)
        self.repo, self.remote = self.root / "repo", self.root / "remote.git"
        fleet.run(["git", "init", "--bare", self.remote])
        fleet.run(["git", "init", "-b", "main", self.repo])
        # Per-command test identity, never modifying user's global/local Git config.
        self.env = {k: os.environ.get(k) for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")}
        os.environ.update(GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                          GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid")
        self.write("total.py", "def total(values):\n    return None if not values else sum(values)\n")
        self.write("config/limits.py", "LIMITS = {'daily': 3, 'weekly': 9, 'monthly': 27}\nOWNER = 'unrelated out-of-scope module'\n")
        self.commit("baseline")
        self.base = fleet.git(self.repo, "rev-parse", "HEAD")
        fleet.git(self.repo, "remote", "add", "origin", str(self.remote))
        fleet.git(self.repo, "push", "origin", "HEAD:main")
        fleet.git(self.repo, "checkout", "-b", "fleet/story")
        self.write("tests/check.py", "import sys\nsys.path.insert(0, '.')\nfrom total import total\nassert total([]) == 0, 'empty total must be zero'\nassert total([2, 3]) == 5\n")
        self.commit("independent tests first")
        self.tests = fleet.git(self.repo, "rev-parse", "HEAD")
        self.write("total.py", "def total(values):\n    return sum(values)\n")
        self.commit("implementation")
        self.head = fleet.git(self.repo, "rev-parse", "HEAD")
        fleet.git(self.repo, "push", "origin", "HEAD:refs/heads/fleet/story")
        self.profile = {"schema": 1, "source_of_truth": "files", "workspace": str(self.root),
                        "worktree_root": str(self.root / "trees"), "state_root": str(self.root / "state"),
                        "roles": {}, "repositories": {"demo": {"path": str(self.repo), "remote": "origin", "base": "main",
                        "github": "fixture/demo", "required_checks": ["test"]}}}
        self.gate = fleet.Gate(self.profile, "demo")
        self.spec = {"id": "STORY-1", "approved": True, "approval_evidence": "user: empty total",
                     "outcome": "customer sees zero", "implementer_session": "impl-session",
                     "base": self.base, "head": self.head, "head_branch": "fleet/story", "pr": 1,
                     "scope": ["total.py", "tests/check.py"], "checks": [[sys.executable, "-B", "tests/check.py"]],
                     "test_contract": {"session": "test-session", "commit": self.tests, "paths": ["tests/check.py"],
                     "red_command": [sys.executable, "-B", "tests/check.py"], "red_expected": "empty total must be zero"}}

    def tearDown(self):
        self.tmp.cleanup()
        for key, value in self.env.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value

    def write(self, path, content):
        target = self.repo / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(content)

    def commit(self, message):
        fleet.git(self.repo, "add", "--", ".")
        fleet.git(self.repo, "commit", "-m", message)

    def review(self, verdict, evidence, session="review-session", gate=None):
        """The reviewer reads the staged identity (show), inspects it, then records."""
        gate = gate or self.gate
        shown = gate.state("STORY-1")
        return gate.review("STORY-1", session, verdict, evidence,
                           candidate=shown["candidate"], spec_digest=shown["spec_digest"])

    def ready(self):
        self.gate.register(copy.deepcopy(self.spec))
        self.gate.stage("STORY-1")
        result = self.gate.check("STORY-1")
        self.assertTrue(result["checks"]["passed"])
        self.review("PASS", "independent assertions checked")
        return self.gate.publish("STORY-1")

    def test_actual_red_green_review_merge_and_customer_demo(self):
        s = self.ready()
        self.assertNotEqual(s["candidate"], self.head)
        self.assertEqual(self.gate.state("STORY-1")["spec"]["red_observed"]["exit"], 1)
        merged = self.gate.merge("STORY-1", hosted=lambda state: {"fixture_ci": "success", "candidate": state["candidate"]})
        self.assertEqual(merged["stage"], "merged")
        self.assertEqual(self.gate.remote("main"), s["candidate"])
        with self.gate.worktree(s["candidate"]) as wt:
            demo = fleet.run([sys.executable, "-B", "-c", "from total import total; print('Your total:', total([]))"], wt)
            self.assertEqual(demo.stdout.strip(), "Your total: 0")

    def test_reject_then_corrected_review_and_resume_from_disk(self):
        self.ready()
        self.review("REJECT", "request independent edge-case evidence")
        with self.assertRaisesRegex(ValueError, "PASS missing"):
            self.gate.merge("STORY-1", hosted=lambda _: {})
        # Simulate client interruption: state survives in a new gate instance.
        resumed = fleet.Gate(self.profile, "demo")
        self.assertEqual(resumed.state("STORY-1")["stage"], "rejected")
        self.review("PASS", "focused evidence resolves finding; same bytes", gate=resumed)
        self.assertEqual(resumed.merge("STORY-1", hosted=lambda _: {})["stage"], "merged")

    def test_test_author_must_differ_and_implementation_cannot_weaken_tests(self):
        bad = copy.deepcopy(self.spec)
        bad["test_contract"]["session"] = "impl-session"
        with self.assertRaisesRegex(ValueError, "Separate test-author"):
            self.gate.register(bad)
        self.write("tests/check.py", "print('always green')\n")
        self.commit("bad test weakening")
        bad = copy.deepcopy(self.spec); bad["head"] = fleet.git(self.repo, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "changed acceptance"):
            self.gate.register(bad)

    def test_reviewer_cannot_be_either_author(self):
        self.gate.register(copy.deepcopy(self.spec)); self.gate.stage("STORY-1"); self.gate.check("STORY-1")
        for session in ("test-session", "impl-session"):
            with self.assertRaisesRegex(ValueError, "Independent reviewer"):
                self.review("PASS", "claim", session=session)

    def test_stale_head_and_modified_spec_block(self):
        self.ready()
        self.write("extra.txt", "changed head")
        self.commit("new change")
        fleet.git(self.repo, "push", "origin", "HEAD:refs/heads/fleet/story")
        with self.assertRaisesRegex(ValueError, "Remote base/head changed"):
            self.gate.merge("STORY-1", hosted=lambda _: {})
        s = fleet.load(self.gate.path("STORY-1")); s["spec"]["checks"] = [["true"]]
        fleet.save(self.gate.path("STORY-1"), s)
        with self.assertRaisesRegex(ValueError, "specification changed"):
            self.gate.state("STORY-1")

    def test_concurrent_main_update_rejected_by_git_at_final_push(self):
        candidate = self.ready()["candidate"]
        original = self.gate.current
        calls = 0
        def race(state):
            nonlocal calls
            original(state)
            calls += 1
            if calls == 2:
                # Change remote after final API/ref validation but before candidate push.
                tree = fleet.git(self.repo, "rev-parse", self.base + "^{tree}")
                other = fleet.git(self.repo, "commit-tree", tree, "-p", self.base, "-m", "competing approved merge")
                fleet.git(self.repo, "push", "origin", f"{other}:refs/heads/main")
        self.gate.current = race
        with self.assertRaisesRegex(ValueError, "Command failed"):
            self.gate.merge("STORY-1", hosted=lambda _: {})
        self.assertNotEqual(self.gate.remote("main"), candidate)

    def test_failed_checks_and_scope_are_not_accepted(self):
        bad = copy.deepcopy(self.spec); bad["scope"] = ["tests/check.py"]
        with self.assertRaisesRegex(ValueError, "outside approved scope"):
            self.gate.register(bad)
        spec = copy.deepcopy(self.spec); spec["checks"].append([sys.executable, "-c", "raise SystemExit(7)"])
        self.gate.register(spec); self.gate.stage("STORY-1")
        s = self.gate.check("STORY-1")
        self.assertFalse(s["checks"]["passed"])
        with self.assertRaisesRegex(ValueError, "Passing candidate checks"):
            self.review("PASS", "cannot approve red")

    def test_role_permission_denial_and_escalation_without_mutation(self):
        path = self.root / "profile.json"; fleet.save(path, self.profile)
        before = path.read_bytes()
        for role, operation in (("gate-review", "merge"), ("gate-review", "stage"), ("gate-lead", "review")):
            result = fleet.run([sys.executable, fleet.ROOT / "fleet.py", "--profile", path,
                               role, "--repo", "demo", operation, "STORY-1"], check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid choice", result.stderr)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.gate.path("STORY-1").exists())

    def test_lock_refuses_second_execution(self):
        with self.gate.lock():
            with self.assertRaisesRegex(ValueError, "already active"):
                with self.gate.lock(): pass

    def test_explicit_inherited_exception_preserves_honest_chronology(self):
        spec = copy.deepcopy(self.spec)
        del spec["test_contract"]
        spec["test_exception"] = {"kind": "inherited-candidate", "approved_by": "user rollout",
                                  "reason": "Existing dirty candidate written before separate tester rollout"}
        result = self.gate.register(spec)
        self.assertNotIn("red_observed", result["spec"])

    def test_characterization_exception_admits_only_test_files_with_evidence(self):
        spec = copy.deepcopy(self.spec)
        del spec["test_contract"]
        spec["test_exception"] = {"kind": "characterization", "approved_by": "user", "reason": "Pins behavior that already exists",
                                  "evidence": "mutants.md: three broken versions, all caught"}
        with self.assertRaisesRegex(ValueError, "outside test folders: total.py"):
            self.gate.register(copy.deepcopy(spec))  # The story head also changes production code.
        spec["head"] = self.tests
        fleet.git(self.repo, "push", "origin", f"{self.tests}:refs/heads/fleet/story-tests")
        spec["head_branch"] = "fleet/story-tests"
        without = copy.deepcopy(spec)
        del without["test_exception"]["evidence"]
        with self.assertRaisesRegex(ValueError, "evidence of the broken versions"):
            self.gate.register(without)
        self.assertFalse(self.gate.path("STORY-1").exists())
        result = self.gate.register(spec)
        self.assertEqual(result["stage"], "registered")
        self.assertNotIn("red_observed", result["spec"], "no RED was observed and none is claimed")

    def test_revision_preserves_history_and_invalidates_verdict(self):
        self.ready()
        revised = self.gate.register(copy.deepcopy(self.spec), revise=True)
        self.assertIsNone(revised["review"])
        self.assertIsNone(revised["checks"])
        self.assertEqual(len(list((self.gate.root / "history").glob("*.json"))), 1)

    def test_github_boundary_rejects_skips_wrong_revision_and_stale_pr(self):
        state = self.ready()
        pr = {"state": "open", "head": {"sha": self.head, "repo": {"full_name": "fixture/demo"}},
              "base": {"sha": self.base, "ref": "main"}, "html_url": "https://example.invalid/pull/1"}
        job = {"id": 1, "name": "test", "head_sha": state["candidate"], "status": "completed",
               "conclusion": "success", "app": {"slug": "github-actions"}}
        def response(p, jobs):
            def fake(argv, **kwargs):
                payload = [{"check_runs": jobs}] if "--paginate" in argv else p
                return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")
            return fake
        with patch.object(fleet, "run", side_effect=response(pr, [job])):
            self.assertEqual(self.gate.hosted(state)["candidate"], state["candidate"])
        for change in ({"conclusion": "skipped"}, {"conclusion": "neutral"}, {"head_sha": self.head},
                       {"status": "in_progress"}, {"app": {"slug": "untrusted"}}):
            with patch.object(fleet, "run", side_effect=response(pr, [job | change])):
                with self.assertRaisesRegex(ValueError, "not green"):
                    self.gate.hosted(state)
        # A newer failed rerun supersedes old success.
        with patch.object(fleet, "run", side_effect=response(pr, [job, job | {"id": 2, "conclusion": "failure"}])):
            with self.assertRaisesRegex(ValueError, "not green"):
                self.gate.hosted(state)
        with patch.object(fleet, "run", side_effect=response(pr | {"head": {"sha": self.base}}, [job])):
            with self.assertRaisesRegex(ValueError, "identity/state changed"):
                self.gate.hosted(state)
        # The host never updates a PR's recorded base commit; an old one is not a changed PR.
        with patch.object(fleet, "run", side_effect=response(pr | {"base": {"sha": self.tests, "ref": "main"}}, [job])):
            self.assertEqual(self.gate.hosted(state)["candidate"], state["candidate"])
        with patch.object(fleet, "run", side_effect=response(pr | {"base": {"sha": self.base, "ref": "other"}}, [job])):
            with self.assertRaisesRegex(ValueError, "Wrong PR repository/base"):
                self.gate.hosted(state)

    def test_a_story_survives_the_default_branch_moving_without_rebuilding_its_tests(self):
        fleet.git(self.repo, "checkout", "main")
        self.write("notes.txt", "another story merged first\n")
        self.commit("unrelated merge")
        moved = fleet.git(self.repo, "rev-parse", "HEAD")
        fleet.git(self.repo, "push", "origin", "HEAD:main")
        spec = copy.deepcopy(self.spec)
        with self.assertRaisesRegex(ValueError, "Remote base/head changed"):
            self.gate.register(copy.deepcopy(spec)); self.gate.stage("STORY-1")
        spec["base"] = moved  # Same head, same tests-only checkpoint, same PR.
        state = self.gate.register(spec, revise=True)
        self.assertEqual(state["spec"]["red_observed"]["expected"], "empty total must be zero")
        staged = self.gate.stage("STORY-1")
        self.assertIn("notes.txt", fleet.git(self.repo, "ls-tree", "--name-only", staged["candidate"]))
        self.assertTrue(self.gate.check("STORY-1")["checks"]["passed"])

    def test_a_test_checkpoint_outside_the_candidate_or_with_other_changes_is_refused(self):
        fleet.git(self.repo, "checkout", "-b", "fleet/elsewhere", self.base)
        self.write("tests/check.py", "assert False, 'empty total must be zero'\n")
        self.commit("tests that are not part of the story head")
        spec = copy.deepcopy(self.spec)
        spec["test_contract"]["commit"] = fleet.git(self.repo, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "changed acceptance test identity"):
            self.gate.register(spec)
        spec = copy.deepcopy(self.spec)
        spec["test_contract"]["commit"] = self.head  # Includes the implementation.
        with self.assertRaisesRegex(ValueError, "outside acceptance files"):
            self.gate.register(spec)

    # --- Review FLEET-PORTABLE-V1 blocking findings B1-B3 ---

    def wrappers(self):
        home = self.root / "home"
        p = dict(self.profile, roles=fleet.load(fleet.ROOT / "profiles/example.json")["roles"])
        path = self.root / "profile.json"; fleet.save(path, p)
        support.make_home(home, p)
        result = {}
        for target, text in deploy.plan(fleet.profile(path), path, home).items():
            if target.name.startswith("fleet-gate-"):
                result[target.name] = self.root / target.name
                result[target.name].write_text(text)
        return result

    def test_b1_installed_wrapper_role_cannot_be_replaced_by_caller(self):
        self.gate.register(copy.deepcopy(self.spec)); self.gate.stage("STORY-1"); self.gate.check("STORY-1")
        w = self.wrappers()
        for extra in (["--role", "reviewer"], ["--role=reviewer"]):
            result = fleet.run([sys.executable, w["fleet-gate-lead"], *extra, "--repo", "demo", "review", "STORY-1",
                                "--session", "lead-chosen-session", "--verdict", "PASS", "--evidence", "x"], check=False)
            self.assertNotEqual(result.returncode, 0, "lead wrapper accepted a reviewer verdict")
            self.assertIsNone(self.gate.state("STORY-1")["review"])
        before = self.gate.path("STORY-1").read_bytes()
        for extra in (["--role", "lead"], ["--role=lead"]):
            result = fleet.run([sys.executable, w["fleet-gate-review"], *extra, "--repo", "demo", "stage", "STORY-1"], check=False)
            self.assertNotEqual(result.returncode, 0, "reviewer wrapper ran a lead operation")
            self.assertEqual(self.gate.path("STORY-1").read_bytes(), before)
        # Control: the reviewer's own wrapper records a verdict for the shown identity only.
        shown = json.loads(fleet.run([sys.executable, w["fleet-gate-review"], "--repo", "demo", "show", "STORY-1"]).stdout)
        verdict = [sys.executable, w["fleet-gate-review"], "--repo", "demo", "review", "STORY-1", "--session", "review-session",
                   "--verdict", "PASS", "--evidence", "notes.md", "--spec-digest", shown["spec_digest"]]
        self.assertNotEqual(fleet.run(verdict, check=False).returncode, 0, "verdict without inspected candidate")
        fleet.run(verdict + ["--candidate", shown["candidate"]])
        self.assertEqual(self.gate.state("STORY-1")["review"]["candidate"], shown["candidate"])

    def test_b2_verdict_is_bound_to_the_candidate_the_reviewer_inspected(self):
        self.gate.register(copy.deepcopy(self.spec)); self.gate.stage("STORY-1")
        inspected = self.gate.check("STORY-1")
        # During the review the writer pushes a new head and the lead restages.
        self.write("total.py", "def total(values):\n    return sum(values)  # changed after inspection\n")
        self.commit("repair during review")
        fleet.git(self.repo, "push", "origin", "HEAD:refs/heads/fleet/story")
        spec = copy.deepcopy(self.spec); spec["head"] = fleet.git(self.repo, "rev-parse", "HEAD")
        self.gate.register(spec, revise=True); self.gate.stage("STORY-1")
        current = self.gate.check("STORY-1")
        self.assertNotEqual(current["candidate"], inspected["candidate"])
        with self.assertRaisesRegex(ValueError, "differs from the inspected"):
            self.gate.review("STORY-1", "review-session", "PASS", "inspected the first candidate",
                             candidate=inspected["candidate"], spec_digest=inspected["spec_digest"])
        self.assertIsNone(self.gate.state("STORY-1")["review"])
        with self.assertRaisesRegex(ValueError, "PASS missing"):
            self.gate.publish("STORY-1")

    def test_acceptance_command_must_be_a_candidate_check(self):
        spec = copy.deepcopy(self.spec); spec["checks"] = [[sys.executable, "-c", "pass"]]
        with self.assertRaisesRegex(ValueError, "Acceptance command"):
            self.gate.register(spec)

    def test_rejection_survives_in_history_after_recheck(self):
        self.gate.register(copy.deepcopy(self.spec)); self.gate.stage("STORY-1"); self.gate.check("STORY-1")
        self.review("REJECT", "missing negative case")
        self.assertIsNone(self.gate.check("STORY-1")["review"])
        kept = [fleet.load(x)["review"]["verdict"] for x in (self.gate.root / "history").glob("*.json")]
        self.assertEqual(kept, ["REJECT"])

    def test_b3_rename_cannot_hide_out_of_scope_deletion(self):
        (self.repo / "docs").mkdir()
        fleet.git(self.repo, "mv", "config/limits.py", "docs/notes.py")
        self.commit("move unrelated module into an in-scope path")
        spec = copy.deepcopy(self.spec); spec["head"] = fleet.git(self.repo, "rev-parse", "HEAD")
        spec["scope"] = ["total.py", "tests/check.py", "docs/notes.py"]
        with self.assertRaisesRegex(ValueError, "outside approved scope"):
            self.gate.register(spec)

    def test_b3_test_checkpoint_rename_cannot_take_production_file(self):
        fleet.git(self.repo, "checkout", "-b", "fleet/sneaky", self.base)
        (self.repo / "tests").mkdir()
        fleet.git(self.repo, "mv", "config/limits.py", "tests/limits.py")
        self.write("tests/check.py", "import sys\nsys.path.insert(0, '.')\nfrom total import total\nassert total([]) == 0, 'empty total must be zero'\n")
        self.commit("tests checkpoint that moves a production file")
        spec = copy.deepcopy(self.spec)
        spec["test_contract"].update(commit=fleet.git(self.repo, "rev-parse", "HEAD"), paths=["tests/check.py", "tests/limits.py"])
        with self.assertRaisesRegex(ValueError, "outside acceptance files"):
            self.gate.register(spec)


class Portability(unittest.TestCase):
    def test_linux_wsl_macos_profiles_render_without_machine_policy_paths(self):
        example = fleet.load(fleet.ROOT / "profiles/example.json")
        with tempfile.TemporaryDirectory() as temp:
            for platform, home in (("ubuntu", "/home/user"), ("wsl", "/home/work user"), ("macos", "/Users/Work User")):
                p = copy.deepcopy(example)
                p.update(platform=platform, workspace=home + "/code", state_root=home + "/.local/share/fleet-kit",
                         worktree_root=home + "/code/worktrees")
                result = fleet.render(p, Path(temp) / platform)
                self.assertEqual(len(result), 6)
                self.assertEqual({Path(x).stem for x in result}, {"fleet-manager", "fleet-lead", "fleet-review", "fleet-test", "fleet-luna", "fleet-qwen"})
                self.assertTrue(all(Path(x).exists() for x in result))
                for x in result:
                    text = Path(x).read_text()
                    for word in support.machine_words():
                        self.assertNotIn(word, text)
                    self.assertIn("separate", text.lower())
            policy = (fleet.ROOT / "POLICY.md").read_text()
            self.assertNotIn("systemctl", policy)
            self.assertNotIn("/home/", policy)


if __name__ == "__main__":
    unittest.main()
