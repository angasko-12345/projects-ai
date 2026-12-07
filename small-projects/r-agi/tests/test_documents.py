"""Tests for local document reading, search and summarisation."""

from __future__ import annotations

from pathlib import Path

import pytest

from features.documents import (
    TEXT_PAGE_CHARS,
    CorpusDocument,
    DocumentError,
    DocumentReader,
    page_text,
    rank_passages,
    split_passages,
)


@pytest.fixture()
def sample_text() -> str:
    return (
        "The ocean covers most of the planet's surface. "
        "Ocean currents redistribute heat around the globe. "
        "The Gulf Stream keeps western Europe milder than its latitude suggests. "
        "Marine ecosystems produce a large share of atmospheric oxygen. "
        "Overfishing threatens many commercial species. "
        "Ocean acidification follows rising carbon dioxide concentrations."
    )


@pytest.fixture()
def sample_file(tmp_path: Path, sample_text: str) -> Path:
    path = tmp_path / "ocean_notes.txt"
    path.write_text(sample_text, encoding="utf-8")
    return path


def test_load_text(sample_file: Path, sample_text: str) -> None:
    reader = DocumentReader()
    document = reader.load(sample_file)
    assert document.name == "ocean_notes.txt"
    assert document.kind == "text"
    assert document.words == len(sample_text.split())
    assert document.characters > 100
    assert "Gulf Stream" in document.text


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DocumentError):
        DocumentReader().load(tmp_path / "missing.txt")


def test_unsupported_extension(tmp_path: Path) -> None:
    path = tmp_path / "payload.exe"
    path.write_bytes(b"MZ\x00\x00")
    with pytest.raises(DocumentError):
        DocumentReader().load(path)


def test_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("", encoding="utf-8")
    with pytest.raises(DocumentError):
        DocumentReader().load(path)


def test_search_returns_snippets(sample_file: Path) -> None:
    reader = DocumentReader()
    document = reader.load(sample_file)
    matches = reader.search(document.text, "currents")
    assert matches
    assert "currents" in matches[0].snippet.lower()
    assert matches[0].line >= 1
    assert reader.search(document.text, "nonexistent-term") == []


def test_summary_is_extractive(sample_file: Path) -> None:
    reader = DocumentReader()
    document = reader.load(sample_file)
    summary = reader.summarize(document.text, sentences=2)
    assert summary
    assert len(summary) < len(document.text)
    # Extractive means the sentences come from the source verbatim.
    assert any(fragment in document.text for fragment in summary.split(". "))


def test_keywords(sample_file: Path) -> None:
    reader = DocumentReader()
    document = reader.load(sample_file)
    keywords = reader.keywords(document.text, limit=5)
    assert keywords
    assert all(len(word) >= 4 for word in keywords)
    assert "ocean" in keywords


def test_utf8_and_cp1252_fallback(tmp_path: Path) -> None:
    utf8_path = tmp_path / "utf8.txt"
    utf8_path.write_text("Café culture and naïve résumés. " * 10, encoding="utf-8")
    assert "Café" in DocumentReader().load(utf8_path).text

    legacy_path = tmp_path / "legacy.txt"
    legacy_path.write_bytes(("Café culture. " * 20).encode("cp1252"))
    assert "Café" in DocumentReader().load(legacy_path).text


def test_pdf_page_one_is_cited_by_page() -> None:
    document = CorpusDocument(
        1,
        "report.pdf",
        "pdf",
        "First page sentence about tides rising twice daily.\f"
        "Second page sentence about lunar gravity pulling the water.",
    )
    passages = split_passages(document)
    first_page = next(passage for passage in passages if passage.page == 1)
    assert first_page.citation == "`report.pdf`, page 1"
    assert all(passage.page >= 1 for passage in passages)


def test_unicode_words_survive_retrieval() -> None:
    document = CorpusDocument(
        2,
        "notes.txt",
        "text",
        "Le café était délicieux et la terrasse était calme aujourd'hui.",
    )
    passages = split_passages(document)
    assert rank_passages(passages, "café")


def test_paging_splits_into_the_same_pages_the_web_client_shows() -> None:
    text = "".join(f"line {index:05d}\n" for index in range(4000))
    first, page, total = page_text(text, 1)
    assert page == 1 and total > 1
    assert len(first) == TEXT_PAGE_CHARS

    second, page, total_again = page_text(text, 2)
    assert page == 2 and total_again == total
    assert second != first
    assert first + second == text[: len(first) + len(second)]


@pytest.mark.parametrize("wanted", [0, -3, 99])
def test_a_page_number_is_clamped_to_the_document(wanted: int) -> None:
    text = "x" * (TEXT_PAGE_CHARS + 10)
    _chunk, page, total = page_text(text, wanted)
    assert 1 <= page <= total
    assert total == 2


def test_an_empty_document_still_has_one_page() -> None:
    chunk, page, total = page_text("", 5)
    assert chunk == "" and page == 1 and total == 1


def test_does_not_execute_content(tmp_path: Path) -> None:
    marker = tmp_path / "should_not_exist.txt"
    path = tmp_path / "script.txt"
    path.write_text(f"rm -rf / && open('{marker}')", encoding="utf-8")
    document = DocumentReader().load(path)
    assert "rm -rf" in document.text
    assert not marker.exists()
