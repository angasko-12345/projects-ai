"""Deleted conversations go to a trash and can come back until they are purged."""

from __future__ import annotations

from database.database import Database


def test_a_deleted_conversation_leaves_the_list_but_keeps_its_turns(database: Database) -> None:
    conversation = database.create_conversation("Keep me")
    database.add_message(conversation.id, "user", "hello")

    assert database.delete_conversation(conversation.id)

    assert database.get_conversation(conversation.id) is None
    assert database.list_conversations() == []
    assert database.conversation_count() == 0
    trashed = database.trash_conversations()
    assert [item.id for item in trashed] == [conversation.id]
    assert trashed[0].deleted_at
    assert trashed[0].message_count == 1


def test_search_skips_the_trash(database: Database) -> None:
    conversation = database.create_conversation("Quarterly plan")
    database.add_message(conversation.id, "user", "receipts and budgets")
    database.delete_conversation(conversation.id)

    assert database.search_conversations("receipts") == []
    assert database.search_conversations("Quarterly") == []


def test_restore_returns_the_conversation_and_its_messages(database: Database) -> None:
    conversation = database.create_conversation("Restore me")
    database.add_message(conversation.id, "user", "still here")
    database.delete_conversation(conversation.id)

    assert database.restore_conversation(conversation.id)

    restored = database.get_conversation(conversation.id)
    assert restored is not None and restored.title == "Restore me"
    assert [message.content for message in database.messages_for(conversation.id)] == [
        "still here"
    ]
    assert database.trash_conversations() == []


def test_purge_is_only_for_trashed_rows(database: Database) -> None:
    active = database.create_conversation("Active")
    trashed = database.create_conversation("Trashed")
    database.delete_conversation(trashed.id)

    assert not database.purge_conversation(active.id)
    assert database.get_conversation(active.id) is not None

    assert database.purge_conversation(trashed.id)
    assert database.trash_conversations() == []
    assert database.get_conversation(trashed.id) is None


def test_emptying_the_trash_erases_every_trashed_conversation(database: Database) -> None:
    ids = [database.create_conversation(f"Gone {index}").id for index in range(3)]
    for conversation_id in ids:
        database.delete_conversation(conversation_id)

    assert database.empty_trash() == 3
    assert database.trash_conversations() == []


def test_clearing_every_conversation_also_clears_the_trash(database: Database) -> None:
    active = database.create_conversation("Active")
    trashed = database.create_conversation("Trashed")
    database.delete_conversation(trashed.id)

    assert database.clear_conversations() == 2
    assert database.get_conversation(active.id) is None
    assert database.trash_conversations() == []
