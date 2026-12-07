"""Save files survive corruption, concurrent writers and failed previews."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import gacha_lib as gl
import savedata_lib as sd
import savedata_server as dashboard
import state_store

HERE = Path(__file__).resolve().parent


class StateFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(TemporaryDirectory()))
        self.slots = self.dir / "slots.json"
        self.gacha = self.dir / "gacha.json"
        self.enterContext(patch.object(sd, "STATE_PATH", str(self.slots)))
        self.enterContext(patch.object(gl, "STATE_PATH", str(self.gacha)))

    def corrupt_copies(self, path):
        return sorted(self.dir.glob(path.name + ".corrupt-*"))

    def test_write_keeps_previous_good_file_as_backup(self):
        first = sd.load_state()
        sd.create_slot("second")
        backup = json.loads(Path(str(self.slots) + ".bak").read_text(encoding="utf-8"))
        self.assertEqual(backup, first)
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_damaged_slots_are_restored_from_backup_not_reset(self):
        sd.load_state()
        slot = sd.create_slot("keep me")
        sd.create_slot("latest")  # backup now holds the state with "keep me"
        self.slots.write_text("{ truncated", encoding="utf-8")
        state = sd.load_state()
        self.assertIn(slot["id"], [s["id"] for s in state["slots"]])
        self.assertEqual(len(self.corrupt_copies(self.slots)), 1)
        self.assertEqual(json.loads(self.slots.read_text(encoding="utf-8")), state)

    def test_damaged_file_without_backup_raises_and_is_left_alone(self):
        for path, load in ((self.slots, sd.load_state), (self.gacha, gl.load_state)):
            path.write_text('{"slots": "not a container"}', encoding="utf-8")
            with self.assertRaises(state_store.StateCorruptError):
                load()
            self.assertEqual(path.read_text(encoding="utf-8"), '{"slots": "not a container"}')
            self.assertEqual(len(self.corrupt_copies(path)), 1)

    def test_gacha_state_is_not_wiped_by_a_damaged_read(self):
        state = gl.load_state()
        gl.slot_state(state, "noah")["charaSkins"]["101"] = {"charaSkinId": 101}
        gl.save_state(state)
        gl.save_state(gl.load_state())
        self.gacha.write_bytes(b"\xff\xfe not json")
        self.assertIn("101", gl.load_state()["slots"]["noah"]["charaSkins"])

    def test_threads_adding_jewels_do_not_lose_updates(self):
        slot_id = sd.load_state()["slots"][0]["id"]
        before = int(sd.load_state()["slots"][0]["overrides"]["freeJewel"])
        workers = [threading.Thread(target=sd.add_jewels, args=(slot_id, 1, 0))
                   for _ in range(20)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(sd.load_state()["slots"][0]["overrides"]["freeJewel"], before + 20)

    def test_two_processes_adding_jewels_do_not_lose_updates(self):
        before = int(sd.load_state()["slots"][0]["overrides"]["freeJewel"])
        script = (
            "import sys; sys.path.insert(0, sys.argv[1])\n"
            "import savedata_lib as sd\n"
            "sd.STATE_PATH = sys.argv[2]\n"
            "for _ in range(25): sd.add_jewels('noah', 1, 0)\n"
        )
        procs = [subprocess.Popen([sys.executable, "-c", script, str(HERE), str(self.slots)])
                 for _ in range(2)]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 0)
        self.assertEqual(sd.load_state()["slots"][0]["overrides"]["freeJewel"], before + 50)

    def test_lock_excludes_another_process(self):
        lock_path = self.dir / "other.lock"
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time; sys.path.insert(0, sys.argv[1])\n"
             "import state_store\n"
             "lock = state_store.StateLock(sys.argv[2])\n"
             "lock.acquire(); print('held', flush=True); time.sleep(3); lock.release()\n",
             str(HERE), str(lock_path)],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        with self.assertRaises(TimeoutError):
            state_store.StateLock(str(lock_path), timeout=0.3).acquire()
        holder.wait(timeout=30)
        with state_store.StateLock(str(lock_path), timeout=5):
            pass


class CreditTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(sd, "STATE_PATH", str(temp / "slots.json")))
        self.enterContext(patch.object(gl, "STATE_PATH", str(temp / "gacha.json")))

    def test_failed_preview_does_not_reset_balance(self):
        slot = sd.create_slot("no stored balance")
        sd.update_slot(slot["id"], overrides={"freeJewel": None, "paidJewel": None})
        sd.select_slot(slot["id"])
        with patch.object(dashboard, "_profile", side_effect=FileNotFoundError("top")):
            self.assertIsNone(dashboard._credit(100, 0))
        overrides = sd.get_active_slot()["overrides"]
        self.assertNotIn("freeJewel", overrides)

    def test_credit_adds_to_shown_balance_and_records_purchase_once(self):
        slot = sd.create_slot("no stored balance")
        sd.update_slot(slot["id"], overrides={"freeJewel": None, "paidJewel": None})
        sd.select_slot(slot["id"])
        with patch.object(dashboard, "_profile", return_value={"jewel": {"free": 40, "paid": 2}}):
            updated = dashboard._credit(10, 5, {"productId": "p"})
        self.assertEqual((updated["overrides"]["freeJewel"], updated["overrides"]["paidJewel"]),
                         (50, 7))
        self.assertEqual(sd.get_active_slot()["purchases"], [{"productId": "p"}])


if __name__ == "__main__":
    unittest.main()
