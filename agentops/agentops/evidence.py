"""Evidence contracts: what each role must produce before it can PASS.

A role whose expected evidence is WORKTREE_CHANGE cannot be satisfied by an agent
that exits 0 and changes nothing. That combination was observed live on
2026-10-05: a constrained opencode task returned exit_code=0, `implementation`
was recorded PASSED, and the worktree was empty -- the delegate did nothing.

`RunResult.succeeded` is `not timed_out and exit_code == 0`, which is evidence
that the process ran, not evidence that the work happened. Treating the former as
the latter is the same smell as a SKIPPED check counting as a passed one.

Kept in its own module so the rule is stated once and both the workflow and the
tests read it, rather than being inlined at the assignment site.
"""

from __future__ import annotations

from enum import StrEnum


class TaskEvidence(StrEnum):
    """What a role must produce for PASSED to mean anything."""

    #: Any success signal at all (process exited cleanly, no artifact required).
    PROCESS = "process"
    #: A change in the working tree. For roles that exist to change code.
    WORKTREE_CHANGE = "worktree_change"
    #: A non-empty textual result. For research/analysis, where the answer IS
    #: the deliverable and "investigate why X fails" legitimately writes nothing.
    RESULT_TEXT = "result_text"


#: Roles whose purpose is to change code. These may not PASS on a bare exit 0.
ROLES_REQUIRING_WORKTREE_CHANGE = frozenset({"implementation"})

#: Roles whose deliverable is an answer. No file change expected or required.
ROLES_REQUIRING_RESULT_TEXT = frozenset({"research", "architecture", "review"})

#: Roles that produce no artifact of their own.
ROLES_REQUIRING_PROCESS_ONLY = frozenset({"verification", "debugging"})


def expected_evidence(role: str) -> TaskEvidence:
    """The evidence ``role`` must produce. Unknown roles get PROCESS, which
    preserves today's behaviour instead of guessing at a requirement."""
    if role in ROLES_REQUIRING_WORKTREE_CHANGE:
        return TaskEvidence.WORKTREE_CHANGE
    if role in ROLES_REQUIRING_RESULT_TEXT:
        return TaskEvidence.RESULT_TEXT
    if role in ROLES_REQUIRING_PROCESS_ONLY:
        return TaskEvidence.PROCESS
    return TaskEvidence.PROCESS

