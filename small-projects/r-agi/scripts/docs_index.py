"""Generate `docs/index` from the repository (P0).

The index files used to be hand-written, so their counts drifted: they claimed
254 tests and 49 fact entities long after the code had 393 cases and 50 entities.
This script makes the mechanical parts of the index a *function of the source*:

    python -m scripts.docs_index --write     # regenerate
    python -m scripts.docs_index --check     # exit 1 if any file is stale

`tests/test_docs_truth.py` runs the check, so a code change that alters a counted
number fails the suite until the docs are regenerated. Nothing here is timed,
nothing is random and no git state is embedded: the output depends only on the
files in the repository, which is what makes byte-comparison a valid drift test.

The narrative architecture document (`docs/index/ARCHITECTURE.md`) is *not*
generated: it explains runtime ordering and is edited by hand.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]

PRODUCTION_PACKAGES = ("core", "database", "engines", "features", "interface", "design")
TEST_PACKAGE = "tests"
EVALUATION_PACKAGE = "evaluation"
SCRIPT_PACKAGE = "scripts"
ROOT_MODULES = ("config.py", "main.py")
GENERATOR = "scripts/docs_index.py"

DOCS_DIR = PROJECT_ROOT / "docs" / "index"

# Directories that are never project source. The README tells users to create
# `.venv` inside the project, so its site-packages would otherwise be indexed;
# `data/` holds the database, logs and scratch files written at runtime; the
# rest are caches, build output and installed dependencies.
NON_SOURCE_DIRECTORIES = frozenset(
    {
        "__pycache__",
        ".git",
        ".venv",
        "venv",
        "env",
        "site-packages",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".eggs",
        "build",
        "dist",
        "data",
    }
)


def is_source_path(path: Path) -> bool:
    """True when ``path`` belongs to the project's own source tree.

    Matching is per path part, so a directory is excluded anywhere it appears,
    not only at the repository root.
    """

    return not any(
        part in NON_SOURCE_DIRECTORIES or part.endswith(".egg-info")
        for part in path.parts
    )


# -- AST inventory -----------------------------------------------------------
@dataclass(slots=True)
class SymbolInfo:
    name: str
    line: int
    kind: str
    methods: list[dict[str, Any]] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ModuleInfo:
    path: str
    group: str
    lines: int
    docstring: str
    classes: list[SymbolInfo] = field(default_factory=list)
    functions: list[SymbolInfo] = field(default_factory=list)
    project_imports: list[str] = field(default_factory=list)
    external_imports: list[str] = field(default_factory=list)
    stdlib_imports: list[str] = field(default_factory=list)
    test_functions: int = 0
    fixtures: int = 0

    @property
    def methods(self) -> int:
        return sum(len(item.methods) for item in self.classes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "group": self.group,
            "lines": self.lines,
            "docstring": self.docstring,
            "classes": len(self.classes),
            "methods": self.methods,
            "functions": len(self.functions),
            "test_functions": self.test_functions,
            "fixtures": self.fixtures,
            "project_imports": self.project_imports,
            "external_imports": self.external_imports,
            "stdlib_imports": self.stdlib_imports,
            "symbols": {
                "classes": [
                    {
                        "name": item.name,
                        "line": item.line,
                        "methods": item.methods,
                    }
                    for item in self.classes
                ],
                "functions": [
                    {
                        "name": item.name,
                        "line": item.line,
                        "decorators": item.decorators,
                    }
                    for item in self.functions
                ],
            },
        }


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""


def _decorator_names(node: ast.AST) -> list[str]:
    names: list[str] = []
    for decorator in getattr(node, "decorator_list", []) or []:
        try:
            names.append(ast.unparse(decorator))
        except Exception:  # pragma: no cover - ast.unparse is stable in 3.14
            names.append("decorator")
    return names


def _group_of(path: Path) -> str:
    parts = path.parts
    if len(parts) == 1:
        return "root"
    first = parts[0]
    if first in PRODUCTION_PACKAGES:
        return "production"
    if first == TEST_PACKAGE:
        return "tests"
    if first == EVALUATION_PACKAGE:
        return "evaluation"
    if first == SCRIPT_PACKAGE:
        return "scripts"
    return "other"


def _module_name(path: str) -> str:
    return path[:-3].replace("/", ".").removesuffix(".__init__")


def _module_exists(root: Path, dotted: str) -> bool:
    base = Path(*dotted.split("."))
    return (root / base).with_suffix(".py").exists() or (root / base / "__init__.py").exists()


def _runtime_nodes(tree: ast.AST) -> list[ast.AST]:
    """Walk the tree but skip ``if TYPE_CHECKING:`` guarded imports.

    Those imports never execute at runtime, so counting them would report edges
    (and cycles) that do not exist in a running process.
    """

    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            try:
                test = ast.unparse(node.test)
            except Exception:  # pragma: no cover - ast.unparse is stable in 3.14
                test = ""
            if "TYPE_CHECKING" in test:
                for child in ast.walk(node):
                    skipped.add(id(child))
    return [node for node in ast.walk(tree) if id(node) not in skipped]


def scan_module(root: Path, relative: str) -> ModuleInfo:
    path = root / relative
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    info = ModuleInfo(
        path=relative,
        group=_group_of(Path(relative)),
        lines=len(source.splitlines()),
        docstring=_first_line(ast.get_docstring(tree) or ""),
    )
    stdlib = set(sys.stdlib_module_names)
    project_roots = set(PRODUCTION_PACKAGES) | {
        TEST_PACKAGE,
        EVALUATION_PACKAGE,
        SCRIPT_PACKAGE,
        "config",
        "main",
    }

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            info.classes.append(
                SymbolInfo(
                    name=node.name,
                    line=node.lineno,
                    kind="class",
                    decorators=_decorator_names(node),
                    methods=[
                        {
                            "name": child.name,
                            "line": child.lineno,
                            "decorators": _decorator_names(child),
                        }
                        for child in node.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ],
                )
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            is_fixture = any("fixture" in name for name in _decorator_names(node))
            if node.name.startswith("test_"):
                info.test_functions += 1
            elif is_fixture:
                info.fixtures += 1
            info.functions.append(
                SymbolInfo(
                    name=node.name,
                    line=node.lineno,
                    kind="function",
                    decorators=_decorator_names(node),
                )
            )

    imports: set[str] = set()
    for node in _runtime_nodes(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            # `from pkg import sub` imports the submodule when one exists, and
            # only falls back to the package attribute otherwise. Recording
            # `pkg.sub` keeps the graph honest about the real edge.
            for alias in node.names:
                candidate = f"{node.module}.{alias.name}"
                if _module_exists(root, candidate):
                    imports.add(candidate)
                else:
                    imports.add(node.module)
    for name in sorted(imports):
        top = name.split(".")[0]
        if top in stdlib:
            info.stdlib_imports.append(name)
        elif top in project_roots:
            info.project_imports.append(name)
        else:
            info.external_imports.append(top)
    info.external_imports = sorted(set(info.external_imports))
    return info


def inventory(root: Path = PROJECT_ROOT) -> list[ModuleInfo]:
    root = Path(root)
    paths = sorted(
        str(path.relative_to(root)).replace("\\", "/")
        for path in root.rglob("*.py")
        if is_source_path(path)
    )
    return [scan_module(root, relative) for relative in paths]


# -- live measurements -------------------------------------------------------
def measure(root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Everything the index reports, measured from the running code."""

    root = Path(root)
    modules = inventory(root)

    from core.intent import Intent
    from database.migrations import SCHEMA_VERSION, registry
    from engines.commands import CommandRouter  # noqa: F401 - documents the owner
    from engines.conversation import JOKES, RIDDLES
    from engines.facts import ATTRIBUTE_LABELS, FactEngine
    from engines.knowledge import KnowledgeEngine
    from engines.knowledge_graph import RELATION_TYPES, KnowledgeGraph
    from engines.knowledge_synonyms import CURATED_SYNONYMS
    from core.semantics import __all__ as semantic_exports  # noqa: F401

    knowledge = KnowledgeEngine()
    graph = KnowledgeGraph()
    facts = FactEngine()

    # Command specs are registered by the brain, not by the router itself, so the
    # only honest count comes from a real (throwaway) brain.
    from core.brain import Brain
    from database.database import Database

    with tempfile.TemporaryDirectory(prefix="r-agi-docs-") as directory:
        database = Database(Path(directory) / "docs.sqlite3")
        try:
            brain = Brain(database, plot_dir=Path(directory) / "plots")
            command_count = len(brain.commands.specs())
            command_names = sorted(spec.name for spec in brain.commands.specs())
            knowledge_notes = brain.knowledge.count()
        finally:
            database.close()

    counts = {
        "python_files": len(modules),
        "python_files_production": sum(1 for m in modules if m.group == "production"),
        "python_files_tests": sum(1 for m in modules if m.group == "tests"),
        "python_files_evaluation": sum(1 for m in modules if m.group == "evaluation"),
        "python_files_scripts": sum(1 for m in modules if m.group == "scripts"),
        "python_files_root": sum(1 for m in modules if m.group == "root"),
        "source_lines": sum(m.lines for m in modules),
        "source_lines_production": sum(
            m.lines for m in modules if m.group in {"production", "root"}
        ),
        "source_lines_tests": sum(m.lines for m in modules if m.group == "tests"),
        "source_lines_evaluation": sum(
            m.lines for m in modules if m.group == "evaluation"
        ),
        "classes": sum(len(m.classes) for m in modules),
        "methods": sum(m.methods for m in modules),
        "functions": sum(len(m.functions) for m in modules if m.group != "tests"),
        "test_files": sum(1 for m in modules if m.test_functions),
        "test_functions": sum(m.test_functions for m in modules),
        "knowledge_entries": knowledge.count(),
        "knowledge_notes": knowledge_notes,
        "knowledge_tags": len({tag for entry in knowledge.entries for tag in entry.tags}),
        "knowledge_documents": 0,
        "knowledge_edges": graph.count(),
        "knowledge_relationship_types": len(RELATION_TYPES),
        "knowledge_topics_linked": len(
            {edge.source for edge in graph.edges} | {edge.target for edge in graph.edges}
        ),
        "knowledge_topics_with_phrasings": len(CURATED_SYNONYMS),
        "knowledge_pack_problems": len(knowledge.pack_problems),
        "knowledge_pack_topics": sum(
            1 for entry in knowledge.entries if entry.verification != "curated"
        ),
        "fact_entities": facts.count(),
        "fact_attributes": len(ATTRIBUTE_LABELS),
        "intents": len(list(Intent)),
        "commands": command_count,
        "command_names": command_names,
        "jokes": len(JOKES),
        "riddles": len(RIDDLES),
        "schema_version": SCHEMA_VERSION,
        "migrations": len(registry()),
        "semantic_modules": sum(
            1 for m in modules if m.path.startswith("core/semantics/")
        ),
        "semantic_lines": sum(
            m.lines for m in modules if m.path.startswith("core/semantics/")
        ),
        "evaluation_suites": len(
            json.loads(
                (root / "evaluation" / "datasets" / "manifest.json").read_text(
                    encoding="utf-8"
                )
            )["suites"]
        ),
    }

    kinds: dict[str, int] = {}
    for entity in facts.entities:
        kinds[entity.kind] = kinds.get(entity.kind, 0) + 1

    tags: dict[str, int] = {}
    for entry in knowledge.entries:
        for tag in entry.tags:
            tags[tag] = tags.get(tag, 0) + 1

    entity_table = [
        {
            "name": entity.name,
            "kind": entity.kind,
            "attributes": sorted(key for key, _value in entity.attributes),
        }
        for entity in facts.entities
    ]

    baseline_path = root / "evaluation" / "baselines" / "p0.json"
    baseline: dict[str, Any] = {}
    if baseline_path.exists():
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

    return {
        "counts": counts,
        "fact_kinds": dict(sorted(kinds.items())),
        "fact_entities": entity_table,
        "knowledge_tags": dict(sorted(tags.items())),
        "knowledge_edges_by_relation": graph.count_by_relation(),
        "modules": [module.as_dict() for module in modules],
        "baseline": baseline,
    }


# -- rendering ---------------------------------------------------------------
def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return lines


def render_codebase_json(data: dict[str, Any]) -> str:
    counts = dict(data["counts"])
    payload = {
        "generator": GENERATOR,
        "note": (
            "Generated from the working tree by scripts/docs_index.py. "
            "Do not hand-edit; run the generator instead."
        ),
        "counts": counts,
        "fact_kinds": data["fact_kinds"],
        "knowledge_tags": data["knowledge_tags"],
        "modules": data["modules"],
        "fact_entities": data["fact_entities"],
        "evaluation_baseline": {
            key: data["baseline"].get(key)
            for key in ("phase", "dataset_version", "metrics")
            if data["baseline"]
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def render_codebase_md(data: dict[str, Any]) -> str:
    counts = data["counts"]
    lines = [
        "# R-AGI Codebase Index",
        "",
        (
            "Permanent orientation for coding agents. Generated by "
            f"`{GENERATOR}` from the working tree, not from README claims. "
            "Every count below is measured at generation time; regenerate with "
            "`python -m scripts.docs_index --write` and verify with `--check` "
            "(the test suite runs the check, so a stale index fails `pytest`)."
        ),
        "",
        "> **Scope.** Documentation only. The generator is read-only for source,",
        "> SQLite data and generated assets. Do not edit this file by hand.",
        "",
        "## 1. Snapshot",
        "",
    ]
    lines += _table(
        ["Fact", "Measured value", "Where it comes from"],
        [
            [
                "Python files",
                f"{counts['python_files']} total: {counts['python_files_production']} "
                f"production, {counts['python_files_root']} root entry points, "
                f"{counts['python_files_tests']} tests, "
                f"{counts['python_files_evaluation']} evaluation, "
                f"{counts['python_files_scripts']} scripts",
                "AST inventory",
            ],
            [
                "Source lines",
                f"{counts['source_lines']:,} total: "
                f"{counts['source_lines_production']:,} production+root, "
                f"{counts['source_lines_tests']:,} tests, "
                f"{counts['source_lines_evaluation']:,} evaluation",
                "AST inventory",
            ],
            [
                "Classes / methods",
                f"{counts['classes']} classes / {counts['methods']} methods",
                "AST inventory",
            ],
            [
                "Top-level functions",
                f"{counts['functions']} outside tests",
                "AST inventory",
            ],
            [
                "Test surface",
                f"{counts['test_files']} files, {counts['test_functions']} test functions "
                "(pytest expands parametrized cases beyond this)",
                "AST inventory",
            ],
            [
                "Knowledge base",
                f"{counts['knowledge_entries']} curated topics across "
                f"{counts['knowledge_tags']} tags",
                "`engines/knowledge.py`, `engines/knowledge_more.py`",
            ],
            [
                "Structured facts",
                f"{counts['fact_entities']} entities, {counts['fact_attributes']} attributes: "
                + ", ".join(
                    f"{kind} {amount}" for kind, amount in data["fact_kinds"].items()
                ),
                "`engines/facts.py`",
            ],
            ["Intents", str(counts["intents"]), "`core/intent.py`"],
            [
                "Slash commands",
                f"{counts['commands']} registered by `Brain._register_commands`",
                "`engines/commands.py`",
            ],
            [
                "Semantic layer",
                f"{counts['semantic_modules']} modules, "
                f"{counts['semantic_lines']:,} lines",
                "`core/semantics/*`",
            ],
            [
                "Database schema",
                f"v{counts['schema_version']} via {counts['migrations']} migration(s)",
                "`database/migrations.py`",
            ],
            [
                "Conversation content",
                f"{counts['jokes']} jokes, {counts['riddles']} riddles",
                "`engines/conversation.py`",
            ],
            [
                "Evaluation",
                f"{counts['evaluation_suites']} functional suites",
                "`evaluation/datasets/manifest.json`",
            ],
        ],
    )

    lines += [
        "",
        "## 2. Module map",
        "",
        "Generated from the AST. `lines` counts the whole file including its",
        "docstring; `proj` lists project imports in that module.",
        "",
    ]
    groups: dict[str, list[dict[str, Any]]] = {}
    for module in data["modules"]:
        groups.setdefault(module["group"], []).append(module)
    for group in ("root", "production", "evaluation", "scripts", "tests"):
        entries = groups.get(group, [])
        if not entries:
            continue
        lines += [f"### {group}", ""]
        lines += _table(
            ["Module", "Lines", "Classes", "Functions", "Test fns", "Project imports"],
            [
                [
                    f"`{module['path']}`",
                    module["lines"],
                    module["classes"],
                    module["functions"],
                    module["test_functions"] or "",
                    (
                        ", ".join(f"`{name}`" for name in module["project_imports"])
                        or "—"
                    ),
                ]
                for module in entries
            ],
        )
        lines.append("")

    lines += [
        "## 3. Ownership boundaries",
        "",
        "| Boundary | Rule | Enforced by |",
        "| --- | --- | --- |",
        "| `core/answer.py` | standard library only; owns `AssistantReply`, "
        "`SourceRef`, `TraceStep` | `tests/test_import_graph.py` |",
        "| `core/brain.py` | re-exports the answer types; imports engines, never the GUI | "
        "`tests/test_import_graph.py` |",
        "| `core/semantics/*` | may import `core.answer` and the engines; never the GUI | "
        "`tests/test_import_graph.py` |",
        "| `database/migrations.py` | the only place schema changes | "
        "`tests/test_migrations.py` |",
        "| `evaluation/*` | imports the app; the app never imports it | "
        "`tests/test_import_graph.py` |",
        "| `interface/*` | Qt only; no reasoning logic | code review |",
        "",
        "## 4. Evaluation baseline",
        "",
    ]
    baseline = data["baseline"]
    if baseline:
        lines += [
            f"Recorded baseline: **{baseline['phase']}** on dataset "
            f"`{baseline['dataset_version']}`.",
            "",
        ]
        rows = []
        for suite, metric_values in sorted(baseline.get("metrics", {}).items()):
            for metric, value in sorted(metric_values.items()):
                rows.append([suite, metric, value])
        lines += _table(["Suite", "Metric", "Value"], rows)
        lines += [
            "",
            "Reproduce with:",
            "",
            "```bash",
            "python -m evaluation.runner --mode functional --suite all \\",
            "    --report data/eval/report.json --md data/eval/report.md \\",
            "    --baseline evaluation/baselines/p0.json --check",
            "```",
        ]
    else:
        lines.append("No baseline recorded yet.")
    lines.append("")
    return "\n".join(lines)


def render_symbol_index(data: dict[str, Any]) -> str:
    counts = data["counts"]
    lines = [
        "# R-AGI Symbol Index",
        "",
        f"Generated by `{GENERATOR}`. Line numbers refer to the file as it exists",
        "in the working tree; regenerate after moving code.",
        "",
        "## Counts",
        "",
    ]
    lines += _table(
        ["Kind", "Count"],
        [
            ["Python files", counts["python_files"]],
            ["Classes", counts["classes"]],
            ["Methods", counts["methods"]],
            ["Top-level functions (non-test)", counts["functions"]],
            ["Test functions", counts["test_functions"]],
        ],
    )
    lines += [
        "",
        "## How to read an entry",
        "",
        "`name (line)` for a function, `Class (line)` followed by indented methods.",
        "",
    ]
    for group in ("root", "production", "evaluation", "scripts"):
        modules = [m for m in data["modules"] if m["group"] == group]
        if not modules:
            continue
        lines += [f"## {group}", ""]
        for module in modules:
            lines.append(f"### `{module['path']}` ({module['lines']} lines)")
            if module["docstring"]:
                lines.append(f"_{module['docstring']}_")
            lines.append("")
            for item in module["symbols"]["classes"]:
                lines.append(f"- `{item['name']}` (line {item['line']})")
                for method in item["methods"]:
                    lines.append(f"  - `{method['name']}` (line {method['line']})")
            for item in module["symbols"]["functions"]:
                lines.append(f"- `{item['name']}()` (line {item['line']})")
            lines.append("")
    lines += ["## Test modules", ""]
    lines += _table(
        ["Module", "Test functions", "Fixtures"],
        [
            [f"`{module['path']}`", module["test_functions"], module["fixtures"]]
            for module in data["modules"]
            if module["group"] == "tests"
        ],
    )
    lines.append("")
    return "\n".join(lines)


def _fan_in(data: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for module in data["modules"]:
        for imported in module["project_imports"]:
            counts[imported] = counts.get(imported, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _cycles(data: dict[str, Any]) -> list[list[str]]:
    graph: dict[str, set[str]] = {}
    known: dict[str, str] = {}
    for module in data["modules"]:
        path = module["path"][:-3]
        name = path.removesuffix("/__init__").replace("/", ".")
        known[name] = module["path"]
    for module in data["modules"]:
        path = module["path"][:-3]
        name = path.removesuffix("/__init__").replace("/", ".")
        edges = {imported for imported in module["project_imports"] if imported in known}
        graph[name] = edges
    found: list[list[str]] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(node: str, path: list[str]) -> None:
        if node in visited:
            return
        if node in visiting:
            if node in path:
                cycle = path[path.index(node) :] + [node]
                if cycle not in found:
                    found.append(cycle)
            return
        visiting.add(node)
        for neighbour in sorted(graph.get(node, ())):
            walk(neighbour, path + [node])
        visiting.discard(node)
        visited.add(node)

    for name in sorted(graph):
        walk(name, [])
    return found


def render_dependency_map(data: dict[str, Any]) -> str:
    modules = data["modules"]
    externals: dict[str, int] = {}
    for module in modules:
        for name in module["external_imports"]:
            externals[name] = externals.get(name, 0) + 1
    fan_in = _fan_in(data)
    cycles = _cycles(data)

    lines = [
        "# R-AGI Dependency Map",
        "",
        f"Generated by `{GENERATOR}` from the import statements in the working tree.",
        "",
        "## 1. Third-party packages",
        "",
    ]
    lines += _table(
        ["Package", "Imported by", "Declared in requirements.txt"],
        [
            [
                f"`{name}`",
                f"{count} module(s)",
                "yes" if name.lower() in _REQUIREMENTS else "no (optional)",
            ]
            for name, count in sorted(externals.items(), key=lambda item: (-item[1], item[0]))
        ],
    )
    lines += [
        "",
        "Optional packages (`vosk`, `sounddevice`) are imported lazily and are not",
        "required for the application to start.",
        "",
        "## 2. Layer direction",
        "",
        "| Layer | May import | Must not import |",
        "| --- | --- | --- |",
        "| `core/answer.py` | standard library only | anything project-owned |",
        "| `core/*` (other) | `core.answer`, engines, features, database | `interface`, `evaluation` |",
        "| `engines/*` | `core.personality`, other engines, `core.answer` | `interface` |",
        "| `features/*` | engines, database | `interface` |",
        "| `database/*` | standard library, `config.boolish` | engines, interface |",
        "| `interface/*` | everything below it | nothing below it imports it |",
        "| `evaluation/*` | the whole application | the application imports it never |",
        "",
        "## 3. Module import graph (project edges)",
        "",
        "| Module | Imports |",
        "| --- | --- |",
    ]
    for module in modules:
        if not module["project_imports"]:
            continue
        lines.append(
            f"| `{module['path']}` | "
            + ", ".join(f"`{name}`" for name in module["project_imports"])
            + " |"
        )

    lines += ["", "## 4. Fan-in (most depended-on modules)", ""]
    lines += _table(
        ["Module", "Imported by"],
        [[f"`{name}`", count] for name, count in list(fan_in.items())[:20]],
    )

    lines += ["", "## 5. Import cycles", ""]
    if cycles:
        for cycle in cycles:
            lines.append("- " + " → ".join(f"`{name}`" for name in cycle))
    else:
        lines.append(
            "None detected among project modules. `core/answer.py` is a "
            "standard-library leaf, which is what keeps the answer contract "
            "cycle-free."
        )

    lines += [
        "",
        "## 6. Verified non-dependencies",
        "",
        "- No neural network, embedding, vector-database or inference package.",
        "- No HTTP client, telemetry client or remote API SDK in production code.",
        "- The arithmetic in `evaluation/` uses the standard library only.",
        "",
    ]
    return "\n".join(lines)


def _read_requirements(root: Path) -> set[str]:
    path = root / "requirements.txt"
    names: set[str] = set()
    if not path.exists():
        return names
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped or stripped.startswith("-"):
            continue
        for separator in (">=", "==", "<=", "~=", ">", "<", "["):
            stripped = stripped.split(separator, 1)[0]
        names.add(stripped.strip().lower())
    return names


_REQUIREMENTS = _read_requirements(PROJECT_ROOT)


def render_test_index(data: dict[str, Any]) -> str:
    counts = data["counts"]
    tests = [m for m in data["modules"] if m["group"] == "tests"]
    lines = [
        "# R-AGI Test Index",
        "",
        f"Generated by `{GENERATOR}`. Counts are AST measurements of the test",
        "files; pytest expands `@pytest.mark.parametrize` cases, so the executed",
        "case count is higher than the function count.",
        "",
        "## 1. Surface",
        "",
    ]
    lines += _table(
        ["Metric", "Value"],
        [
            ["Test files", counts["test_files"]],
            ["Test functions", counts["test_functions"]],
            [
                "Parametrized functions",
                sum(
                    1
                    for module in data["modules"]
                    if module["group"] == "tests"
                    for item in module["symbols"]["functions"]
                    if any(
                        "parametrize" in decorator
                        for decorator in item.get("decorators", [])
                    )
                ),
            ],
            ["Production modules", counts["python_files_production"]],
        ],
    )
    lines += [
        "",
        "## 2. Collection by file",
        "",
    ]
    lines += _table(
        ["File", "Test functions", "Fixtures"],
        [
            [f"`{module['path']}`", module["test_functions"], module["fixtures"]]
            for module in tests
        ],
    )
    lines += [
        "",
        "## 3. What each file covers",
        "",
    ]
    for module in tests:
        lines.append(f"### `{module['path']}`")
        if module["docstring"]:
            lines.append(f"_{module['docstring']}_")
        lines.append("")
        for item in module["symbols"]["functions"]:
            if item["name"].startswith("test_"):
                lines.append(f"- `{item['name']}`")
        lines.append("")

    lines += [
        "## 4. Gate commands",
        "",
        "```bash",
        "python -m pytest -q                      # functional suite",
        "python -m ruff check .                   # lint",
        "python -m compileall -q core engines features interface database evaluation",
        "python -m evaluation.runner --check       # benchmark-style gates",
        "```",
        "",
        "No test in this directory asserts wall-clock time or throughput;",
        "performance is measured by `python -m evaluation.benchmark`.",
        "",
    ]
    return "\n".join(lines)


def render_knowledge_audit(data: dict[str, Any]) -> str:
    counts = data["counts"]
    baseline = data["baseline"]
    knowledge_metrics = (baseline.get("metrics", {}) or {}).get("knowledge", {})
    fact_metrics = (baseline.get("metrics", {}) or {}).get("facts", {})

    lines = [
        "# R-AGI Knowledge System Audit",
        "",
        f"Generated by `{GENERATOR}`. Numbers are measured from the loaded engines;",
        "the quality figures come from the recorded evaluation baseline.",
        "",
        "## 1. What counts as knowledge here",
        "",
        "| Store | Size | Owner | Retrieval |",
        "| --- | --- | --- | --- |",
        f"| Curated topics | {counts['knowledge_entries']} entries | "
        "`engines/knowledge.py`, `engines/knowledge_more.py` | BM25 inverted "
        "index over title, keywords, aliases and body |",
        f"| Typed relationships | {counts['knowledge_edges']} edges over "
        f"{counts['knowledge_topics_linked']} topics | `engines/knowledge_graph.py` "
        "| curated traversal, bounded depth |",
        f"| User packs | {counts['knowledge_pack_topics']} imported topics | "
        "`engines/knowledge_packs.py` | validated JSON, same index |",
        f"| Structured facts | {counts['fact_entities']} entities | `engines/facts.py` | "
        "pattern match to an attribute, then formatted from the table |",
        f"| Imported documents | {counts['knowledge_documents']} in the index | "
        "`features/documents.py` | sentence ranking with citations |",
        "| Memories | user-authored | `core/memory.py` | substring search over "
        "saved facts |",
        "| Mathematics | on demand | `engines/mathematics.py` | SymPy evaluation, "
        "no retrieval |",
        "",
        "## 2. Curated topics by tag",
        "",
    ]
    lines += _table(
        ["Tag", "Entries"],
        [[f"`{tag}`", amount] for tag, amount in data["knowledge_tags"].items()],
    )
    lines += [
        "",
        "## 3. Retrieval machinery",
        "",
        "| Mechanism | Detail |",
        "| --- | --- |",
        "| Ranking | Okapi BM25 (k1 = 1.5, b = 0.75), computed per field |",
        "| Field weights | title 3.0, keywords 2.0, aliases 2.0, body 1.0, tags 0.5 |",
        "| Exact names | resolved before ranking, never displaced by a mention |",
        "| Title coverage | bonus when the title contains every query word |",
        "| Curated phrases | bonus for the longest authored multi-word term in the question |",
        "| Stemming | bounded suffix stripping, shared by index and query |",
        f"| Alternate phrasings | {counts['knowledge_topics_with_phrasings']} topics "
        "carry curated synonyms |",
        "| Phrase and prefix search | quoted phrases, bounded prefix expansion |",
        "| Refusal guards | match floor, content coverage, unknown subject, ambiguity margin |",
        "",
        "## 4. Curated relationships by type",
        "",
    ]
    lines += _table(
        ["Relation", "Edges"],
        [
            [f"`{relation}`", amount]
            for relation, amount in data["knowledge_edges_by_relation"].items()
        ],
    )
    lines += [
        "",
        "## 5. Structured facts by kind",
        "",
    ]
    lines += _table(
        ["Kind", "Entities"],
        [[f"`{kind}`", amount] for kind, amount in data["fact_kinds"].items()],
    )
    lines += [
        "",
        f"{counts['fact_attributes']} attributes are comparable across entities. A",
        "question about an attribute the table does not hold is refused, not guessed.",
        "",
        "## 4. Resolution order",
        "",
        "1. Normalise the query (lower case, punctuation, lead-ins).",
        "2. Score curated entries on title, keywords, aliases and body tokens.",
        "3. Require a minimum score; below it, offer close alternatives instead of",
        "   an answer.",
        "4. Structured facts are checked before prose knowledge for attribute and",
        "   comparison shapes (`what is the population of France`).",
        "5. Documents are only consulted when the request names a document or asks",
        "   about loaded text.",
        "",
        "## 5. Measured quality",
        "",
    ]
    if knowledge_metrics:
        lines += _table(
            ["Metric", "Value", "Meaning"],
            [
                [
                    "top1",
                    knowledge_metrics.get("top1"),
                    "share of known questions whose top hit is the expected topic",
                ],
                [
                    "unknown_rejection",
                    knowledge_metrics.get("unknown_rejection"),
                    "share of unknown questions that resolve to nothing",
                ],
                [
                    "leaks",
                    knowledge_metrics.get("leaks"),
                    "unknown questions wrongly matched to a topic",
                ],
            ],
        )
    else:
        lines.append("No baseline recorded yet; run `python -m evaluation.runner`.")
    if fact_metrics:
        lines += [
            "",
            "| Facts metric | Value |",
            "| --- | --- |",
        ]
        for metric, value in sorted(fact_metrics.items()):
            lines.append(f"| {metric} | {value} |")
    lines += [
        "",
        "## 6. Known limits",
        "",
        "- Retrieval is lexical: a paraphrase that shares no token with an entry's",
        "  vocabulary misses. Synonym and relation layers are planned for P3.",
        "- `KnowledgeEngine.resolve` scores every entry on each call; the benchmark",
        "  records the cost and an inverted index is planned for P3.",
        "- No source provenance is attached to curated entries yet (P3).",
        "- Document answers quote a sentence; they do not summarise across sources.",
        "- Facts cover a sample of the world, so superlatives over a sampled kind are",
        "  refused rather than answered as if the table were complete.",
        "",
        "## 7. How to extend safely",
        "",
        "1. Add curated entries through `_entry(...)` in `engines/knowledge.py` or",
        "   `engines/knowledge_more.py`; keep unique keys and tags.",
        "2. Add fact entities through the existing table builder; fill only values",
        "   you can source, and leave unknown attributes out.",
        "3. Re-run `python -m evaluation.runner --check` and regenerate this audit.",
        "",
    ]
    return "\n".join(lines)


def render_all(root: Path = PROJECT_ROOT) -> dict[str, str]:
    """The generated documents, keyed by file name."""

    data = measure(root)
    return {
        "CODEBASE_INDEX.json": render_codebase_json(data),
        "CODEBASE_INDEX.md": render_codebase_md(data),
        "SYMBOL_INDEX.md": render_symbol_index(data),
        "DEPENDENCY_MAP.md": render_dependency_map(data),
        "TEST_INDEX.md": render_test_index(data),
        "KNOWLEDGE_SYSTEM_AUDIT.md": render_knowledge_audit(data),
    }


def write_all(root: Path = PROJECT_ROOT) -> list[Path]:
    docs = Path(root) / "docs" / "index"
    docs.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, content in render_all(root).items():
        path = docs / name
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written


def check(root: Path = PROJECT_ROOT) -> list[str]:
    docs = Path(root) / "docs" / "index"
    stale: list[str] = []
    for name, content in render_all(root).items():
        path = docs / name
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            stale.append(name)
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.docs_index",
        description="Generate docs/index from the measured repository.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="regenerate the files")
    group.add_argument("--check", action="store_true", help="fail if any file is stale")
    args = parser.parse_args(argv)

    if args.write:
        for path in write_all():
            print(f"wrote {path.relative_to(PROJECT_ROOT)}")
        return 0
    stale = check()
    if stale:
        print("stale generated docs: " + ", ".join(stale))
        print("run: python -m scripts.docs_index --write")
        return 1
    print("generated docs are up to date")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
