# Exact-result delivery commands

Machine profile repository aliases select the repository and default branch;
never supply an arbitrary repository or raw remote URL to installed helpers.
Replace example IDs/paths with actual task evidence. Paths may contain spaces;
use ordinary argument quoting. No shell command substitution belongs in check names.

The lead writes the approved spec using `examples/gate-spec.json`. Each check is
an argv array, and the acceptance command (`red_command`) must be one of them.
Resolve real full SHAs and PR number first. The tests-only checkpoint must start
from the default branch and change only the listed acceptance files; the
implementation head contains exactly the same test blobs. When the default
branch moves, `revise` with the new base: the same head, checkpoint and PR stay
valid, scope is judged on the candidate's own changes since it left the default
branch, and `stage` builds a new combined result that needs its own checks,
review and hosted run. A moved or deleted file
counts as a change to both its old and new path. Local test-only checkpoints may
intentionally have RED tests but never merge alone into main; do not bypass commit
hooks. If the project forbids a failing branch checkpoint, record the concrete
incompatibility for operator policy adaptation, not fake RED.

```sh
fleet-gate-lead --repo example register STORY-1 --spec /path/to/spec.json
fleet-gate-lead --repo example stage STORY-1
fleet-gate-lead --repo example check STORY-1
fleet-gate-review --repo example show STORY-1      # prints candidate and spec_digest
fleet-gate-review --repo example review STORY-1 --session ACTUAL_REVIEW_SESSION \
    --verdict PASS --evidence /path/to/review.md \
    --candidate CANDIDATE_SHA_INSPECTED --spec-digest SPEC_DIGEST_INSPECTED
fleet-gate-lead --repo example publish STORY-1
# Wait for required hosted checks on the printed integration candidate SHA.
fleet-gate-lead --repo example merge STORY-1
```

The role is the command: `fleet-gate-lead` cannot record a verdict and
`fleet-gate-review` can only `show` and `review`. Neither accepts a role option.

`review` is only called by the separate reviewer, after inspecting the exact
candidate and code/tests, and names the candidate and spec digest it inspected.
If the lead restaged or revised the story meanwhile, the verdict is refused and
the reviewer inspects the new candidate. `REJECT` blocks publication/merge. A
changed candidate, base, test contract or approved scope requires explicit
`revise --spec ...`, which archives old state and invalidates old checks/review,
then stage/check/review again. A verdict invalidated by a later stage or check is
archived too. Do not edit gate state directly. The base/head references must
already be present in the local repo; fetch the intended public branch normally
if necessary.

`stage` creates a merge commit using Git plumbing; no application worktree commit
hooks are skipped because the original writer commits already exist. It invokes
neither code generators nor an arbitrary shell. `check` executes declared checks
in a gate-owned disposable worktree; verification logs live under state_root.
Checks should write disposable outputs to ignored/temp paths, not tracked source.

For work that already existed before separate test authorship, an honest
migration exception can replace `test_contract`:

```json
{"test_exception": {"kind": "inherited-candidate", "approved_by": "who approved it", "reason": "Candidate already existed; independent test assessment is test-after"}}
```

The reviewer still checks actual tests; this does not waive correctness or green
integration gates. Documentation/configuration exceptions likewise need evidence
and cannot masquerade as behavioral TDD.

Tests of behavior that already exists pass on the base, so they have no RED to
show. They register as a characterization, naming where the broken versions the
tests catch are recorded:

```json
{"test_exception": {"kind": "characterization", "approved_by": "who approved it", "reason": "Pins existing behavior", "evidence": "path or note: the broken versions these tests catch"}}
```

The gate refuses it if the candidate changes any file outside a `tests/` or
`test/` folder. It cannot judge the tests themselves; the reviewer does.

The final normal push atomically rejects a competing divergent main update. The
gate does not invoke `gh pr merge --admin`, force, delete or a branch-protection
bypass. If the repository requires PR-only updates, a server-managed merge queue
adapter is necessary; report the actual refusal, never relax protections silently.
Verify GitHub PR closure and post-merge checks; do not tag/release automatically.
