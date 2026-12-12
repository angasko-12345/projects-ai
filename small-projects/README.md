# Small learning projects

This directory mixes maintained products with standalone educational scripts.
Install dependencies and run each project independently; there is no shared
Python environment for the directory.

## mini-llm

A maintained GPT-style language-model project with its own README, dependency
files, test suite, and CI workflow. See [`mini-llm/README.md`](mini-llm/README.md).

## tinyllm snapshot (archived)

The former `verytinyllm/` and `tinyllm.py` character-level GPT learning demos
were archived on 2026-12-12 into
[`archive/tinyllm-snapshot/`](../archive/tinyllm-snapshot/SNAPSHOT.md). They
train interactively on CPU, have no automated test suite, and are retained as
educational experiments rather than supported products; `mini-llm/` above is
the maintained language-model project.

## privacy_audit_tool (extracted)

A read-only, local-first privacy footprint discovery tool for Windows. It was
extracted to the standalone repository at `D:\admin\code\privacy-audit-tool`
on 2026-12-12 and is no longer part of this monorepo.

## r-agi

A local-first, deterministic (no-LLM) intelligence system with web and desktop
clients. See [`r-agi/README.md`](r-agi/README.md).
