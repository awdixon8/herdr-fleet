# Enforcement: explicit, machine-dependent

| Control | Enforced by | Limit |
|---|---|---|
| Exact commit/base/head/test checks | fleet gate + Git fast-forward rule | Only when the gate is used |
| Serial gate invocation | exclusive local directory lock + Git final update | Other machines may act; Git still rejects divergent main |
| Role-specific CLI/tool grants | Claude/OpenCode runtime | Same-OS-user arbitrary shell can bypass file restrictions |
| Codex worker sandbox | Workspace-write, no additional writable roots or shell network, approvals disabled | Test-only edits and command restrictions rely on role instructions and delivery scope checks |
| Test-author/implementer/reviewer separation | recorded distinct session IDs + review gate | Claims aren't cryptographic proof of independent thought |
| Protected policy/config paths | native edit/shell restrictions | Read-only chmod alone is not security against owner |
| GitHub branch protection/queue | repository server, if configured | Never claim enabled until checked |
| Fixed role of a gate command | role is the installed command itself; no option selects it | A role allowed to run the other command, or the kit source directly, is not restrained |
| Verdict identity | reviewer supplies the inspected candidate and spec digest; mismatch is refused | Does not prove the reviewer read the bytes |
| Local-model repetition control | machine-specific runtime plugin, if installed | Not part of the kit; test the adapter and client version on each machine |

No new containers/users by default. Operator checks whether corporate machine
permissions support the selected runtime. No sudo/service dependency in portable
code. Optional stronger users/containers/credentials are separately approved.
No credential copying into this repo. The gate state and machine profile are
operator-owned inputs, not writable implementation output.

The lead may record integration/check results but only the separate reviewer may
record a verdict. Runtime deny rules must prohibit other roles invoking verdict
commands or editing gate state. The reviewer never commits/merges project fixes.
Tests against local state demonstrate validation, not resistance to a hostile
process with the user's OS account or GitHub administrative token.
