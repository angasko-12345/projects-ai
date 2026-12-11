"""Functional evaluation runner for R-AGI (P0).

Runs the datasets declared in `evaluation/datasets/manifest.json` against the
real engines and the real `Brain`, compares each metric with the manifest gate
and (optionally) a recorded baseline, then writes a JSON report and a Markdown
companion.

    python -m evaluation.runner --mode functional --suite all \
        --report data/eval/report.json --md data/eval/report.md \
        --baseline evaluation/baselines/p1.json --check

Functional only: nothing here measures wall-clock time, and no unit test reads
the numbers this produces. Latency lives in `evaluation.benchmark`.

Exit codes: 0 when every suite passes, 1 when a gate fails or a metric regressed
against the baseline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evaluation import metrics as metric_helpers
from evaluation.report import (
    baseline_payload,
    build_report,
    dataset_state,
    fingerprint,
    load_jsonl,
    load_manifest,
    write_json,
    write_markdown,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_REPORT = PROJECT_ROOT / "data" / "eval" / "report.json"
DEFAULT_MARKDOWN = PROJECT_ROOT / "data" / "eval" / "report.md"
#: The newest recorded baseline. Older phases stay on disk and are passed
#: explicitly with `--baseline` when a historical comparison is wanted.
DEFAULT_BASELINE = PROJECT_ROOT / "evaluation" / "baselines" / "p4.json"

#: Metrics where a larger value is worse. A comparison that assumes "higher is
#: better" for everything records a rise in these as an improvement, which is
#: exactly how a leak or an unsound conclusion regresses invisibly. These are
#: the metrics the manifest gates with ``max`` rather than ``min``.
LOWER_IS_BETTER = frozenset(
    {
        "contradictions",
        "fabricated_edges",
        "leaks",
        "unsafe_accepted",
        "unsound_conclusions",
    }
)
#: Golden replies for the parity corpus. Captured once, from the implementation
#: that the refactor must not change; never regenerated to silence a failure.
DEFAULT_PARITY = PROJECT_ROOT / "evaluation" / "baselines" / "parity.json"

#: The upgrade run's own golden file. The 177-case P1 corpus above is immutable;
#: routes added later are pinned here instead of in it.
DEFAULT_UPGRADE_PARITY = (
    PROJECT_ROOT / "evaluation" / "baselines" / "upgrade_parity.json"
)

#: A document the parity corpus can import without touching the filesystem
#: outside the harness's temporary directory.
PARITY_DOCUMENT_NAME = "gravity_notes.txt"
PARITY_DOCUMENT_TEXT = (
    "Gravity is the attraction between masses. It keeps planets in orbit around "
    "stars. Newton described gravity with an inverse-square law. Einstein reframed "
    "it as the curvature of spacetime. Gravitational waves were detected directly "
    "in 2015. Gravity is the weakest of the four fundamental forces."
)

#: Fixed seed recorded in every report. R-AGI draws no random numbers in a turn;
#: the value exists so a future seeded style surface is still reproducible.
SEED = 0


@dataclass(slots=True)
class SuiteResult:
    """One suite's outcome, in the shape the report expects."""

    name: str
    cases: int
    metrics: dict[str, Any] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    gate_failures: list[str] = field(default_factory=list)
    #: A frozen holdout is declared in the manifest but not run on a normal pass.
    held_out: bool = False

    @property
    def status(self) -> str:
        if self.held_out:
            return "held_out"
        return "pass" if not self.gate_failures else "fail"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "cases": self.cases,
            "metrics": self.metrics,
            "failures": self.failures,
            "gate_failures": self.gate_failures,
        }


# -- suite helpers -----------------------------------------------------------
def _feature_flags() -> dict[str, Any]:
    """`config.FEATURES` once it exists (P1); empty until then."""

    try:
        import config
    except Exception:  # pragma: no cover - config is always importable in tests
        return {}
    flags = getattr(config, "FEATURES", None)
    return dict(flags) if isinstance(flags, dict) else {}


def _thresholds(manifest: dict[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for suite, gates in manifest.get("gates", {}).items():
        for metric, rule in gates.items():
            flat[f"{suite}.{metric}"] = rule.get("min", rule.get("max"))
    return flat


def _apply_gates(
    result: SuiteResult, gates: dict[str, dict[str, Any]]
) -> SuiteResult:
    for metric, rule in gates.items():
        value = result.metrics.get(metric)
        if value is None:
            result.gate_failures.append(f"{metric} was not measured")
            continue
        if "min" in rule and float(value) + 1e-12 < float(rule["min"]):
            result.gate_failures.append(
                f"{metric} = {value} is below the gate {rule['min']}"
            )
        if "max" in rule and float(value) > float(rule["max"]) + 1e-12:
            result.gate_failures.append(
                f"{metric} = {value} is above the gate {rule['max']}"
            )
    return result


# -- suites ------------------------------------------------------------------
def run_intent(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    from core.intent import IntentClassifier

    classifier = IntentClassifier()
    result = SuiteResult("intent", 0)
    hits = 0
    for case in cases:
        result.cases += 1
        match = classifier.classify(case["input"])
        expected = case.get("expect", {})
        wanted = expected.get("intent")
        unwanted = expected.get("intent_not")
        ok = True
        if wanted is not None and match.intent.value != wanted:
            ok = False
            result.failures.append(
                f"{case['id']}: {case['input']!r} -> {match.intent.value}, "
                f"expected {wanted}"
            )
        if unwanted is not None and match.intent.value == unwanted:
            ok = False
            result.failures.append(
                f"{case['id']}: {case['input']!r} -> {match.intent.value}, "
                f"expected anything but {unwanted}"
            )
        hits += int(ok)
    result.metrics["top1"] = metric_helpers.accuracy(hits, result.cases)
    return result


def run_knowledge(cases_path: Path) -> SuiteResult:
    from engines.knowledge import KnowledgeEngine

    payload = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    engine = KnowledgeEngine()
    result = SuiteResult("knowledge", 0)

    known = payload.get("known", [])
    hits = 0
    for item in known:
        result.cases += 1
        lookup = engine.resolve(item["query"])
        title = lookup.entry.title if lookup.entry else None
        if title == item["expected"]:
            hits += 1
        else:
            result.failures.append(
                f"{item['query']!r}: expected {item['expected']!r}, got {title!r}"
            )
    result.metrics["top1"] = metric_helpers.accuracy(hits, len(known))

    unknown = payload.get("unknown", [])
    rejected = 0
    for query in unknown:
        result.cases += 1
        lookup = engine.resolve(query)
        if lookup.entry is None:
            rejected += 1
        else:
            result.failures.append(
                f"{query!r}: unknown question leaked to {lookup.entry.title!r}"
            )
    result.metrics["unknown_rejection"] = metric_helpers.rate(rejected, len(unknown))
    result.metrics["leaks"] = len(unknown) - rejected
    return result


def run_knowledge_paraphrase(
    cases: Iterable[dict[str, Any]],
    name: str = "knowledge_paraphrase",
) -> SuiteResult:
    """Resolve questions phrased differently from the curated wording (P3)."""

    from engines.knowledge import KnowledgeEngine

    engine = KnowledgeEngine()
    result = SuiteResult(name, 0)
    hits = 0
    for case in cases:
        result.cases += 1
        lookup = engine.resolve(case["query"])
        title = lookup.entry.title if lookup.entry else None
        if title == case["expected"]:
            hits += 1
        else:
            result.failures.append(
                f"{case['id']}: {case['query']!r} expected {case['expected']!r}, "
                f"got {title!r}"
            )
    result.metrics["accuracy"] = metric_helpers.accuracy(hits, result.cases)
    result.metrics["answered"] = hits
    return result


def run_knowledge_relations(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    """Relationship questions answered only from curated, verifiable edges (U2).

    Two metrics matter more than accuracy here:

    * ``fabricated_edges`` counts any returned edge that is not literally a row in
      ``engines/knowledge_graph.py``. It must be zero; a non-zero value is a
      fabricated relationship, not a bad score.
    * ``refusal_correctness`` covers the questions whose honest answer is "no
      curated relationship exists".
    """

    from engines.knowledge import KnowledgeEngine
    from engines.knowledge_graph import KnowledgeGraph
    from engines.relations import RelationshipEngine

    graph = KnowledgeGraph()
    engine = RelationshipEngine(graph, KnowledgeEngine(graph=graph))
    known_edges = {edge.describe() for edge in graph.edges}

    result = SuiteResult("knowledge_relations", 0)
    answer_cases = answer_hits = refusal_cases = refusal_hits = 0
    fabricated = 0
    for case in cases:
        result.cases += 1
        expected = case.get("expect", {})
        answer = engine.answer(case["query"])
        kind = answer.kind if answer is not None else None
        edges = list(answer.meta.get("edges", [])) if answer is not None else []
        invented = [edge for edge in edges if edge not in known_edges]
        if invented:
            fabricated += len(invented)
            result.failures.append(
                f"{case['id']}: fabricated edge(s) {invented!r}"
            )
        wanted_kind = expected.get("kind")
        if wanted_kind == "answers":
            answer_cases += 1
            missing = [
                edge
                for edge in expected.get("edges_include", [])
                if edge not in edges
            ]
            if kind == "answers" and not missing and not invented:
                answer_hits += 1
            else:
                result.failures.append(
                    f"{case['id']}: {case['query']!r} -> kind={kind!r}, "
                    f"missing edges {missing!r}"
                )
        else:
            refusal_cases += 1
            if kind == wanted_kind:
                refusal_hits += 1
            else:
                result.failures.append(
                    f"{case['id']}: {case['query']!r} -> kind={kind!r}, "
                    f"expected {wanted_kind!r} (an honest refusal)"
                )
    result.metrics["answer_correctness"] = metric_helpers.rate(
        answer_hits, answer_cases
    )
    result.metrics["refusal_correctness"] = metric_helpers.rate(
        refusal_hits, refusal_cases
    )
    result.metrics["fabricated_edges"] = fabricated
    return result


def run_reasoning(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    """Derivation correctness, refusals and premise fidelity (U6).

    Three metrics, and the last one is the guard against a confident engine:

    * ``derivation_accuracy`` - did a case that should derive, derive?
    * ``refusal_correctness`` - did a case with no premises refuse?
    * ``unsound_conclusions`` - a derivation produced where none was warranted,
      or a premise that is not a fact in the store. It must be zero.
    """

    from engines.facts import FactEngine
    from engines.knowledge_graph import KnowledgeGraph
    from engines.reasoning import ReasoningEngine

    graph = KnowledgeGraph()
    engine = ReasoningEngine(graph, FactEngine())
    store_keys = {fact.key() for fact in engine.store.all()}

    result = SuiteResult("reasoning", 0)
    derived_cases = derived_hits = refusal_cases = refusal_hits = 0
    unsound = 0
    for case in cases:
        result.cases += 1
        expected = case.get("expect", {})
        answer = engine.answer(case["query"])
        kind = answer.kind if answer is not None else None
        wanted = expected.get("kind")
        text = answer.text if answer is not None else ""

        if answer is not None:
            for derivation in answer.derivations:
                for premise in derivation.premises:
                    if premise.key() not in store_keys:
                        unsound += 1
                        result.failures.append(
                            f"{case['id']}: premise {premise.describe()!r} is not a "
                            "fact in the store"
                        )

        if wanted == "derived":
            derived_cases += 1
            missing = [word for word in expected.get("contains", []) if word not in text]
            wanted_rule = expected.get("rule")
            rule_ok = wanted_rule is None or wanted_rule in text or (
                answer is not None and any(d.rule == str(wanted_rule) for d in answer.derivations)
            )
            premises_ok = True
            minimum = expected.get("premises_at_least")
            if minimum is not None:
                premises_ok = answer is not None and len(answer.premises) >= int(minimum)
            if kind == "derived" and not missing and rule_ok and premises_ok:
                derived_hits += 1
            else:
                result.failures.append(
                    f"{case['id']}: {case['query']!r} -> kind={kind!r}, "
                    f"missing={missing!r}, rule_ok={rule_ok}"
                )
        else:
            refusal_cases += 1
            if kind == wanted:
                refusal_hits += 1
            else:
                if kind == "derived":
                    unsound += 1
                result.failures.append(
                    f"{case['id']}: {case['query']!r} -> kind={kind!r}, "
                    f"expected {wanted!r}"
                )
    result.metrics["derivation_accuracy"] = metric_helpers.rate(
        derived_hits, derived_cases
    )
    result.metrics["refusal_correctness"] = metric_helpers.rate(
        refusal_hits, refusal_cases
    )
    result.metrics["unsound_conclusions"] = unsound
    return result


def run_knowledge_adversarial(
    cases: Iterable[dict[str, Any]],
) -> SuiteResult:
    """Unknown questions that look answerable must stay refused (P3)."""

    from engines.knowledge import KnowledgeEngine

    engine = KnowledgeEngine()
    result = SuiteResult("knowledge_adversarial", 0)
    refused = 0
    for case in cases:
        result.cases += 1
        lookup = engine.resolve(case["query"])
        if lookup.entry is None:
            refused += 1
        else:
            result.failures.append(
                f"{case['id']}: {case['query']!r} leaked to {lookup.entry.title!r} "
                f"({case.get('why', 'no note')})"
            )
    result.metrics["refusal"] = metric_helpers.rate(refused, result.cases)
    result.metrics["leaks"] = result.cases - refused
    return result


def run_facts(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    from engines.facts import FactEngine

    engine = FactEngine()
    result = SuiteResult("facts", 0)
    answerable = answerable_hits = refusals = refusal_hits = 0
    for case in cases:
        result.cases += 1
        expected = case.get("expect", {})
        answer = engine.answer(case["input"])
        if expected.get("refused"):
            refusals += 1
            if answer is None:
                refusal_hits += 1
            else:
                result.failures.append(
                    f"{case['id']}: {case['input']!r} should be refused, answered "
                    f"{answer!r}"
                )
            continue
        answerable += 1
        if answer is None:
            result.failures.append(
                f"{case['id']}: {case['input']!r} returned no answer"
            )
            continue
        missing = [
            fragment for fragment in expected.get("contains", []) if fragment not in answer
        ]
        if missing:
            result.failures.append(
                f"{case['id']}: {case['input']!r} missing {missing}"
            )
        else:
            answerable_hits += 1
    result.metrics["answer_correctness"] = metric_helpers.rate(
        answerable_hits, answerable
    )
    result.metrics["refusal_correctness"] = metric_helpers.rate(
        refusal_hits, refusals
    )
    return result


def run_documents(cases_path: Any) -> SuiteResult:
    """Retrieval over an authored corpus, with the citation checked.

    The corpus lives in the dataset so the expected document and page can be
    written by hand. Nothing here asks the retriever what the answer should be:
    a case passes only when the top passage comes from the declared document,
    sits on the declared page (PDF page breaks included) and contains the
    declared wording. Refusals must return no passage at all rather than a
    weak match, which is what the ``floor_ratio`` guard is for.
    """

    from features.documents import CorpusDocument, rank_passages, split_passages

    if isinstance(cases_path, (str, Path)):
        payload = json.loads(Path(cases_path).read_text(encoding="utf-8"))
    else:
        payload = cases_path
    documents = [
        CorpusDocument(index, item["name"], item["kind"], item["text"])
        for index, item in enumerate(payload.get("documents", []), start=1)
    ]
    passages = [passage for document in documents for passage in split_passages(document)]

    result = SuiteResult("documents", 0)
    retrieval_hits = citation_hits = refusal_cases = refusal_hits = 0
    for case in payload.get("cases", []):
        result.cases += 1
        expected = case.get("expect", {})
        ranked = rank_passages(passages, case["query"], limit=3)

        if expected.get("refused"):
            refusal_cases += 1
            if ranked:
                result.failures.append(
                    f"{case['id']}: {case['query']!r} matched "
                    f"{ranked[0].citation} instead of refusing"
                )
            else:
                refusal_hits += 1
            continue

        if not ranked:
            result.failures.append(
                f"{case['id']}: {case['query']!r} returned no passage, "
                f"expected {expected.get('document')}"
            )
            continue
        top = ranked[0]
        problems: list[str] = []
        if top.document_name != expected.get("document"):
            problems.append(
                f"document {top.document_name!r} != {expected.get('document')!r}"
            )
        wanted_page = expected.get("page")
        if wanted_page is not None and top.page != wanted_page:
            problems.append(f"page {top.page} != {wanted_page}")
        if expected.get("contains") and expected["contains"] not in top.text:
            problems.append(f"passage is missing {expected['contains']!r}")
        if expected.get("document") and expected["document"] not in top.citation:
            problems.append(f"citation {top.citation!r} omits the document name")
        if wanted_page is not None and f"page {wanted_page}" not in top.citation:
            problems.append(f"citation {top.citation!r} omits the page number")
        if problems:
            result.failures.append(
                f"{case['id']}: {case['query']!r} -> {top.citation}: "
                + "; ".join(problems)
            )
            continue
        retrieval_hits += 1
        citation_hits += 1

    answered = result.cases - refusal_cases
    result.metrics["retrieval_accuracy"] = metric_helpers.rate(retrieval_hits, answered)
    result.metrics["citation_accuracy"] = metric_helpers.rate(citation_hits, answered)
    result.metrics["refusal_correctness"] = metric_helpers.rate(
        refusal_hits, refusal_cases
    )
    return result


def run_logic(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    from engines.facts import FactEngine
    from engines.knowledge_graph import KnowledgeGraph
    from engines.reasoning import ReasoningEngine

    engine = ReasoningEngine(KnowledgeGraph(), FactEngine())
    result = SuiteResult("logic", 0)
    correct = 0
    for case in cases:
        result.cases += 1
        expected = case.get("expect", {})
        answer = engine.answer(case["input"])
        if answer is None:
            result.failures.append(
                f"{case['id']}: {case['input']!r} was not recognised"
            )
            continue
        ok = answer.kind == expected.get("kind")
        if ok:
            ok = all(fragment in answer.text for fragment in expected.get("contains", []))
        if ok:
            correct += 1
        else:
            result.failures.append(
                f"{case['id']}: {case['input']!r} -> {answer.kind}: {answer.text!r}"
            )
    result.metrics["answer_correctness"] = metric_helpers.rate(correct, result.cases)
    result.metrics.update(engine.metrics())
    return result


def run_math(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    from engines.mathematics import MathEngine, MathError

    engine = MathEngine()
    result = SuiteResult("math", 0)
    answerable = correct = unsafe_accepted = 0
    for case in cases:
        result.cases += 1
        expected = case.get("expect", {})
        try:
            outcome = engine.calculate(case["input"])
        except MathError:
            if expected.get("refused"):
                continue
            # A refusal on a should-answer case is a wrong answer and belongs
            # in the denominator: dropping it let correctness read 1.0 while
            # the suite had already recorded a failure.
            answerable += 1
            result.failures.append(
                f"{case['id']}: {case['input']!r} was refused but should answer"
            )
            continue
        if expected.get("refused"):
            unsafe_accepted += 1
            result.failures.append(
                f"{case['id']}: unsafe input {case['input']!r} was accepted "
                f"({outcome.answer!r})"
            )
            continue
        answerable += 1
        answer = outcome.answer
        wanted = expected.get("answer")
        contains = expected.get("contains", [])
        ok = True
        if wanted is not None:
            ok = answer == wanted or answer.startswith(f"{wanted} = ")
        if ok and contains:
            ok = all(fragment in answer for fragment in contains)
        if ok:
            correct += 1
        else:
            result.failures.append(
                f"{case['id']}: {case['input']!r} -> {answer!r}, expected {wanted or contains}"
            )
    result.metrics["correctness"] = metric_helpers.rate(correct, answerable)
    result.metrics["unsafe_accepted"] = unsafe_accepted
    return result


class _BrainHarness:
    """A throwaway Brain inside a temporary data directory."""

    def __init__(self, root: Path | None = None) -> None:
        from core.brain import Brain
        from database.database import Database

        self._temp: tempfile.TemporaryDirectory[str] | None = None
        if root is None:
            self._temp = tempfile.TemporaryDirectory(prefix="r-agi-eval-")
            root = Path(self._temp.name)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = Database(self.root / "eval.sqlite3")
        self.brain = Brain(self.database, plot_dir=self.root / "plots")

    def conversation(self) -> str:
        return self.database.create_conversation("evaluation").id

    def close(self) -> None:
        self.database.close()
        if self._temp is not None:
            self._temp.cleanup()

    def __enter__(self) -> _BrainHarness:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()


def _check_reply(reply: Any, expected: dict[str, Any], label: str) -> list[str]:
    problems: list[str] = []
    text = getattr(reply, "text", "")
    for fragment in expected.get("contains", []):
        if fragment not in text:
            problems.append(f"{label}: reply is missing {fragment!r}")
    for fragment in expected.get("not_contains", []):
        if fragment in text:
            problems.append(f"{label}: reply unexpectedly contains {fragment!r}")
    wanted_kind = expected.get("kind")
    if wanted_kind is not None and getattr(reply, "kind", None) != wanted_kind:
        problems.append(
            f"{label}: kind {getattr(reply, 'kind', None)!r} != {wanted_kind!r}"
        )
    for key, value in expected.get("meta", {}).items():
        actual = getattr(reply, "meta", {}).get(key)
        if actual != value:
            problems.append(f"{label}: meta[{key!r}] = {actual!r} != {value!r}")
    return problems


def run_semantics(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    result = SuiteResult("semantics", 0)
    hits = 0
    with _BrainHarness() as harness:
        for case in cases:
            result.cases += 1
            conversation = harness.conversation()
            reply = None
            for turn in case["turns"]:
                reply = harness.brain.respond(turn, conversation)
            problems = _check_reply(reply, case.get("expect", {}), case["id"])
            if problems:
                result.failures.extend(problems)
            else:
                hits += 1
    result.metrics["expectation_match"] = metric_helpers.rate(hits, result.cases)
    return result


def run_determinism(cases: Iterable[dict[str, Any]]) -> SuiteResult:
    result = SuiteResult("determinism", 0)
    identical = 0
    cases = list(cases)
    first_replies: list[list[tuple[str, str]]] = []
    with _BrainHarness() as harness:
        for case in cases:
            conversation = harness.conversation()
            transcript = [
                (harness.brain.respond(turn, conversation).text, "")
                for turn in case["turns"]
            ]
            first_replies.append(transcript)
    with _BrainHarness() as harness:
        for case, expected in zip(cases, first_replies, strict=True):
            result.cases += 1
            conversation = harness.conversation()
            replay = [
                (harness.brain.respond(turn, conversation).text, "")
                for turn in case["turns"]
            ]
            if replay == expected:
                identical += 1
            else:
                result.failures.append(
                    f"{case['id']}: repeated run produced different output"
                )
    result.metrics["identical"] = metric_helpers.rate(identical, result.cases)
    return result


# -- parity ------------------------------------------------------------------
def _jsonable(value: Any) -> Any:
    """Make a reply's metadata comparable and storable, without losing detail."""

    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return repr(value)


#: Reply fields that a refactor must not change. `meta` is compared without the
#: diagnostic `timings` key, which P1 adds on purpose.
_PARITY_META_SKIP = frozenset({"timings"})

#: A memory citation renders the day it was saved ("saved 4 Dec 2026"). That is
#: today's date by definition, so a golden recorded yesterday can never match
#: today. The comparison normalises exactly this shape and nothing else: the
#: corpus still fails on any substantive text change, which
#: ``tests/test_evaluation_runner.py`` asserts.
_CLOCK_STAMP = re.compile(r"\(saved \d{1,2} [A-Z][a-z]{2} \d{4}\)")


def _normalise_clock_stamp(text: str) -> str:
    return _CLOCK_STAMP.sub("(saved <date>)", text)


def _parity_comparable(signature: dict[str, Any]) -> dict[str, Any]:
    """A signature with wall-clock stamps removed from its text only."""

    comparable = dict(signature)
    comparable["text"] = _normalise_clock_stamp(str(signature.get("text", "")))
    return comparable


def reply_signature(reply: Any) -> dict[str, Any]:
    """The observable part of one reply, as data."""

    meta = {
        key: _jsonable(value)
        for key, value in dict(getattr(reply, "meta", {}) or {}).items()
        if key not in _PARITY_META_SKIP
    }
    return {
        "text": getattr(reply, "text", ""),
        "kind": getattr(reply, "kind", None),
        "action": getattr(reply, "action", None),
        "persist": bool(getattr(reply, "persist", True)),
        "image_path": bool(getattr(reply, "image_path", None)),
        "meta": meta,
    }


def _apply_parity_setup(
    harness: _BrainHarness, setup: dict[str, Any], conversation_id: str
) -> None:
    """Build the deterministic state a parity case declares it needs."""

    if setup.get("document"):
        path = harness.root / PARITY_DOCUMENT_NAME
        path.write_text(PARITY_DOCUMENT_TEXT, encoding="utf-8")
        document = harness.brain.documents.load(path)
        record = harness.database.save_document(
            document.name,
            document.path,
            document.kind,
            document.text,
            pages=document.pages,
            words=document.words,
        )
        harness.brain.set_active_document(conversation_id, record.id, record.name)
    for fact in setup.get("memory", []):
        harness.database.add_memory(fact, category="general")


def replay_parity(
    cases: Iterable[dict[str, Any]], root: Path | None = None
) -> dict[str, Any]:
    """Replay every parity case on a fresh Brain and collect reply signatures."""

    collected: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="r-agi-parity-") as temp:
        base = Path(temp) if root is None else Path(root)
        for index, case in enumerate(cases):
            with _BrainHarness(base / f"case-{index:03d}" if root is None else base) as harness:
                conversation = harness.conversation()
                if case.get("setup"):
                    _apply_parity_setup(harness, case["setup"], conversation)
                turns = [
                    reply_signature(harness.brain.respond(text, conversation))
                    for text in case["turns"]
                ]
                collected[case["id"]] = turns
    return collected


def run_parity(
    cases: Iterable[dict[str, Any]],
    golden: dict[str, Any] | None = None,
    *,
    suite: str = "parity",
    golden_path: Path = DEFAULT_PARITY,
) -> SuiteResult:
    """Byte-identical replies for a fixed corpus across a refactor.

    This suite is the P1 gate: it fails if the dispatch rewrite changes any
    answer, any kind, any action or any metadata key for the corpus. The same
    comparison runs over the upgrade corpus with ``suite="upgrade_parity"``, so
    the routes added later are pinned without touching the 177-case file.
    """

    cases = list(cases)
    result = SuiteResult(suite, len(cases))
    result.metrics["utterances"] = sum(len(case["turns"]) for case in cases)
    if golden is None:
        golden = load_parity_golden(golden_path)
    expected_cases = golden.get("cases", {})
    if not expected_cases:
        result.failures.append(
            f"no golden replies recorded at {golden_path}; run with --capture-parity"
        )
        result.metrics["identical"] = 0.0
        return result

    actual = replay_parity(cases)
    identical = 0
    for case in cases:
        case_id = case["id"]
        if case_id not in expected_cases:
            result.failures.append(f"{case_id}: not present in the golden file")
            continue
        want = expected_cases[case_id]
        got = actual[case_id]
        comparable_want = [_parity_comparable(item) for item in want]
        comparable_got = [_parity_comparable(item) for item in got]
        if comparable_want == comparable_got:
            identical += 1
            continue
        for index, (before, now) in enumerate(zip(want, got, strict=False), start=1):
            for name in ("text", "kind", "action", "persist", "image_path", "meta"):
                if _parity_comparable(before).get(name) != _parity_comparable(now).get(name):
                    result.failures.append(
                        f"{case_id} turn {index}: {name} changed "
                        f"({before.get(name)!r} -> {now.get(name)!r})"
                    )
        if len(want) != len(got):
            result.failures.append(
                f"{case_id}: {len(got)} replies, golden has {len(want)}"
            )
    extra = sorted(set(expected_cases) - {case["id"] for case in cases})
    if extra:
        result.failures.append(f"golden cases no longer in the corpus: {extra}")
    result.metrics["identical"] = metric_helpers.rate(identical, len(cases))
    return result


def load_parity_golden(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def capture_parity(
    cases: Iterable[dict[str, Any]], path: Path, *, source: str
) -> dict[str, Any]:
    """Record the current replies as the golden file. Run this deliberately."""

    cases = list(cases)
    payload = {
        "golden_version": 1,
        "source": source,
        "note": (
            "Captured from the implementation the refactor must preserve. "
            "Regenerating this file to make a failing parity case pass defeats the gate."
        ),
        "turn_fields": ["text", "kind", "action", "persist", "image_path", "meta"],
        "ignored_meta_keys": sorted(_PARITY_META_SKIP),
        "cases": replay_parity(cases),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


def run_semantic_quality(
    cases: Iterable[dict[str, Any]], name: str = "semantic_quality"
) -> SuiteResult:
    """Authored semantic-quality expectations (P2).

    Each case states what the documented contract promises for one conversation:
    which subsystem answers (``semantic``), which operations run, which outcome
    statuses appear, and which fragments the reply must contain. Structural
    assertions dominate on purpose - a reply may be reworded, its operations and
    statuses may not.
    """

    result = SuiteResult(name, 0)
    hits = 0
    claims_checked = claim_hits = 0
    operations_checked = operation_hits = 0
    statuses_checked = status_hits = 0
    refusals = refusal_hits = 0
    with _BrainHarness() as harness:
        for case in cases:
            result.cases += 1
            conversation = harness.conversation()
            reply = None
            for turn in case["turns"]:
                reply = harness.brain.respond(turn, conversation)
            expect = case.get("expect", {})
            problems = _check_semantic_expectations(reply, expect, case["id"])
            if problems:
                result.failures.extend(problems)
            else:
                hits += 1

            meta = getattr(reply, "meta", {}) or {}
            if "semantic" in expect:
                claims_checked += 1
                claim_hits += int(bool(meta.get("semantic")) is bool(expect["semantic"]))
            if expect.get("operations"):
                operations_checked += 1
                measured = list(meta.get("operations") or [])
                operations = all(op in measured for op in expect["operations"])
                operation_hits += int(operations)
            if expect.get("statuses"):
                statuses_checked += 1
                measured = list(meta.get("statuses") or [])
                statuses = all(st in measured for st in expect["statuses"])
                status_hits += int(statuses)
            if expect.get("refusal"):
                refusals += 1
                refusal_hits += int(
                    getattr(reply, "kind", None) == "fallback"
                    or any(
                        status in {"unsupported", "missing_info", "failed"}
                        for status in (meta.get("statuses") or [])
                    )
                )
    result.metrics["case_accuracy"] = metric_helpers.rate(hits, result.cases)
    result.metrics["claim_accuracy"] = metric_helpers.rate(claim_hits, claims_checked)
    result.metrics["operation_accuracy"] = metric_helpers.rate(
        operation_hits, operations_checked
    )
    result.metrics["status_accuracy"] = metric_helpers.rate(
        status_hits, statuses_checked
    )
    result.metrics["refusal_correctness"] = metric_helpers.rate(
        refusal_hits, refusals
    )
    return result


def _check_semantic_expectations(
    reply: Any, expect: dict[str, Any], label: str
) -> list[str]:
    problems = _check_reply(reply, expect, label)
    meta = dict(getattr(reply, "meta", {}) or {})
    if "semantic" in expect:
        claimed = bool(meta.get("semantic"))
        if claimed is not bool(expect["semantic"]):
            problems.append(
                f"{label}: semantic claimed={claimed}, expected {expect['semantic']}"
            )
    measured = list(meta.get("operations") or [])
    for operation in expect.get("operations", []):
        if operation not in measured:
            problems.append(
                f"{label}: operation {operation!r} missing from {measured}"
            )
    statuses = list(meta.get("statuses") or [])
    for status in expect.get("statuses", []):
        if status not in statuses:
            problems.append(f"{label}: status {status!r} missing from {statuses}")
    wanted_requests = expect.get("requests")
    if wanted_requests is not None and meta.get("requests") != wanted_requests:
        problems.append(
            f"{label}: requests={meta.get('requests')!r}, expected {wanted_requests}"
        )
    if expect.get("refusal"):
        statuses = set(statuses)
        kind = getattr(reply, "kind", None)
        if kind != "fallback" and not statuses & {
            "unsupported",
            "missing_info",
            "failed",
        }:
            problems.append(
                f"{label}: expected an honest refusal, got kind={kind!r} "
                f"statuses={sorted(statuses)}"
            )
    return problems


SUITES: dict[str, Callable[..., SuiteResult]] = {
    "intent": run_intent,
    "knowledge": run_knowledge,
    "knowledge_paraphrase": run_knowledge_paraphrase,
    "knowledge_adversarial": run_knowledge_adversarial,
    "knowledge_paraphrase_holdout": lambda cases: run_knowledge_paraphrase(
        cases, "knowledge_paraphrase_holdout"
    ),
    "knowledge_relations": run_knowledge_relations,
    "reasoning": run_reasoning,
    "upgrade_parity": lambda cases: run_parity(
        cases, suite="upgrade_parity", golden_path=DEFAULT_UPGRADE_PARITY
    ),
    "facts": run_facts,
    "documents": run_documents,
    "math": run_math,
    "logic": run_logic,
    "math_v2": run_math,
    "semantics": run_semantics,
    "determinism": run_determinism,
    "parity": run_parity,
    "semantic_quality": lambda cases: run_semantic_quality(cases, "semantic_quality"),
    "semantic_holdout": lambda cases: run_semantic_quality(cases, "semantic_holdout"),
}


def _suite_cases(root: Path, manifest: dict[str, Any], name: str) -> Any:
    spec = manifest["suites"][name]
    path = Path(root) / spec["file"]
    if spec.get("format") in {"knowledge_eval_v1", "documents_v1"}:
        return path
    return load_jsonl(path)


def run_suites(
    root: Path,
    *,
    names: Iterable[str] | None = None,
    manifest: dict[str, Any] | None = None,
    include_holdout: bool = False,
) -> list[SuiteResult]:
    """Run the requested suites (default: all declared in the manifest).

    A suite the manifest marks ``holdout: true`` is frozen: it is reported as
    ``held_out`` and not executed unless ``include_holdout`` is set (the final
    evaluation pass). Its gate is not applied while it is held out, so a
    development run cannot be tuned against it.
    """

    root = Path(root)
    manifest = manifest or load_manifest(root)
    selected = [name for name in manifest["suites"] if names is None or name in set(names)]
    unknown = set(names or ()) - set(manifest["suites"])
    if unknown:
        raise SystemExit(f"unknown suite(s): {', '.join(sorted(unknown))}")

    results: list[SuiteResult] = []
    for name in selected:
        spec = manifest["suites"][name]
        if spec.get("holdout") and not include_holdout:
            results.append(
                SuiteResult(
                    name,
                    int(spec.get("cases") or 0),
                    held_out=True,
                )
            )
            continue
        gates = manifest.get("gates", {}).get(name, {})
        result = SUITES[name](_suite_cases(root, manifest, name))
        # One harness can serve several declared suites (`math_v2` runs the
        # math harness), so the result must be keyed by the manifest name:
        # otherwise the second result overwrites the first in the report and
        # in a recorded baseline, and the suite silently loses its baseline.
        result.name = name
        results.append(_apply_gates(result, gates))
    return results


def _is_regression(metric: str, value: Any, before: Any) -> bool:
    """Did ``value`` get worse than ``before`` for this metric?"""

    if metric in LOWER_IS_BETTER:
        return float(value) > float(before) + 1e-12
    return float(value) + 1e-12 < float(before)


def compare_to_baseline(
    results: list[SuiteResult],
    baseline: dict[str, Any],
    *,
    strict: bool = True,
) -> list[dict[str, Any]]:
    """Regressions are metrics that got worse than the recorded baseline.

    Tolerance is zero (plan §7.6 rule 4). A metric the manifest gates with a
    maximum (``LOWER_IS_BETTER``) regresses when it *rises*; every other metric
    regresses when it falls.

    With ``strict`` (the default), a suite or metric the baseline never
    recorded is reported as a baseline gap instead of being skipped: an old
    baseline cannot prove a suite did not regress, and skipping is how the P3
    baseline silently lost six suites. A result that was held out (not
    measured) has nothing to compare and is skipped.
    """

    regressions: list[dict[str, Any]] = []
    recorded: dict[str, dict[str, Any]] = baseline.get("metrics", {})
    for result in results:
        if result.held_out:
            continue
        previous = recorded.get(result.name)
        if previous is None:
            if strict:
                for metric, value in result.metrics.items():
                    regressions.append(
                        {
                            "suite": result.name,
                            "metric": metric,
                            "value": value,
                            "baseline": None,
                            "reason": "suite missing from the baseline",
                        }
                    )
            continue
        for metric, value in result.metrics.items():
            before = previous.get(metric)
            if before is None:
                if strict:
                    regressions.append(
                        {
                            "suite": result.name,
                            "metric": metric,
                            "value": value,
                            "baseline": None,
                            "reason": "metric missing from the baseline",
                        }
                    )
                continue
            if value is None:
                continue
            if _is_regression(metric, value, before):
                regressions.append(
                    {
                        "suite": result.name,
                        "metric": metric,
                        "value": value,
                        "baseline": before,
                        "reason": "worse than the baseline",
                    }
                )
    return regressions


# -- CLI ---------------------------------------------------------------------
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m evaluation.runner",
        description="Run R-AGI's functional evaluation suites.",
    )
    parser.add_argument("--mode", default="functional", help="report mode label")
    parser.add_argument(
        "--suite",
        default="all",
        help="comma-separated suite names, or 'all'",
    )
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--md", type=Path, default=DEFAULT_MARKDOWN)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help=f"baseline to compare against (default: {DEFAULT_BASELINE})",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero when a gate fails or a metric regresses",
    )
    parser.add_argument(
        "--update-baseline",
        type=Path,
        default=None,
        help="write the current metrics to a baseline file",
    )
    parser.add_argument("--phase", default="P0", help="phase label for a baseline")
    parser.add_argument(
        "--root", type=Path, default=PROJECT_ROOT, help="project root to evaluate"
    )
    parser.add_argument(
        "--record-dataset-hashes",
        action="store_true",
        help="write the current dataset hashes into the manifest (after an authored dataset change)",
    )
    parser.add_argument(
        "--include-holdout",
        action="store_true",
        help="also run suites the manifest marks as frozen holdouts (final evaluation)",
    )
    parser.add_argument(
        "--capture-parity",
        type=Path,
        default=None,
        metavar="PATH",
        help="record the current parity-corpus replies as the golden file and exit",
    )
    parser.add_argument(
        "--capture-source",
        default="",
        help="free-text provenance recorded in a captured parity golden",
    )
    parser.add_argument(
        "--capture-suite",
        default="parity",
        help="which suite's cases --capture-parity records (e.g. upgrade_parity)",
    )
    return parser.parse_args(argv)


def record_dataset_hashes(root: Path, manifest: dict[str, Any]) -> list[str]:
    """Pin the current dataset files' hashes in the manifest.

    Called deliberately after a human edits a dataset, next to a version bump.
    Until then the runner treats a changed file as an error rather than silently
    reporting on data it did not declare.
    """

    from evaluation.report import sha256_file

    changed: list[str] = []
    for name, spec in manifest.get("suites", {}).items():
        digest = sha256_file(Path(root) / spec["file"])
        if spec.get("sha256") != digest:
            spec["sha256"] = digest
            changed.append(f"{name}: {digest[:16]}...")
    if changed:
        from evaluation.report import manifest_path

        manifest_path(root).write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    return changed


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(args.root).resolve()
    manifest = load_manifest(root)
    if args.record_dataset_hashes:
        for change in record_dataset_hashes(root, manifest):
            print(f"recorded dataset hash {change}")
    dataset = dataset_state(root, manifest)
    names = None if args.suite == "all" else [n.strip() for n in args.suite.split(",")]

    if args.capture_parity:
        cases = _suite_cases(root, manifest, args.capture_suite)
        payload = capture_parity(
            cases,
            Path(args.capture_parity),
            source=args.capture_source or args.capture_suite,
        )
        turns = sum(len(turns) for turns in payload["cases"].values())
        print(
            f"captured {len(payload['cases'])} {args.capture_suite} cases / {turns} turns "
            f"-> {args.capture_parity}"
        )
        return 0

    results = run_suites(
        root,
        names=names,
        manifest=manifest,
        include_holdout=args.include_holdout or args.mode == "final",
    )

    baseline_path = args.baseline or DEFAULT_BASELINE
    baseline: dict[str, Any] = {}
    if baseline_path and Path(baseline_path).exists():
        baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    # A frozen holdout is judged by its own gate, never by a development
    # baseline: the baseline deliberately never saw it, and comparing would
    # invite tuning against it. It still appears in the report.
    holdout_names = {
        name for name, spec in manifest["suites"].items() if spec.get("holdout")
    }
    comparable = [result for result in results if result.name not in holdout_names]
    regressions = compare_to_baseline(comparable, baseline) if baseline else []

    report = build_report(
        root=root,
        mode=args.mode,
        suites=[result.as_dict() for result in results],
        config={
            "flags": _feature_flags(),
            "thresholds": _thresholds(manifest),
            "seed": SEED,
            "gates": manifest.get("gates", {}),
        },
        dataset=dataset,
        regressions=regressions,
        notes=[
            f"dataset_version={manifest['dataset_version']}",
            "functional only: latencies are measured by `python -m evaluation.benchmark`",
            "no test asserts any number in this report",
        ]
        + list(manifest.get("notes", [])),
    )
    report["report_fingerprint"] = fingerprint(report)

    write_json(Path(args.report), report)
    write_markdown(Path(args.md), report)

    if args.update_baseline:
        Path(args.update_baseline).parent.mkdir(parents=True, exist_ok=True)
        Path(args.update_baseline).write_text(
            json.dumps(baseline_payload(report, args.phase), indent=2) + "\n",
            encoding="utf-8",
        )

    for result in results:
        summary = ", ".join(
            f"{metric}={value}" for metric, value in sorted(result.metrics.items())
        )
        if result.held_out:
            print(
                f"{result.name:12s} {'held':4s} cases={result.cases:<3d} "
                "frozen holdout: not measured (use --include-holdout)"
            )
            continue
        print(f"{result.name:12s} {result.status:4s} cases={result.cases:<3d} {summary}")
        for problem in result.failures[:5]:
            print(f"  - {problem}")
        for problem in result.gate_failures:
            print(f"  ! {problem}")
    for regression in regressions:
        label = f"{regression['suite']}.{regression['metric']}"
        if regression.get("baseline") is None:
            print(
                f"baseline gap: {label} was not recorded "
                f"({regression.get('reason', 'missing')})"
            )
        else:
            print(
                f"regression: {label} {regression['value']} vs baseline "
                f"{regression['baseline']} ({regression.get('reason', '')})".rstrip()
            )
    verdict = "pass" if report["verdict"]["pass"] else "FAIL"
    print(f"verdict: {verdict}  fingerprint={report['report_fingerprint'][:16]}")
    print(f"report: {args.report}")
    print(f"markdown: {args.md}")

    if args.check and not report["verdict"]["pass"]:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
