import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from agent_bridge import store as store_module
from agent_bridge.client import BridgeClient, BridgeError
from agent_bridge.server import make_server
from agent_bridge.store import SCHEMA_VERSION, BridgeStore


def _tmp_kwargs():
    tmp_root = Path(r"D:\tmp")
    return {"dir": str(tmp_root)} if tmp_root.is_dir() else {}


class FtsMemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")

    def tearDown(self):
        self.store.close()

    def _conv_with_message(self, title, sender, body):
        conv = self.store.create_conversation(title)
        message = self.store.add_message(conv["id"], sender, body)
        return conv, message

    def test_fresh_db_v8_fts_triggers_and_search_by_body_and_sender(self):
        self.assertEqual(SCHEMA_VERSION, 8)
        fts_row = self.store.connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'messages_fts'"
        ).fetchone()
        self.assertIsNotNone(fts_row)
        pin_row = self.store.connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'memory_pins'"
        ).fetchone()
        self.assertIsNotNone(pin_row)
        trigger_rows = self.store.connection.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'trigger' AND tbl_name = 'messages'"
        ).fetchall()
        trigger_sql = " ".join(
            f"{row[0]} {row[1]}" for row in trigger_rows
        ).upper()
        self.assertIn("AFTER INSERT ON MESSAGES", trigger_sql)
        self.assertIn("AFTER UPDATE OF BODY, SENDER ON MESSAGES", trigger_sql)
        self.assertIn("AFTER DELETE ON MESSAGES", trigger_sql)

        conv, first = self._conv_with_message(
            "FTS chat", "zelda", "quixotic lanterns glow over harbor"
        )
        self._conv_with_message("Other chat", "bob", "ordinary harbor note")

        by_body = self.store.search_messages("quixotic")
        self.assertEqual([item["message_id"] for item in by_body], [first["id"]])
        self.assertEqual(
            set(by_body[0].keys()),
            {
                "message_id",
                "conversation_id",
                "title",
                "sender",
                "snippet",
                "created_at",
            },
        )
        self.assertEqual(by_body[0]["conversation_id"], conv["id"])
        self.assertEqual(by_body[0]["title"], "FTS chat")
        self.assertEqual(by_body[0]["sender"], "zelda")
        self.assertIn("quixotic", by_body[0]["snippet"].lower())
        self.assertEqual(by_body[0]["created_at"], first["created_at"])

        by_sender = self.store.search_messages("zelda")
        self.assertEqual(
            [item["message_id"] for item in by_sender], [first["id"]]
        )
        self.assertEqual(self.store.search_messages(""), [])
        self.assertEqual(self.store.search_messages("   "), [])

    def test_trigger_update_and_delete_keep_fts_in_sync(self):
        conv, message = self._conv_with_message(
            "Sync chat", "alice", "alphaoldterm starts here"
        )
        self.assertEqual(
            [item["message_id"] for item in self.store.search_messages("alphaoldterm")],
            [message["id"]],
        )
        self.store.connection.execute(
            "UPDATE messages SET body = ? WHERE id = ?",
            ("betanewterm starts here", message["id"]),
        )
        self.assertEqual(self.store.search_messages("alphaoldterm"), [])
        self.assertEqual(
            [item["message_id"] for item in self.store.search_messages("betanewterm")],
            [message["id"]],
        )
        self.store.connection.execute(
            "UPDATE messages SET sender = ? WHERE id = ?",
            ("renamedperson", message["id"]),
        )
        self.assertEqual(self.store.search_messages("alice"), [])
        self.assertEqual(
            [
                item["message_id"]
                for item in self.store.search_messages("renamedperson")
            ],
            [message["id"]],
        )

        _conv2, doomed = self._conv_with_message(
            "Delete chat", "carol", "deleteterm body"
        )
        self.assertEqual(
            [item["message_id"] for item in self.store.search_messages("deleteterm")],
            [doomed["id"]],
        )
        self.store.connection.execute(
            "DELETE FROM messages WHERE id = ?", (doomed["id"],)
        )
        self.assertEqual(self.store.search_messages("deleteterm"), [])
        self.assertEqual(conv["title"], "Sync chat")

    def test_legacy_v7_upgrade_backfills_search_immediately(self):
        statements = (
            store_module._V1_STATEMENTS
            + store_module._V2_STATEMENTS
            + store_module._V3_STATEMENTS
            + store_module._V4_STATEMENTS
            + store_module._V5_STATEMENTS
            + store_module._V6_STATEMENTS
            + store_module._V7_STATEMENTS
        )
        stamp = "2026-01-01T00:00:00Z"
        with tempfile.TemporaryDirectory(**_tmp_kwargs()) as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    "version INTEGER PRIMARY KEY, description TEXT NOT NULL, "
                    "applied_at TEXT NOT NULL)"
                )
                for statement in statements:
                    conn.execute(statement)
                for version, description, _stmts in store_module._MIGRATIONS[:7]:
                    conn.execute(
                        "INSERT INTO schema_migrations"
                        "(version, description, applied_at) VALUES (?, ?, ?)",
                        (version, description, stamp),
                    )
                conn.execute(
                    "INSERT INTO conversations"
                    "(id, project_id, title, channel, status, created_by, "
                    "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (1, None, "Legacy chat", "shared", "open", "tester", stamp, stamp),
                )
                conn.execute(
                    "INSERT INTO messages"
                    "(id, conversation_id, sender, recipient, kind, body, "
                    "reply_to, status, created_at, to_participant, approval_state) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        1,
                        1,
                        "legacysender",
                        None,
                        "message",
                        "legacyquixote preserved body",
                        None,
                        "sent",
                        stamp,
                        None,
                        None,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            upgraded = BridgeStore(db_path)
            try:
                versions = [
                    int(row[0])
                    for row in upgraded.connection.execute(
                        "SELECT version FROM schema_migrations ORDER BY version"
                    ).fetchall()
                ]
                self.assertEqual(versions, [1, 2, 3, 4, 5, 6, 7, 8])
                found = upgraded.search_messages("legacyquixote")
                self.assertEqual([item["message_id"] for item in found], [1])
                self.assertEqual(found[0]["title"], "Legacy chat")
                preserved = upgraded.get_message(1)
                self.assertIsNotNone(preserved)
                assert preserved is not None
                self.assertEqual(preserved["body"], "legacyquixote preserved body")
                self.assertEqual(preserved["sender"], "legacysender")
                fts_count = upgraded.connection.execute(
                    "SELECT COUNT(*) FROM messages_fts"
                ).fetchone()[0]
                self.assertEqual(int(fts_count), 1)
            finally:
                upgraded.close()

            reopened = BridgeStore(db_path)
            try:
                fts_count = reopened.connection.execute(
                    "SELECT COUNT(*) FROM messages_fts"
                ).fetchone()[0]
                self.assertEqual(int(fts_count), 1)
                self.assertEqual(
                    [
                        item["message_id"]
                        for item in reopened.search_messages("legacyquixote")
                    ],
                    [1],
                )
            finally:
                reopened.close()

    def test_soft_deleted_conversation_excluded_from_search(self):
        conv_a, msg_a = self._conv_with_message(
            "Deleted chat", "amy", "sharedharbor onlyinavisible note"
        )
        conv_b, msg_b = self._conv_with_message(
            "Live chat", "ben", "sharedharbor live note"
        )
        self.store.delete_conversation(conv_a["id"])
        shared = self.store.search_messages("sharedharbor")
        self.assertEqual(
            [item["message_id"] for item in shared], [msg_b["id"]]
        )
        self.assertTrue(
            all(
                item["conversation_id"] != conv_a["id"] for item in shared
            )
        )
        self.assertEqual(self.store.search_messages("onlyinavisible"), [])
        self.assertEqual(msg_a["conversation_id"], conv_a["id"])
        self.assertEqual(conv_b["title"], "Live chat")

    def test_search_escaping_operators_do_not_crash(self):
        _conv, message = self._conv_with_message(
            "Escape chat", "ellen", "alpha beta gamma note"
        )
        self.assertEqual(
            [item["message_id"] for item in self.store.search_messages("alpha")],
            [message["id"]],
        )
        tricky_queries = [
            "NEAR( alpha",
            "NEAR(alpha beta)",
            "alpha *",
            "-alpha",
            '"alpha',
            'alpha" OR beta',
            "*",
            "-",
            "alpha' OR '1'='1",
            "((( alpha )))",
        ]
        for query in tricky_queries:
            with self.subTest(query=query):
                results = self.store.search_messages(query)
                self.assertIsInstance(results, list)
                self.assertLessEqual(len(results), 100)

    def test_search_limit_clamp(self):
        conv = self.store.create_conversation("Limit chat")
        for word in ("one", "two", "three"):
            self.store.add_message(
                conv["id"], "frank", f"limitword {word} body"
            )
        self.assertEqual(len(self.store.search_messages("limitword", limit=0)), 3)
        self.assertEqual(len(self.store.search_messages("limitword", limit=-5)), 3)
        self.assertEqual(
            len(self.store.search_messages("limitword", limit=99999)), 3
        )
        self.assertEqual(len(self.store.search_messages("limitword", limit=1)), 1)
        self.assertEqual(len(self.store.search_messages("limitword", limit=2)), 2)
        self.assertEqual(
            len(self.store.search_messages("limitword", limit="bogus")), 3
        )
        for bad_limit in (0, -5, 99999):
            self.assertLessEqual(
                len(self.store.search_messages("limitword", limit=bad_limit)), 100
            )

    def test_pins_and_packs_crud_validation_and_move(self):
        conv, first = self._conv_with_message(
            "Pins chat", "gina", "first pinned body"
        )
        second = self.store.add_message(conv["id"], "gina", "second pinned body")
        third = self.store.add_message(conv["id"], "gina", "third pinned body")
        _ = third

        pin_second = self.store.pin_message(second["id"], "  favorites  ")
        self.assertEqual(
            set(pin_second.keys()), {"message_id", "pack_name", "pinned_at"}
        )
        self.assertEqual(pin_second["message_id"], second["id"])
        self.assertEqual(pin_second["pack_name"], "favorites")
        self.assertTrue(pin_second["pinned_at"])

        duplicate = self.store.pin_message(second["id"], "favorites")
        self.assertEqual(duplicate, pin_second)

        pin_first = self.store.pin_message(first["id"], "favorites")
        self.assertEqual(pin_first["pack_name"], "favorites")

        packs = self.store.list_memory_packs()
        self.assertEqual(len(packs), 1)
        self.assertEqual(
            set(packs[0].keys()), {"pack_name", "count", "updated_at"}
        )
        self.assertEqual(packs[0]["pack_name"], "favorites")
        self.assertEqual(packs[0]["count"], 2)
        self.assertEqual(packs[0]["updated_at"], pin_first["pinned_at"])

        pack = self.store.get_memory_pack("favorites")
        self.assertIsNotNone(pack)
        assert pack is not None
        self.assertEqual(pack["pack_name"], "favorites")
        self.assertEqual(
            [item["message_id"] for item in pack["items"]],
            [second["id"], first["id"]],
        )
        self.assertEqual(
            set(pack["items"][0].keys()),
            {"message_id", "conversation_id", "sender", "body", "created_at"},
        )
        self.assertEqual(pack["items"][0]["body"], "second pinned body")
        self.assertEqual(pack["items"][0]["sender"], "gina")
        self.assertEqual(pack["items"][0]["conversation_id"], conv["id"])

        with self.assertRaises(ValueError):
            self.store.pin_message(first["id"], "")
        with self.assertRaises(ValueError):
            self.store.pin_message(first["id"], "   ")
        with self.assertRaises(ValueError):
            self.store.pin_message(first["id"], "x" * 61)
        with self.assertRaises(KeyError):
            self.store.pin_message(9999, "favorites")

        self.assertTrue(self.store.unpin_message(second["id"]))
        self.assertFalse(self.store.unpin_message(second["id"]))
        pack_after = self.store.get_memory_pack("favorites")
        assert pack_after is not None
        self.assertEqual(
            [item["message_id"] for item in pack_after["items"]], [first["id"]]
        )

        moved = self.store.pin_message(first["id"], "other-pack")
        self.assertEqual(moved["pack_name"], "other-pack")
        self.assertIsNone(self.store.get_memory_pack("favorites"))
        self.assertEqual(
            [item["pack_name"] for item in self.store.list_memory_packs()],
            ["other-pack"],
        )

        self.assertTrue(self.store.delete_memory_pack("other-pack"))
        self.assertFalse(self.store.delete_memory_pack("other-pack"))
        self.assertIsNone(self.store.get_memory_pack("other-pack"))
        self.assertEqual(self.store.list_memory_packs(), [])

    def test_pins_survive_soft_delete_while_search_excludes(self):
        conv_a, msg_a = self._conv_with_message(
            "Pinned deleted chat", "henry", "pinnedharborlight shines"
        )
        pin = self.store.pin_message(msg_a["id"], "keepme")
        self.assertEqual(pin["pack_name"], "keepme")
        self.assertEqual(
            [
                item["message_id"]
                for item in self.store.search_messages("pinnedharborlight")
            ],
            [msg_a["id"]],
        )
        self.store.delete_conversation(conv_a["id"])
        self.assertEqual(self.store.search_messages("pinnedharborlight"), [])
        pack = self.store.get_memory_pack("keepme")
        self.assertIsNotNone(pack)
        assert pack is not None
        self.assertEqual(
            [item["message_id"] for item in pack["items"]], [msg_a["id"]]
        )
        self.assertEqual(pack["items"][0]["body"], "pinnedharborlight shines")
        self.assertEqual(
            self.store.list_memory_packs()[0]["pack_name"], "keepme"
        )


class FtsMemoryHttpTests(unittest.TestCase):
    def setUp(self):
        self.store = BridgeStore(":memory:")
        self.server, self.token = make_server(port=0, store=self.store)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        base = f"http://127.0.0.1:{int(self.server.server_address[1])}"
        self.client = BridgeClient(base, token=self.token)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def test_http_search_and_memory_roundtrip(self):
        conv = self.client.create_conversation("HTTP FTS")
        first = self.client.send_message(
            conv["id"], "http-sender", "httplight lantern message"
        )
        second = self.client.send_message(
            conv["id"], "http-sender", "httplight second message"
        )

        results = self.client.search_messages("httplight")["results"]
        self.assertEqual(
            {item["message_id"] for item in results},
            {first["id"], second["id"]},
        )
        limited = self.client.search_messages("httplight", limit=1)["results"]
        self.assertEqual(len(limited), 1)
        self.assertEqual(self.client.search_messages("")["results"], [])

        pin = self.client.pin_message(first["id"], "http-pack")
        self.assertEqual(pin["message_id"], first["id"])
        self.assertEqual(pin["pack_name"], "http-pack")
        self.assertTrue(pin["pinned_at"])
        self.assertEqual(
            self.client.pin_message(first["id"], "http-pack"), pin
        )

        packs = self.client.list_memory_packs()["packs"]
        self.assertEqual(len(packs), 1)
        self.assertEqual(packs[0]["pack_name"], "http-pack")
        self.assertEqual(packs[0]["count"], 1)

        pack = self.client.get_memory_pack("http-pack")
        self.assertEqual(pack["pack_name"], "http-pack")
        self.assertEqual(
            [item["message_id"] for item in pack["items"]], [first["id"]]
        )
        self.assertEqual(pack["items"][0]["body"], "httplight lantern message")

        self.assertEqual(
            self.client.unpin_message(first["id"]), {"deleted": True}
        )
        self.assertEqual(
            self.client.unpin_message(first["id"]), {"deleted": False}
        )
        self.assertEqual(self.client.list_memory_packs()["packs"], [])

        with self.assertRaises(BridgeError) as missing:
            self.client.get_memory_pack("no-such-pack")
        self.assertEqual(missing.exception.status, 404)

        self.client.pin_message(first["id"], "http-pack")
        self.client.pin_message(second["id"], "http-pack")
        pack_two = self.client.get_memory_pack("http-pack")
        self.assertEqual(
            [item["message_id"] for item in pack_two["items"]],
            [first["id"], second["id"]],
        )
        self.assertEqual(
            self.client.delete_memory_pack("http-pack"), {"deleted": True}
        )
        self.assertEqual(
            self.client.delete_memory_pack("http-pack"), {"deleted": False}
        )
        with self.assertRaises(BridgeError) as gone:
            self.client.get_memory_pack("http-pack")
        self.assertEqual(gone.exception.status, 404)

    def test_http_pin_validation_errors(self):
        conv = self.client.create_conversation("HTTP pin errors")
        message = self.client.send_message(conv["id"], "ivan", "error body")

        with self.assertRaises(BridgeError) as unknown_ctx:
            self.client.pin_message(9999, "some-pack")
        self.assertEqual(unknown_ctx.exception.status, 404)

        with self.assertRaises(BridgeError) as empty_ctx:
            self.client.pin_message(message["id"], "")
        self.assertEqual(empty_ctx.exception.status, 400)

        with self.assertRaises(BridgeError) as long_ctx:
            self.client.pin_message(message["id"], "y" * 61)
        self.assertEqual(long_ctx.exception.status, 400)


if __name__ == "__main__":
    unittest.main()
