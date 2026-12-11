"""Safe local document reading, search and extractive summarisation.

Imported documents are treated strictly as data: R-AGI reads bytes, extracts
text and never executes or renders active content from them.

Supported: plain text formats, HTML, Word ``.docx`` (read as a zip of
WordprocessingML) and PDFs (via the optional ``pypdf`` package).
"""

from __future__ import annotations

import logging
import math
import re
import threading
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

logger = logging.getLogger(__name__)

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".log", ".csv", ".tsv", ".json", ".rst"}
PDF_SUFFIXES = {".pdf"}
HTML_SUFFIXES = {".html", ".htm"}
DOCX_SUFFIXES = {".docx"}
MAX_FILE_BYTES = 20 * 1024 * 1024

# Page boundaries are stored as a form feed so that a passage can report the
# page it came from without a second table of page offsets.
PAGE_BREAK = "\f"

#: Characters in one preview page. The desktop and web clients page a long
#: document by the same amount so the same page number means the same text.
TEXT_PAGE_CHARS = 12_000

_PASSAGE_MAX_CHARS = 420
_PASSAGE_MIN_WORDS = 4

_STOPWORDS = {
    "the",
    "and",
    "for",
    "are",
    "but",
    "not",
    "you",
    "all",
    "any",
    "can",
    "had",
    "her",
    "was",
    "one",
    "our",
    "out",
    "day",
    "get",
    "has",
    "him",
    "his",
    "how",
    "its",
    "may",
    "new",
    "now",
    "old",
    "see",
    "two",
    "way",
    "who",
    "boy",
    "did",
    "she",
    "use",
    "with",
    "this",
    "that",
    "from",
    "they",
    "will",
    "have",
    "were",
    "been",
    "their",
    "which",
    "there",
    "what",
    "when",
    "where",
    "would",
    "could",
    "should",
    "about",
    "into",
    "than",
    "then",
    "them",
    "these",
    "those",
    "such",
    "some",
    "more",
    "most",
    "other",
    "also",
    "because",
    "while",
    "each",
    "over",
    "very",
    "just",
    "only",
    "does",
    "being",
    "under",
}


class DocumentError(ValueError):
    """Raised when a document cannot be read or understood."""


@dataclass(frozen=True, slots=True)
class Document:
    """An extracted document held in memory and persisted by the caller."""

    name: str
    path: str
    kind: str
    text: str
    pages: int
    words: int
    characters: int

    @property
    def first_line(self) -> str:
        for line in self.text.splitlines():
            clean = line.strip()
            if clean:
                return clean[:160]
        return ""


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    """One stored document, reduced to what retrieval needs."""

    id: int
    name: str
    kind: str
    text: str


@dataclass(frozen=True, slots=True)
class Passage:
    """A cited sentence taken from one document."""

    document_id: int
    document_name: str
    document_kind: str
    page: int
    line: int
    text: str
    score: float = 0.0

    @property
    def citation(self) -> str:
        # PDF line numbers restart per page, so a page number is the only useful
        # anchor there -- including page 1.
        if self.document_kind == "pdf":
            return f"`{self.document_name}`, page {self.page}"
        return f"`{self.document_name}`, line {self.line}"


@dataclass(frozen=True, slots=True)
class DocumentMatch:
    """A single occurrence of a search term."""

    line: int
    position: int
    snippet: str


class DocumentReader:
    """Extracts, analyses and retrieves text from local files."""

    def __init__(self) -> None:
        self._passage_cache: dict[int, tuple[int, list[Passage]]] = {}
        self._cache_lock = threading.RLock()

    # -- loading ----------------------------------------------------------
    def load(self, path: str | Path) -> Document:
        candidate = Path(path).expanduser()
        if not candidate.exists():
            raise DocumentError(f"I can't find `{candidate}` on this machine.")
        if not candidate.is_file():
            raise DocumentError("That path isn't a regular file.")
        try:
            size = candidate.stat().st_size
        except OSError as exc:
            raise DocumentError("I couldn't read that file's metadata.") from exc
        if size > MAX_FILE_BYTES:
            raise DocumentError(
                f"That file is {size / 1_048_576:.1f} MB. My limit is "
                f"{MAX_FILE_BYTES // 1_048_576} MB for a single document."
            )
        if size == 0:
            raise DocumentError("That file is empty.")

        suffix = candidate.suffix.lower()
        if suffix in PDF_SUFFIXES:
            text, pages = self._read_pdf(candidate)
            kind = "pdf"
        elif suffix in DOCX_SUFFIXES:
            text, pages = self._read_docx(candidate)
            kind = "docx"
        elif suffix in HTML_SUFFIXES:
            text, pages = self._read_html(candidate)
            kind = "html"
        elif suffix in TEXT_SUFFIXES or suffix == "":
            text, pages = self._read_text(candidate)
            kind = "text"
        else:
            raise DocumentError(
                f"`{suffix or 'no extension'}` isn't supported. I can read "
                "TXT, Markdown, CSV, JSON, LOG, RST, HTML, DOCX and PDF files."
            )

        normalised = _normalise_text(text)
        if not normalised.strip():
            raise DocumentError(
                "There was no selectable text in that file. Scanned PDFs need OCR, "
                "which R-AGI does not include."
            )

        words = len(normalised.split())
        return Document(
            name=candidate.name,
            path=str(candidate.resolve()),
            kind=kind,
            text=normalised,
            pages=pages,
            words=words,
            characters=len(normalised),
        )

    @staticmethod
    def _read_text(path: Path) -> tuple[str, int]:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise DocumentError("I couldn't open that file for reading.") from exc
        return _decode(raw), 1

    @staticmethod
    def _read_html(path: Path) -> tuple[str, int]:
        """Extract visible text. Scripts, styles and markup never become content."""

        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise DocumentError("I couldn't open that file for reading.") from exc
        parser = _TextExtractor()
        try:
            parser.feed(_decode(raw))
            parser.close()
        except Exception as exc:  # noqa: BLE001 - malformed markup must not crash
            raise DocumentError("That HTML couldn't be parsed.") from exc
        parser.flush()
        return "\n".join(parser.blocks), 1

    @staticmethod
    def _read_docx(path: Path) -> tuple[str, int]:
        """Read the WordprocessingML body without a word-processor dependency."""

        try:
            with zipfile.ZipFile(path) as archive:
                try:
                    info = archive.getinfo("word/document.xml")
                except KeyError as exc:
                    raise DocumentError(
                        "That .docx has no readable document body."
                    ) from exc
                if info.file_size > MAX_FILE_BYTES:
                    raise DocumentError("The body inside that .docx is too large to read.")
                body = archive.read(info)
        except DocumentError:
            raise
        except (OSError, zipfile.BadZipFile) as exc:
            raise DocumentError(
                "That file isn't a readable .docx (it may be a .doc renamed)."
            ) from exc

        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError as exc:
            raise DocumentError("That .docx is corrupted.") from exc
        namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs: list[str] = []
        for paragraph in root.iter(f"{namespace}p"):
            joined = "".join(node.text or "" for node in paragraph.iter(f"{namespace}t"))
            clean = joined.strip()
            if clean:
                paragraphs.append(clean)
        return "\n".join(paragraphs), 1

    @staticmethod
    def _read_pdf(path: Path) -> tuple[str, int]:
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise DocumentError(
                "PDF support needs the `pypdf` package. Install it with "
                "`python -m pip install pypdf`, then try again."
            ) from exc

        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as exc:  # noqa: BLE001 - pypdf raises broadly
                    raise DocumentError("That PDF is password-protected.") from exc
            pages = len(reader.pages)
            chunks: list[str] = []
            for page in reader.pages:
                try:
                    chunks.append(page.extract_text() or "")
                except Exception:  # noqa: BLE001 - a broken page shouldn't kill the read
                    logger.warning("Failed to extract one page from %s", path, exc_info=True)
            return PAGE_BREAK.join(chunk for chunk in chunks), pages
        except DocumentError:
            raise
        except Exception as exc:  # noqa: BLE001 - surface a friendly error
            logger.info("PDF read failed for %s: %s", path, exc)
            raise DocumentError(
                "That PDF couldn't be parsed. It may be corrupted or use an unsupported format."
            ) from exc

    # -- analysis ---------------------------------------------------------
    def search(self, text: str, query: str, *, limit: int = 20) -> list[DocumentMatch]:
        term = (query or "").strip()
        if not term:
            return []
        if not text:
            return []

        lowered = text.lower()
        needle = term.lower()
        matches: list[DocumentMatch] = []
        start = 0
        while len(matches) < limit:
            position = lowered.find(needle, start)
            if position < 0:
                break
            context = 90
            left = max(0, position - context)
            right = min(len(text), position + len(term) + context)
            snippet = text[left:right]
            snippet = re.sub(r"\s+", " ", snippet).strip()
            if left > 0:
                snippet = "…" + snippet
            if right < len(text):
                snippet = snippet + "…"
            line = text.count("\n", 0, position) + 1
            matches.append(DocumentMatch(line=line, position=position, snippet=snippet))
            start = position + max(1, len(needle))
        return matches

    def summarize(self, text: str, *, sentences: int = 5) -> str:
        """Frequency-based extractive summary, preserving original order."""

        sentence_list = _split_sentences(text)
        if not sentence_list:
            raise DocumentError("There isn't enough text to summarise.")
        if len(sentence_list) <= sentences:
            return " ".join(sentence_list)

        frequencies = Counter()
        for sentence in sentence_list:
            for word in _words(sentence):
                if word not in _STOPWORDS and len(word) > 2:
                    frequencies[word] += 1
        if not frequencies:
            return " ".join(sentence_list[:sentences])

        maximum = max(frequencies.values())
        scored: list[tuple[float, int, str]] = []
        for index, sentence in enumerate(sentence_list):
            score = 0.0
            for word in _words(sentence):
                if word in frequencies:
                    score += frequencies[word] / maximum
            length = max(1, len(_words(sentence)))
            normalised = score / math.sqrt(length)
            if index < 2:
                normalised *= 1.12
            scored.append((normalised, index, sentence))

        chosen = sorted(scored, key=lambda item: item[0], reverse=True)[:sentences]
        chosen.sort(key=lambda item: item[1])
        return " ".join(item[2] for item in chosen)

    # -- corpus retrieval -------------------------------------------------
    def passages(self, document: CorpusDocument) -> list[Passage]:
        """Cached, page-aware sentences for one document."""

        signature = hash(document.text)
        with self._cache_lock:
            cached = self._passage_cache.get(document.id)
            if cached is not None and cached[0] == signature:
                return cached[1]
        result = split_passages(document)
        with self._cache_lock:
            if len(self._passage_cache) >= 16:
                self._passage_cache.clear()
            self._passage_cache[document.id] = (signature, result)
        return result

    def corpus(self, documents: Iterable[CorpusDocument]) -> list[Passage]:
        """Every citable passage across several documents."""

        passages: list[Passage] = []
        for document in documents:
            passages.extend(self.passages(document))
        return passages

    def keywords(self, text: str, *, limit: int = 8) -> list[str]:
        counts: Counter[str] = Counter()
        for word in _words(text):
            if word in _STOPWORDS or len(word) < 4 or word.isdigit():
                continue
            counts[word] += 1
        return [word for word, _count in counts.most_common(limit)]


# -- retrieval helpers -------------------------------------------------------
def page_text(text: str, page: int = 1) -> tuple[str, int, int]:
    """One page of ``text``, clamped to the available range.

    Returns ``(chunk, current_page, total_pages)``. An empty document still has
    one page, which keeps the pager from showing "page 1 of 0".
    """

    total = max(1, (len(text) + TEXT_PAGE_CHARS - 1) // TEXT_PAGE_CHARS)
    current = min(max(1, int(page)), total)
    start = (current - 1) * TEXT_PAGE_CHARS
    return text[start : start + TEXT_PAGE_CHARS], current, total


def split_passages(document: CorpusDocument) -> list[Passage]:
    """Split a document into citable sentences, keeping page and line numbers."""

    text = document.text or ""
    if not text.strip():
        return []
    passages: list[Passage] = []
    page_start = 0
    line = 1
    counted_until = 0
    for page_number, page_text in enumerate(text.split(PAGE_BREAK), start=1):
        for piece, offset in _sentence_windows(page_text):
            position = page_start + offset
            # Sentence offsets only grow, so count the newlines since the
            # previous passage instead of rescanning the whole prefix: every
            # character is visited once, not once per sentence.
            line += text.count("\n", counted_until, position)
            counted_until = position
            passages.append(
                Passage(
                    document_id=document.id,
                    document_name=document.name,
                    document_kind=document.kind,
                    page=page_number,
                    line=line,
                    text=piece,
                )
            )
        page_start += len(page_text) + len(PAGE_BREAK)
    return passages


def rank_passages(
    passages: Iterable[Passage],
    query: str,
    *,
    limit: int = 3,
    boost_document_id: int | None = None,
    floor_ratio: float = 0.45,
) -> list[Passage]:
    """Rank passages against a query with a local tf-idf style weighting.

    Every number here comes from the imported files themselves: term frequency
    inside a sentence against how rare that term is across the corpus.
    """

    items = list(passages)
    terms = [word for word in _words(query) if word not in _STOPWORDS and len(word) > 2]
    if not terms:
        terms = [word for word in _words(query) if word not in _STOPWORDS]
    if not items or not terms:
        return []

    termset = set(terms)
    document_frequency: Counter[str] = Counter()
    tokenised: list[tuple[Passage, list[str]]] = []
    for passage in items:
        tokens = _words(passage.text)
        tokenised.append((passage, tokens))
        for term in termset.intersection(tokens):
            document_frequency[term] += 1

    total = len(items)
    weights = {
        term: math.log(1 + total / (1 + document_frequency.get(term, 0)))
        for term in termset
    }
    phrase = " ".join(_words(query))

    scored: list[Passage] = []
    for passage, tokens in tokenised:
        if not tokens:
            continue
        counts = Counter(tokens)
        score = sum(counts[term] * weights[term] for term in termset if term in counts)
        if score <= 0:
            continue
        score /= math.sqrt(len(tokens))
        if len(phrase.split()) > 1 and f" {phrase} " in f" {' '.join(tokens)} ":
            score += 0.75
        if boost_document_id is not None and passage.document_id == boost_document_id:
            score *= 1.12
        scored.append(replace(passage, score=round(score, 4)))

    if not scored:
        return []
    scored.sort(key=lambda item: item.score, reverse=True)
    best = scored[0].score

    results: list[Passage] = []
    seen: set[tuple[int, str]] = set()
    for passage in scored:
        if passage.score < best * floor_ratio:
            break
        key = (passage.document_id, passage.text)
        if key in seen:
            continue
        seen.add(key)
        results.append(passage)
        if len(results) >= limit:
            break
    return results


_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]*")


def _sentence_windows(text: str) -> list[tuple[str, int]]:
    """Sentences with their offset inside ``text``, split when overlong."""

    windows: list[tuple[str, int]] = []
    for match in _SENTENCE_RE.finditer(text):
        raw = match.group(0)
        if len(raw.split()) < _PASSAGE_MIN_WORDS:
            continue
        clean = raw.strip()
        if len(clean) < 20:
            continue
        offset = match.start() + (len(raw) - len(raw.lstrip()))
        if len(clean) <= _PASSAGE_MAX_CHARS:
            windows.append((clean, offset))
            continue
        for piece, inner in _chunk(clean, _PASSAGE_MAX_CHARS):
            windows.append((piece, offset + inner))
    return windows


def _chunk(text: str, limit: int) -> list[tuple[str, int]]:
    pieces: list[tuple[str, int]] = []
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            space = text.rfind(" ", start, end)
            if space > start:
                end = space
        window = text[start:end]
        piece = window.strip()
        if piece:
            pieces.append((piece, start + window.find(piece)))
        start = end if end > start else end + 1
    return pieces


# -- helpers -----------------------------------------------------------------
def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


_SKIPPED_TAGS = frozenset({"script", "style", "noscript", "template", "svg"})
_BLOCK_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
        "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
        "td", "th", "tr", "ul",
    }
)


class _TextExtractor(HTMLParser):
    """Collect visible text, one block per paragraph-like element."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._current: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        elif tag in _BLOCK_TAGS:
            self.flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BLOCK_TAGS:
            self.flush()

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self._current.append(data)

    def flush(self) -> None:
        clean = re.sub(r"\s+", " ", "".join(self._current)).strip()
        if clean:
            self.blocks.append(clean)
        self._current = []
def _normalise_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{4,}", "\n\n\n", cleaned)
    return cleaned.strip()


def _split_sentences(text: str) -> list[str]:
    prepared = re.sub(r"\s+", " ", text.strip())
    if not prepared:
        return []
    pieces = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])", prepared)
    result: list[str] = []
    for piece in pieces:
        sentence = piece.strip()
        if len(sentence) < 25 or len(sentence.split()) < 5:
            continue
        result.append(sentence)
    if not result:
        chunk = prepared[:400].strip()
        if chunk:
            result.append(chunk)
    return result


def _words(text: str) -> list[str]:
    # Unicode-aware so accented and non-Latin words survive retrieval instead of
    # being shredded into fragments.
    return re.findall(r"\w+(?:['\u2019]\w+)*", (text or "").lower(), re.UNICODE)


__all__ = [
    "DocumentReader",
    "Document",
    "DocumentMatch",
    "DocumentError",
    "CorpusDocument",
    "Passage",
    "split_passages",
    "rank_passages",
    "PAGE_BREAK",
    "TEXT_SUFFIXES",
    "HTML_SUFFIXES",
    "DOCX_SUFFIXES",
]
