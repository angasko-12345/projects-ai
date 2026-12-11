"""The desktop client must construct, switch pages and record a refusal.

This is the checked-in replacement for the hand-run offscreen smoke test in the
README. It builds the real ``MainWindow`` against a temporary database, so a
missing page in ``Sidebar.PAGES`` or a page that cannot be constructed fails
here instead of at launch. Skipped when PySide6 is absent: the web client does
not need Qt.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from database.database import Database  # noqa: E402
from design.theme_manager import get_theme_manager  # noqa: E402
from interface.sidebar import PAGES  # noqa: E402
from interface.window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    manager = get_theme_manager()
    manager.attach(app)
    yield app


@pytest.fixture()
def window(qt_app, tmp_path):
    database = Database(tmp_path / "smoke.sqlite3")
    built = MainWindow(database, get_theme_manager())
    try:
        yield built
    finally:
        built.close()
        database.close()


def test_every_sidebar_page_is_constructed_and_reachable(window: MainWindow) -> None:
    names = [name for name, _label, _icon in PAGES]
    assert set(window._pages) == set(names)
    assert len(names) == 8

    for name in names:
        window.show_page(name)
        assert window.stack.currentWidget() is window._pages[name]


def test_the_documents_page_pages_a_long_document(window: MainWindow) -> None:
    text = "".join(f"line {index:05d}\n" for index in range(3000))
    record = window.db.save_document(
        "long.txt", str(window.db.path.parent / "long.txt"), "text", text
    )

    window.documents_page.refresh_library(select_id=record.id)
    assert window.documents_page._page == 1
    assert window.documents_page.next_page_button.isEnabled()
    first = window.documents_page.preview.toPlainText()

    window.documents_page._next_page()
    assert window.documents_page._page == 2
    assert window.documents_page.preview.toPlainText() != first
    assert "Page 2 of" in window.documents_page.page_label.text()

    window.documents_page._previous_page()
    assert window.documents_page._page == 1


def test_exported_markdown_is_the_same_for_both_clients(window: MainWindow) -> None:
    from core.transcript import conversation_markdown

    conversation = window.db.get_conversation(window.current_conversation_id)
    window.brain.respond("hello", conversation.id)
    filename, markdown = conversation_markdown(window.db, conversation)
    assert filename.endswith(".md")
    assert markdown.startswith(f"# {conversation.title}\n")
    assert "## You" in markdown and "## R-AGI" in markdown


def test_the_desktop_gaps_page_lists_a_real_refusal(window: MainWindow) -> None:
    window.show_page("gaps")
    assert window.gaps_page.total == 0
    assert not window.gaps_page.empty.isHidden()

    reply = window.brain.respond(
        "How do quasars form in the early universe?",
        window.current_conversation_id,
    )
    assert reply.kind == "fallback"

    window.show_page("gaps")
    assert window.gaps_page.total == 1
    assert len(window.gaps_page.rows) == 1
    assert "quasars" in window.gaps_page.rows[0].question_label.text()
    assert window.gaps_page.empty.isHidden()


def test_the_documents_badge_counts_the_whole_library(window: MainWindow) -> None:
    for index in range(55):
        window.db.save_document(
            f"doc {index}.txt", f"/library/doc {index}.txt", "text", "body"
        )

    window.documents_page.refresh_library()

    # The column is capped at 50 rows; the badge is not the page length.
    assert len(window.documents_page._records) == 50
    assert window.documents_page.count_badge.text() == "55"


def test_the_gaps_badge_counts_every_refusal_not_only_the_rows(window: MainWindow) -> None:
    store = window.brain.services.gaps
    for index in range(55):
        assert store.record(f"unanswered question number {index}")

    window.gaps_page.refresh()

    assert len(window.gaps_page.rows) == 50
    assert window.gaps_page.total == 55
    assert window.gaps_page.count_badge.text() == "55"


def test_the_trash_badge_marks_a_capped_page(window: MainWindow) -> None:
    for index in range(101):
        conversation = window.db.create_conversation(f"conversation {index}")
        window.db.delete_conversation(conversation.id)

    window.trash_page.refresh()

    # There is no trash count in the repository: the badge must not claim the
    # 100 shown rows are everything.
    assert len(window.trash_page.rows) == 100
    assert window.trash_page.count_badge.text() == "100+"
