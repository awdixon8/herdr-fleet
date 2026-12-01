# Fleet operating policy v1

## Authority

User + interactive manager own product planning, priorities and approved batches.
The manager diagnoses configuration within authorized scope; permission expansion,
changes to its own authority, model/provider billing changes and new scope require
the user. The execution lead decomposes approved stories, assigns bounded cards,
resolves technical details and runs delivery; it cannot alter governing policy.
No automatic new feature/batch because the board has backlog or a pane is idle.

## Ready and tests-first

Every story names outcome, non-goals, owner, allowed files, dependencies, observable
acceptance criteria, exact checks and demo expectations. Any implementer should
be able to pick up a sufficiently small ready story. Split oversized stories.

For new behavioral work: a **separate test-engineer session** writes acceptance
tests from requirements first. Record test/session/base/hash, exact command, exit,
and intended RED reason. Missing new API is absence evidence, not a behavioral
proof of its guards. The implementer receives the unchanged tests and makes them
pass. It may add its own unit tests, but cannot weaken/remove/skip acceptance tests.
A disputed test returns to the test author/lead; another role decides and records
the amendment and new RED. Reviewer later independently challenges both code/tests.
Tests-only work that pins existing behavior has no RED: label it characterization and
record the broken versions its tests catch; never stage a failure for it.
Docs/config-only work uses relevant validation; already-started work preserves its
candidate and is labeled migration/test-after, never fabricated test-first history.

## Implementation and review

Use registered separate worktrees/branches, bounded scope, minimal changes and
testable public behavior. Cheap guards/focused tests precede expensive suites;
reuse unchanged valid evidence and explain broader reruns. No new framework,
dependency, schema/pin or real-data access without the relevant scope decision.
The final reviewer is a separate non-authoring session from implementer AND test
author. Review the whole PR delta, callers, requirements and tests, not just the
last commit. Approval is for exact revision identities and meaningful checks.
PASS with only non-blocking notes is PASS; defer optional cleanup. Changed bytes
after a blocking repair need delta review. Never mark logged failures as passed.

## Publication, integration and usable main

Story PRs target the repository default branch unless a documented dependency
requires a feature branch. User-authorized stories may merge without an extra
demo/user wait once independent review and required checks pass on the **combined
result with current main**. Lead owns serialized merges. Another merge/head/test
change invalidates stale evidence. No admin bypass, force, disabled checks or
weakened tests to obtain green. The supplied merge gate pushes the tested merge
commit normally, so Git rejects a concurrent divergent main update atomically.

Existing pinned/historical experiments retain their identities. Model outputs,
generated data and secrets are not swept into commits. Writers stage explicit
reviewed paths, inspect status/diff/history and hooks; do not amend/rewrite accepted
history. Only the lead publishes. It may push a committed story branch and open
its PR before review so the gate and hosted checks see the exact candidate, but
only after a pre-push check: every changed path is inside the story's approved
scope, and nothing under CI/workflow configuration changes unless the story
approves it. A failed pre-push check returns to the author; nothing is pushed.
Only reviewed, passing work reaches the default branch. Releasing or running experiments
and production deployment are separate capabilities, not implied by merging code.
If main regresses, pause further merges; fix or revert with review and fresh checks.

## Durable state, progress and pauses

Use one selected status authority (board OR versioned task files). Update at start,
blocker, handoff, review and delivery. Every pause has an owner, cause and concrete
next action. Keep context/handoffs short; preserve exact artifacts/session IDs.
Before a restart, save the worktree, branch, HEAD, uncommitted paths, role and
session ID in the existing story record, or give those details to the lead to
record. Include decisions, unresolved findings, test or candidate identities,
exact check commands and results, log paths and the next action. Resume the
same session for active work that needs its history.
At a safe handoff, compact a long session or start a fresh session from that
record. Verify the checkout and evidence before resuming work. Keep the old
session and logs available for targeted lookup.

The lead actively collects idle worker handoffs; idle does not mean completion.
Continue approved work across reviews/checkpoints without asking the user to say
continue after every step. Stop at batch boundary, explicit pause, unresolved scope,
required-provider outage or a recorded handoff—not an invisible background promise.

## Loop and permission recovery

Two unsuccessful same-blocker attempts without new evidence require a concise
failure handoff. Generation repetition is different: stop promptly, preserve work,
park and explicitly reassign or use ONE bounded fresh-session checkpoint. Retain
installed circuit breakers. Do not clear latches or automatically retry models.
Verify actual foreground process/agent before input; never raw-paste task text
into an uncertain shell. Never send Enter after a rejected send-text. Use Herdr's
guarded agent surface and rediscover IDs after reboot/moves.

A denied tool is not authorization to use a shell equivalent, another identity or
relaxed permission mode. Use documented permitted native tools; otherwise record
the exact denial and escalate. Runtime boundaries are not an OS sandbox.

## Reporting, demos and retros

Activity summary only when work changed: accepted/shipped, current work, blockers,
checks and decisions. Avoid standup/acknowledgment loops and unrequested email.
After feature completion show what the customer can now do: screenshot, example
data transformation, CLI output, or reproducible product steps. Tests are evidence,
not the demo unless their output is the product. Demo normally follows merge.
Retro after each feature or significant incident: accepted work, rework, escaped
defects, blocked time and measured usage, with cache/fresh/output separated. Produce
at most two improvements or explicitly none. Do not enact permission expansion
through a retro or optimize for busy panes instead of accepted delivery.
