import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agent_bridge.store import BridgeStore

_PRODUCT_ROOT = Path(__file__).resolve().parent.parent

_WORKER = """
import sys
from agent_bridge.store import BridgeStore

db_path, cid, worker = sys.argv[1], int(sys.argv[2]), sys.argv[3]
store = BridgeStore(db_path)
try:
    for i in range(15):
        store.add_message(cid, "alice", f"w{worker}-{i}", to_participant="bob-p")
finally:
    store.close()
"""


class MultiprocTurnRaceTests(unittest.TestCase):
    def test_four_processes_deliver_exactly_max_turns(self):
        tmp_root = Path(r"D:\tmp")
        kwargs = {"dir": str(tmp_root)} if tmp_root.is_dir() else {}
        with tempfile.TemporaryDirectory(**kwargs) as tmp:
            root = Path(tmp)
            db_path = root / "bridge.db"
            store = BridgeStore(db_path)
            store.register_agent("alice", participant_id="alice-p")
            store.register_agent("bob", participant_id="bob-p")
            conv = store.create_conversation(
                "Race", pair_participants=["alice-p", "bob-p"], max_turns=10
            )
            cid = conv["id"]
            store.set_conversation_auto(cid, auto_relay=True, max_turns=10)
            worker = root / "worker.py"
            worker.write_text(_WORKER, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(_PRODUCT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("AGENT_BRIDGE_TOKEN", None)
            procs = []
            for index in range(4):
                procs.append(
                    subprocess.Popen(
                        [sys.executable, str(worker), str(db_path), str(cid), str(index)],
                        cwd=str(_PRODUCT_ROOT),
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )
            for proc in procs:
                _out, err = proc.communicate(timeout=120)
                self.assertEqual(proc.returncode, 0, err)
            store.close()

            check = BridgeStore(db_path)
            try:
                messages = check.list_messages(cid, limit=1000)
                self.assertEqual(len(messages), 60)
                delivered = [m for m in messages if m["approval_state"] is None]
                pending = [
                    m for m in messages if m["approval_state"] == "pending_approval"
                ]
                self.assertEqual(len(delivered), 10)
                self.assertEqual(len(pending), 50)
                conv_after = check.get_conversation(cid)
                self.assertEqual(conv_after["auto_turns_used"], 10)
            finally:
                check.close()


if __name__ == "__main__":
    unittest.main()
