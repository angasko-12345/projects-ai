"""Import-graph guards for the answer contract (P0, R3).

`core/answer.py` must stay a standard-library leaf so that any package can import
it without creating a cycle. These tests check the graph statically (AST) and by
importing the real modules in a fresh interpreter, which is the only way to catch
a cycle that only appears from a cold start.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

STANDARD_LIBRARY = set(sys.stdlib_module_names)


def _imports_of(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: not stdlib
                names.append("." * node.level + (node.module or ""))
            elif node.module:
                names.append(node.module)
    return names


def test_answer_module_imports_only_the_standard_library() -> None:
    imported = _imports_of(PROJECT_ROOT / "core" / "answer.py")
    assert imported, "expected core/answer.py to import something"
    project = [
        name
        for name in imported
        if name.split(".", 1)[0] not in STANDARD_LIBRARY and not name.startswith(".")
    ]
    assert project == [], f"core/answer.py must not import project modules: {project}"


def test_answer_module_does_not_import_the_brain() -> None:
    """Importing `core.answer` must not drag the brain (or any engine) in."""

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, core.answer; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in "
            "{'core', 'engines', 'features', 'database', 'interface'}))",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    loaded = result.stdout.strip()
    assert loaded == "['core', 'core.answer']", loaded


def test_brain_and_semantic_pipeline_import_from_a_cold_start() -> None:
    for module in ("core.brain", "core.semantics.pipeline", "core.semantics"):
        result = subprocess.run(
            [sys.executable, "-c", f"import {module}"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{module}: {result.stderr}"


def test_core_never_imports_evaluation() -> None:
    """Evaluation depends on the app; the app must not depend on evaluation."""

    offenders: list[str] = []
    for path in sorted((PROJECT_ROOT / "core").rglob("*.py")):
        for name in _imports_of(path):
            if name.split(".")[0] == "evaluation":
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {name}")
    assert offenders == []


def test_no_module_in_the_app_imports_evaluation() -> None:
    offenders: list[str] = []
    for package in ("core", "engines", "features", "interface", "database"):
        for path in sorted((PROJECT_ROOT / package).rglob("*.py")):
            for name in _imports_of(path):
                if name.split(".")[0] == "evaluation":
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {name}")
    assert offenders == []


def test_answer_types_are_the_single_definitions() -> None:
    """The re-exports must be the same objects, not copies."""

    from core import answer, brain
    from core.semantics import types as semantic_types

    assert brain.AssistantReply is answer.AssistantReply
    assert brain.SourceRef is answer.SourceRef
    assert brain.TraceStep is answer.TraceStep
    assert semantic_types.SourceRef is answer.SourceRef
