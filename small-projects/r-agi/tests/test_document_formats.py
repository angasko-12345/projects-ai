"""HTML and DOCX ingestion, without a word-processor or scraping dependency."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from features.documents import DocumentError, DocumentReader

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _docx(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "note.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "word/document.xml", f"<w:document {_W}><w:body>{body}</w:body></w:document>"
        )
    return path


def test_docx_paragraphs_are_read_in_order(tmp_path: Path) -> None:
    path = _docx(
        tmp_path,
        "<w:p><w:r><w:t>First paragraph.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Second paragraph.</w:t></w:r></w:p>",
    )
    document = DocumentReader().load(path)
    assert document.kind == "docx"
    assert document.text == "First paragraph.\nSecond paragraph."
    assert document.words == 4


def test_docx_without_a_body_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "broken.docx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("other.xml", "<x/>")
    with pytest.raises(DocumentError):
        DocumentReader().load(path)


def test_a_renamed_doc_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "old.doc"
    path.write_bytes(b"not really a word file")
    with pytest.raises(DocumentError):
        DocumentReader().load(path)


def test_html_keeps_visible_text_and_drops_scripts(tmp_path: Path) -> None:
    path = tmp_path / "page.html"
    path.write_text(
        "<html><head><style>.x{color:red}</style><script>alert('no')</script></head>"
        "<body><h1>Heading</h1><p>Fish &amp; chips.</p></body></html>",
        encoding="utf-8",
    )
    document = DocumentReader().load(path)
    assert document.kind == "html"
    assert "Heading" in document.text
    assert "Fish & chips." in document.text
    assert "alert" not in document.text
    assert "color:red" not in document.text


def test_html_blocks_become_separate_lines(tmp_path: Path) -> None:
    path = tmp_path / "blocks.htm"
    path.write_text("<div>One</div><div>Two</div>", encoding="utf-8")
    assert DocumentReader().load(path).text == "One\nTwo"
