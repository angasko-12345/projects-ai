"""Tests for the Codebase Archaeologist: read-only, deterministic, honest labels.

The repository it analyses in these tests is this repository, so a pass means the
tool agrees with the code it is shipped in.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from features.codeintel import (
    CodeintelService,
    ModuleIndex,
    build_graph,
    cycle_is_real,
    discover,
    find,
    find_cycles,
    impact_of,
    index_files,
    proposal_text,
    structure,
)
from features.codeintel.discover import ALLOWED_ROOTS
from features.codeintel.heuristics import Finding
from features.codeintel.query import PatchRequest, patch_answer, patch_request, resolve_module
from features.codeintel.service import matching_modules

REPOSITORY = Path(__file__).resolve().parent.parent


def _write(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _fixture_repository(root: Path) -> Path:
    _write(
        root,
        "core/a.py",
        """
        from core import b


        def alpha(value):
            total = 0
            for item in value:
                total += item
            return total
        """,
    )
    _write(
        root,
        "core/b.py",
        """
        from core.a import alpha


        def beta(value):
            total = 0
            for item in value:
                total += item
            return total
        """,
    )
    _write(
        root,
        "core/lonely.py",
        """
        def never_called(flag):
            if flag:
                return 1
            return 0
        """,
    )
    _write(
        root,
        "tests/test_a.py",
        """
        from core import a


        def test_alpha():
            assert a.alpha([]) == 0
        """,
    )
    return root


def _indexes(root: Path):
    return index_files(discover(root).modules)


# -- discovery -----------------------------------------------------------
def test_discovery_stops_at_the_allow_list(tmp_path: Path) -> None:
    _write(tmp_path, "core/kept.py", "x = 1\n")
    _write(tmp_path, "data/ignored.py", "x = 1\n")
    _write(tmp_path, "notes.py", "x = 1\n")
    found = {module.relative for module in discover(tmp_path).modules}
    assert found == {"core/kept.py"}
    assert "data" not in {module.relative.split("/")[0] for module in discover(tmp_path).modules}


def test_discovery_is_sorted_and_flags_tests(tmp_path: Path) -> None:
    _write(tmp_path, "core/z.py", "x = 1\n")
    _write(tmp_path, "core/a.py", "x = 1\n")
    _write(tmp_path, "tests/test_z.py", "x = 1\n")
    modules = discover(tmp_path).modules
    assert [module.relative for module in modules] == [
        "core/a.py",
        "core/z.py",
        "tests/test_z.py",
    ]
    assert [module.is_test for module in modules] == [False, False, True]


def test_a_missing_root_is_an_error_not_an_empty_repository(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        discover(tmp_path / "nope")


def test_the_allow_list_does_not_include_the_data_directory() -> None:
    assert "data" not in ALLOWED_ROOTS


# -- the index -----------------------------------------------------------
def test_symbols_carry_line_ranges(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    index = index_files(discover(tmp_path).modules)
    alpha = next(i for i in index if i.relative == "core/a.py")
    symbol = alpha.symbol("alpha")
    assert symbol is not None
    assert symbol.kind == "function"
    assert symbol.end_lineno >= symbol.lineno


def test_a_file_that_does_not_parse_is_kept_with_its_error(tmp_path: Path) -> None:
    _write(tmp_path, "core/broken.py", "def broken(:\n")
    index = index_files(discover(tmp_path).modules)[0]
    assert index.error.startswith("SyntaxError")


def test_relative_imports_are_not_resolved_into_false_edges(tmp_path: Path) -> None:
    _write(tmp_path, "core/a.py", "from . import b\n")
    _write(tmp_path, "core/b.py", "x = 1\n")
    graph = build_graph(_indexes(tmp_path))
    assert graph.edges["core/a.py"] == ()


# -- imports -------------------------------------------------------------
def test_the_import_graph_resolves_in_repository_names(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    graph = build_graph(_indexes(tmp_path))
    assert "core/b.py" in graph.dependencies("core/a.py")
    assert "core/a.py" in graph.dependencies("core/b.py")
    assert "core/a.py" in graph.dependents("core/b.py")


def test_a_reported_cycle_is_a_real_walk(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    graph = build_graph(_indexes(tmp_path))
    cycles = find_cycles(graph.edges)
    assert cycles == (("core/a.py", "core/b.py"),)
    assert all(cycle_is_real(cycle, graph.edges) for cycle in cycles)


def test_a_straight_line_has_no_cycles(tmp_path: Path) -> None:
    _write(tmp_path, "core/a.py", "from core import b\n")
    _write(tmp_path, "core/b.py", "x = 1\n")
    assert find_cycles(build_graph(_indexes(tmp_path)).edges) == ()


def test_a_cycle_that_is_not_an_edge_is_rejected() -> None:
    assert cycle_is_real(("a", "b"), {"a": ("c",)}) is False


# -- findings ------------------------------------------------------------
def test_duplicate_bodies_are_reported_as_definite(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    indexes = _indexes(tmp_path)
    findings = find(indexes, build_graph(indexes))
    duplicates = [finding for finding in findings if finding.kind == "duplicate_body"]
    assert duplicates and duplicates[0].certainty == "definite"
    assert "core/a.py" in duplicates[0].modules


def test_tiny_bodies_are_not_called_duplicates(tmp_path: Path) -> None:
    _write(tmp_path, "core/a.py", "def one():\n    return 1\n")
    _write(tmp_path, "core/b.py", "def two():\n    return 1\n")
    indexes = _indexes(tmp_path)
    findings = find(indexes, build_graph(indexes))
    assert not [finding for finding in findings if finding.kind == "duplicate_body"]


def test_dead_code_and_missing_test_are_labelled_heuristic(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    indexes = _indexes(tmp_path)
    findings = find(indexes, build_graph(indexes))
    dead = [f for f in findings if f.kind == "dead_code_candidate"]
    untested = [f for f in findings if f.kind == "missing_test"]
    assert dead and dead[0].certainty == "heuristic"
    assert untested and untested[0].certainty == "heuristic"
    assert {module for f in untested for module in f.modules} >= {"core/lonely.py"}


def test_a_module_with_a_real_test_is_not_reported_untested(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    indexes = _indexes(tmp_path)
    findings = find(indexes, build_graph(indexes))
    reported = {module for f in findings if f.kind == "missing_test" for module in f.modules}
    assert "core/a.py" not in reported


# -- impact and proposals ------------------------------------------------
def test_impact_lists_importers_and_transitive_importers(tmp_path: Path) -> None:
    _write(tmp_path, "core/base.py", "x = 1\n")
    _write(tmp_path, "core/mid.py", "from core import base\n")
    _write(tmp_path, "core/top.py", "from core import mid\n")
    graph = build_graph(_indexes(tmp_path))
    impact = impact_of("core/base.py", graph)
    assert impact.importers == ("core/mid.py",)
    assert impact.transitive_importers == ("core/top.py",)


def test_a_proposal_is_patch_text_and_is_never_applied(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    indexes = _indexes(tmp_path)
    lonely = next(index for index in indexes if index.relative == "core/lonely.py")
    finding = Finding(
        kind="dead_code_candidate",
        certainty="heuristic",
        detail="no other module names it",
        modules=("core/lonely.py",),
        symbols=("never_called",),
    )
    text = proposal_text(finding, lonely)
    assert text.startswith("# Proposed patch")
    assert "--- a/core/lonely.py" in text
    assert "-def never_called" in text
    # The repository is untouched.
    assert "never_called" in (tmp_path / "core/lonely.py").read_text(encoding="utf-8")


def test_a_duplicate_finding_gets_no_automatic_patch(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    lonely = next(i for i in _indexes(tmp_path) if i.relative == "core/lonely.py")
    finding = Finding(kind="duplicate_body", certainty="definite", detail="same body")
    assert "No automatic patch" in proposal_text(finding, lonely)


# -- the service ---------------------------------------------------------
def test_self_analysis_is_deterministic_byte_for_byte(tmp_path: Path) -> None:
    service = CodeintelService(REPOSITORY, output_directory=tmp_path / "data" / "codeintel")
    first = service.analyze()
    second = service.analyze()
    assert first.render() == second.render()
    assert first.fingerprint() == second.fingerprint()
    assert first.counts() == second.counts()


def test_self_analysis_reports_real_cycles(tmp_path: Path) -> None:
    report = CodeintelService(
        REPOSITORY, output_directory=tmp_path / "data" / "codeintel"
    ).analyze()
    assert report.cycles_verified()
    assert report.counts()["parse_errors"] == 0


def test_the_report_has_no_timestamps_or_absolute_paths(tmp_path: Path) -> None:
    report = CodeintelService(
        REPOSITORY, output_directory=tmp_path / "data" / "codeintel"
    ).analyze()
    text = report.render()
    assert str(REPOSITORY) not in text
    assert "C:\\" not in text and "/Users/" not in text
    for hour in ("T00:", "T12:", "Z\n"):
        assert hour not in text


def test_saving_writes_only_the_two_report_files(tmp_path: Path) -> None:
    service = CodeintelService(REPOSITORY, output_directory=tmp_path / "data" / "codeintel")
    report = service.analyze()
    markdown, structured = service.save(report)
    assert markdown.name == "report.md" and structured.name == "report.json"
    written = {path.name for path in markdown.parent.iterdir()}
    assert written == {"report.md", "report.json"}
    assert markdown.read_text(encoding="utf-8") == report.render()


def test_saving_outside_the_data_directory_is_refused(tmp_path: Path) -> None:
    service = CodeintelService(REPOSITORY, output_directory=tmp_path / "elsewhere")
    report = service.analyze()
    with pytest.raises(ValueError):
        service.save(report)


def _service(root: Path, tmp_path: Path) -> CodeintelService:
    return CodeintelService(root, output_directory=tmp_path / "data" / "codeintel")


def test_the_service_exposes_impact_by_module(tmp_path: Path) -> None:
    _write(tmp_path, "core/base.py", "x = 1\n")
    _write(tmp_path, "core/mid.py", "from core import base\n")
    _write(tmp_path, "core/top.py", "from core import mid\n")
    service = _service(tmp_path, tmp_path / "out")
    service.analyze()
    impact = service.impact("core/base.py")
    assert impact.importers == ("core/mid.py",)
    assert impact.transitive_importers == ("core/top.py",)
    assert service.impact("core/top.py").reach == 0


def test_impact_needs_an_analysis_first(tmp_path: Path) -> None:
    service = _service(tmp_path, tmp_path / "out")
    with pytest.raises(ValueError):
        service.impact("core/a.py")
    with pytest.raises(ValueError):
        service.proposals("core/a.py")


def test_the_service_proposes_a_patch_for_a_dead_code_candidate(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    service = _service(tmp_path, tmp_path / "out")
    service.analyze()
    patches = service.proposals("core/lonely.py")
    assert patches and patches[0].startswith("# Proposed patch")
    assert "-def never_called" in patches[0]
    assert "never_called" in (tmp_path / "core/lonely.py").read_text(encoding="utf-8")


def test_the_service_proposes_nothing_for_findings_that_need_a_decision(
    tmp_path: Path,
) -> None:
    """Duplicate bodies are definite findings, but a patch would be a guess."""

    _fixture_repository(tmp_path)
    service = _service(tmp_path, tmp_path / "out")
    service.analyze()
    patches = service.proposals()
    assert patches
    assert all(patch.startswith("# Proposed patch") for patch in patches)
    duplicate_modules = {
        finding.modules[0]
        for finding in service.last.report.findings
        if finding.kind == "duplicate_body"
    }
    for module in duplicate_modules:
        assert service.proposals(module) == ()


def test_the_service_never_imports_the_code_it_analyses(tmp_path: Path) -> None:
    _write(tmp_path, "core/boom.py", "raise SystemExit('should never run')\n")
    report = CodeintelService(tmp_path, output_directory=tmp_path / "data" / "codeintel").analyze()
    assert report.counts()["modules"] == 1


def test_structures_expose_classes_and_functions(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "core/mixed.py",
        """
        class Thing:
            def method(self):
                return 1


        def helper():
            return 2
        """,
    )
    rows = structure(_indexes(tmp_path))
    assert rows[0].classes == ("Thing",)
    assert rows[0].functions == ("helper",)


# -- filtering the module picker ----------------------------------------
def test_the_module_filter_matches_a_fragment_of_the_path() -> None:
    modules = ("core/answer.py", "core/router.py", "engines/knowledge.py")
    assert matching_modules(modules, "core/") == ("core/answer.py", "core/router.py")
    assert matching_modules(modules, "answer") == ("core/answer.py",)
    assert matching_modules(modules, "KNOW") == ("engines/knowledge.py",)


def test_the_module_filter_keeps_the_original_order() -> None:
    modules = ("interface/code.py", "core/brain.py", "design/components/inputs.py")
    assert matching_modules(modules, ".py") == modules


def test_a_blank_module_filter_matches_everything_and_a_miss_matches_nothing() -> None:
    modules = ("core/answer.py", "core/brain.py")
    assert matching_modules(modules, "") == modules
    assert matching_modules(modules, "   ") == modules
    assert matching_modules(modules, "ztml") == ()


# -- the chat-side patch request ----------------------------------------
@pytest.mark.parametrize(
    ("text", "module"),
    (
        ("show the proposed patch for core/feedback.py", "core/feedback.py"),
        ("patch for core/feedback.py", "core/feedback.py"),
        ("what patch would you suggest for core.feedback", "core.feedback"),
        ("dead code in engines/knowledge.py", "engines/knowledge.py"),
        ("show me the patch to utils.py", "utils.py"),
    ),
)
def test_patch_requests_are_recognised(text: str, module: str) -> None:
    request = patch_request(text)
    assert request is not None
    assert request.module == module


@pytest.mark.parametrize(
    "text",
    (
        "what is a patch of land",
        "how do I patch a tyre",
        "show me the code for core/feedback.py",
        "what is a dead code base",
        "",
    ),
)
def test_other_questions_are_not_patch_requests(text: str) -> None:
    assert patch_request(text) is None


def test_a_module_resolves_from_path_package_or_unique_basename(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    analysis = _service(tmp_path, tmp_path / "out").ensure()
    assert resolve_module(analysis, "core/a.py")[0] == "core/a.py"
    assert resolve_module(analysis, "core.a")[0] == "core/a.py"
    assert resolve_module(analysis, "lonely.py")[0] == "core/lonely.py"
    assert resolve_module(analysis, "missing.py") == (None, ())


def test_an_ambiguous_basename_lists_the_candidates(tmp_path: Path) -> None:
    _write(tmp_path, "core/util.py", "x = 1\n")
    _write(tmp_path, "engines/util.py", "x = 1\n")
    analysis = _service(tmp_path, tmp_path / "out").ensure()
    module, candidates = resolve_module(analysis, "util.py")
    assert module is None
    assert candidates == ("core/util.py", "engines/util.py")
    answer = patch_answer(analysis, PatchRequest("util.py"))
    assert answer.kind == "ambiguous"
    assert "core/util.py" in answer.text and "engines/util.py" in answer.text


def test_a_module_without_a_candidate_gets_a_plain_no(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    analysis = _service(tmp_path, tmp_path / "out").ensure()
    answer = patch_answer(analysis, PatchRequest("core/a.py"))
    assert answer.kind == "none"
    assert "No proposed patch" in answer.text


def test_a_module_outside_the_allow_list_is_refused(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    analysis = _service(tmp_path, tmp_path / "out").ensure()
    answer = patch_answer(analysis, PatchRequest("data/secret.py"))
    assert answer.kind == "unknown"
    assert "do not analyse" in answer.text


def test_a_dead_code_candidate_gets_the_same_diff_as_the_page(tmp_path: Path) -> None:
    _fixture_repository(tmp_path)
    service = _service(tmp_path, tmp_path / "out")
    analysis = service.ensure()
    answer = patch_answer(analysis, PatchRequest("core/lonely.py"))
    assert answer.kind == "patch"
    assert answer.module == "core/lonely.py"
    assert "read-only, never applied" in answer.text
    assert "--- a/core/lonely.py" in answer.text
    assert "-def never_called" in answer.text
    assert service.proposals("core/lonely.py")[0].strip() in answer.text


def test_the_chat_answers_a_patch_request_without_touching_the_file(brain) -> None:
    analysis = brain.services.analyst.ensure()
    module = next(
        candidate
        for candidate in analysis.modules()
        if analysis.findings_for(candidate, kind="dead_code_candidate")
    )
    target = REPOSITORY / module
    before = target.read_bytes()
    reply = brain.respond(
        f"show the proposed patch for {module}", brain.db.create_conversation().id
    )
    assert reply.kind == "knowledge"
    assert reply.meta["patch_applied"] is False
    assert reply.meta["patch_module"] == module
    assert "read-only, never applied" in reply.text
    assert "```diff" in reply.text
    assert target.read_bytes() == before


def test_the_chat_says_no_when_a_module_has_nothing_to_patch(brain) -> None:
    reply = brain.respond(
        "show the proposed patch for core/answer.py",
        brain.db.create_conversation().id,
    )
    assert "No proposed patch" in reply.text or "do not analyse" in reply.text


def test_an_index_keeps_definitions_sorted_by_line(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "core/order.py",
        "def second():\n    return 2\n\n\ndef first():\n    return 1\n",
    )
    index: ModuleIndex = _indexes(tmp_path)[0]
    assert [symbol.name for symbol in index.symbols] == ["second", "first"]
