"""Tests for cross-document Q&A with sentence and page citations."""

from __future__ import annotations

import pytest

import config
from core.brain import Brain
from core.intent import Intent, IntentClassifier
from database.database import Database
from features.documents import (
    PAGE_BREAK,
    CorpusDocument,
    rank_passages,
    split_passages,
)

HANDBOOK = (
    "The travel policy covers economy flights only. "
    "Receipts must be submitted within thirty days of the trip. "
    "The capital budget was approved in March after two revisions. "
    "Managers approve expenses above five hundred pounds."
)

REPORT_PAGE_ONE = (
    "Quarterly maintenance spending rose by four percent. "
    "Field engineers closed twelve open tickets this quarter."
)
REPORT_PAGE_TWO = (
    "The capital budget for next year assumes a flat headcount. "
    "Auditors flagged the leasing contract in November."
)


def _handbook(document_id: int = 1) -> CorpusDocument:
    return CorpusDocument(document_id, "handbook.txt", "text", HANDBOOK)


def _report(document_id: int = 2) -> CorpusDocument:
    text = PAGE_BREAK.join([REPORT_PAGE_ONE, REPORT_PAGE_TWO])
    return CorpusDocument(document_id, "report.pdf", "pdf", text)


# -- passage extraction ------------------------------------------------------
def test_split_passages_tracks_pdf_pages() -> None:
    passages = split_passages(_report())
    assert {passage.page for passage in passages} == {1, 2}
    assert all(passage.document_name == "report.pdf" for passage in passages)
    second_page = [passage for passage in passages if passage.page == 2]
    assert second_page
    assert any("Auditors flagged" in passage.text for passage in second_page)
    assert second_page[0].citation == "`report.pdf`, page 2"


def test_split_passages_cites_lines_for_text_files() -> None:
    text = "Intro line that says very little.\n\nThe budget line lives here for the test.\n"
    passages = split_passages(CorpusDocument(7, "notes.txt", "text", text))
    assert passages
    assert all(passage.page == 1 for passage in passages)
    assert passages[0].citation == "`notes.txt`, line 1"
    assert any("budget line" in passage.text and passage.line == 3 for passage in passages)


def test_split_passages_ignores_empty_documents() -> None:
    assert split_passages(CorpusDocument(3, "empty.txt", "text", "   \n\n ")) == []


def test_split_passages_counts_lines_across_page_breaks() -> None:
    page_one = (
        "First sentence on page one is long enough.\n"
        "Second sentence on page one is long enough.\n"
    )
    page_two = "\nThird sentence after a page break is long enough."
    text = PAGE_BREAK.join([page_one, page_two])
    passages = split_passages(CorpusDocument(4, "paged.txt", "text", text))
    assert [passage.line for passage in passages] == [1, 2, 4]


class _CountingText:
    """A str stand-in that measures how many characters the line counter scans."""

    def __init__(self, text: str) -> None:
        self._text = text
        self.scanned = 0

    def strip(self) -> str:
        return self._text.strip()

    def split(self, separator: str) -> list[str]:
        return self._text.split(separator)

    def count(self, sub: str, start: int = 0, end: int | None = None) -> int:
        end = len(self._text) if end is None else min(end, len(self._text))
        self.scanned += max(0, end - start)
        return self._text.count(sub, start, end)

    def __len__(self) -> int:
        return len(self._text)


def test_split_passages_scans_the_text_once() -> None:
    # One full-prefix scan per sentence is quadratic; with a running counter
    # the scanned ranges are disjoint, so their sum cannot exceed the text.
    pages = [
        "\n".join(
            f"Line {number} of page {page} is a sentence long enough to cite."
            for number in range(40)
        )
        for page in range(20)
    ]
    text = PAGE_BREAK.join(pages)
    probe = _CountingText(text)
    passages = split_passages(CorpusDocument(9, "big.txt", "text", probe))
    assert passages
    assert probe.scanned <= len(text)


# -- ranking -----------------------------------------------------------------
def test_rank_prefers_the_sentence_that_answers() -> None:
    corpus = split_passages(_handbook()) + split_passages(_report())
    top = rank_passages(corpus, "capital budget", limit=2)
    assert top
    assert "capital budget" in top[0].text.lower()
    assert top[0].score > 0


def test_rank_returns_nothing_for_unrelated_query() -> None:
    corpus = split_passages(_handbook()) + split_passages(_report())
    assert rank_passages(corpus, "photosynthesis chlorophyll") == []


def test_rank_prefers_the_active_document_on_a_tie() -> None:
    corpus = split_passages(_handbook()) + split_passages(_report())
    plain = rank_passages(corpus, "capital budget", limit=3)
    boosted = rank_passages(corpus, "capital budget", limit=3, boost_document_id=2)
    assert plain and boosted
    assert boosted[0].document_id == 2


# -- intent ------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "what do my documents say about travel policy",
        "what does the file say about receipts",
        "according to the files, when are receipts due",
        "search my documents for capital budget",
        "which file mentions auditors",
        "in my documents, what is the travel policy",
    ],
)
def test_document_question_intent(text: str) -> None:
    match = IntentClassifier().classify(text)
    assert match.intent is Intent.DOCUMENT_QUESTION
    assert match.entity("query")


# -- brain integration -------------------------------------------------------
@pytest.fixture()
def loaded(brain: Brain, database: Database) -> tuple[Brain, Database]:
    database.save_document(
        "handbook.txt",
        "/library/handbook.txt",
        "text",
        HANDBOOK,
        words=len(HANDBOOK.split()),
    )
    database.save_document(
        "report.pdf",
        "/library/report.pdf",
        "pdf",
        PAGE_BREAK.join([REPORT_PAGE_ONE, REPORT_PAGE_TWO]),
        pages=2,
        words=30,
    )
    return brain, database


def test_brain_cites_file_and_page(loaded: tuple[Brain, Database]) -> None:
    brain, database = loaded
    reply = brain.respond(
        "what do my documents say about auditors", database.create_conversation().id
    )
    assert reply.kind == "document"
    assert "report.pdf" in reply.text
    assert "page 2" in reply.text
    assert "Auditors flagged" in reply.text
    assert "handbook.txt" not in reply.text


def test_brain_quotes_the_handbook_line(loaded: tuple[Brain, Database]) -> None:
    brain, database = loaded
    reply = brain.respond(
        "according to my documents, when must receipts be submitted",
        database.create_conversation().id,
    )
    assert reply.kind == "document"
    assert "thirty days" in reply.text
    assert "handbook.txt" in reply.text
    assert "line 1" in reply.text


def test_missing_topic_is_reported_not_invented(loaded: tuple[Brain, Database]) -> None:
    brain, database = loaded
    reply = brain.respond(
        "what do my documents say about photosynthesis", database.create_conversation().id
    )
    assert "Nothing in your documents" in reply.text


def test_no_documents_loaded(brain: Brain, database: Database) -> None:
    reply = brain.respond(
        "what do my documents say about budgets", database.create_conversation().id
    )
    assert "No documents are loaded" in reply.text


# -- the settings toggle -----------------------------------------------------
def test_toggle_off_disables_answers(loaded: tuple[Brain, Database]) -> None:
    brain, database = loaded
    brain.set_document_citations(False)
    reply = brain.respond(
        "what do my documents say about auditors", database.create_conversation().id
    )
    assert "switched off" in reply.text.lower()
    assert "report.pdf" not in reply.text


def test_toggle_back_on_answers_again(loaded: tuple[Brain, Database]) -> None:
    brain, database = loaded
    brain.set_document_citations(False)
    brain.set_document_citations(True)
    reply = brain.respond(
        "what do my documents say about auditors", database.create_conversation().id
    )
    assert "report.pdf" in reply.text


def test_toggle_is_persisted(database: Database, tmp_path) -> None:
    first = Brain(database, plot_dir=tmp_path / "plots")
    assert first.document_citations is True
    first.set_document_citations(False)
    second = Brain(database, plot_dir=tmp_path / "plots")
    assert second.document_citations is False


def test_toggle_has_a_default() -> None:
    assert config.DEFAULT_SETTINGS["document_citations"] is True
