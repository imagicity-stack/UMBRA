"""Core tests. Run:  python -m unittest discover -s tests -v"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from umbra import config as config_mod  # noqa: E402
from umbra.accesslog import AccessLog, verify  # noqa: E402
from umbra.fusion import Fusion  # noqa: E402
from umbra.memory import RingMemory  # noqa: E402
from umbra.simulate import Simulator  # noqa: E402
from umbra.vault import Vault, keygen, unseal  # noqa: E402
from umbra.vision import AggressionScorer, Tracker  # noqa: E402


class _Log:
    def append(self, *a, **k):
        pass


class _FakeHub:
    def __init__(self):
        self.memory = RingMemory(600)
        self.log = _Log()


def _jpeg():
    import cv2
    ok, buf = cv2.imencode(".jpg", np.full((90, 160, 3), 120, np.uint8))
    return buf.tobytes()


class MemoryTest(unittest.TestCase):
    def test_old_data_is_dropped(self):
        m = RingMemory(seconds=10)
        now = time.time()
        m.add_frame(now - 30, b"old")
        m.add_frame(now, b"new")
        s = m.snapshot()
        self.assertEqual([f[1] for f in s.frames], [b"new"])
        self.assertEqual(m.stats()["disk_bytes"], 0)


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.info = keygen(self.tmp / "keys", "A", "B")
        self.vault = Vault(self.tmp / "vault", self.info["public_key"])
        m = RingMemory(600)
        now = time.time()
        for i in range(20):
            m.add_frame(now - 2 + i * 0.1, _jpeg())
            m.add_audio(now - 2 + i * 0.1, np.zeros(1600, np.int16).tobytes())
            m.add_pose(now - 2 + i * 0.1, [{"id": 1, "kp": [[0.5, 0.5]] * 13}])
        m.add_label(now, "sound", "Screaming", 0.8)
        self.snap = m.snapshot()

    def test_seal_and_unseal_needs_both_shares(self):
        rec = self.vault.seal(self.snap, "abc123def0", "A", "alert", "Corridor", ["sound: Screaming"])
        path = self.tmp / "vault" / f"{rec['record']}.sealed"
        raw = path.read_bytes()
        self.assertNotIn(b"Screaming", raw.split(b"\n", 2)[2])  # body is encrypted
        res = unseal(path, self.info["shares"]["A"], self.info["shares"]["B"], self.tmp / "out")
        out = Path(res["out"])
        self.assertEqual(res["meta"]["frames"], 20)
        self.assertTrue((out / "audio.wav").exists())
        self.assertIn("Screaming", (out / "signals.jsonl").read_text())
        with self.assertRaises(Exception):
            unseal(path, self.info["shares"]["A"], self.info["shares"]["A"], self.tmp / "out2")

    def test_shred_and_hold(self):
        rec = self.vault.seal(self.snap, "abc123def0", "A", "alert", "Corridor", [])
        self.assertTrue(self.vault.hold(rec["record"], "complaint"))
        self.assertTrue(self.vault.records()[0]["hold"])
        self.assertTrue(self.vault.shred(rec["record"]))
        self.assertEqual(self.vault.records(), [])


class LogTest(unittest.TestCase):
    def test_chain_detects_edits(self):
        p = Path(tempfile.mkdtemp()) / "access.log"
        log = AccessLog(p)
        for i in range(5):
            log.append("event", n=i)
        self.assertTrue(verify(p)[0])
        lines = p.read_text().splitlines()
        e = json.loads(lines[2]); e["actor"] = "someone else"; lines[2] = json.dumps(e)
        p.write_text("\n".join(lines) + "\n")
        self.assertFalse(verify(p)[0])
        # deleting a line is caught too
        q =Path(tempfile.mkdtemp()) / "access.log"
        log2 = AccessLog(q)
        for i in range(4):
            log2.append("event", n=i)
        ls = q.read_text().splitlines(); del ls[1]; q.write_text("\n".join(ls) + "\n")
        self.assertFalse(verify(q)[0])

    def test_two_programs_share_one_chain(self):
        p = Path(tempfile.mkdtemp()) / "access.log"
        device, tool = AccessLog(p), AccessLog(p)
        for i in range(6):
            (device if i % 2 else tool).append("event", n=i)
        self.assertEqual(verify(p)[:2], (True, 6))


class FusionTest(unittest.TestCase):
    def test_levels(self):
        f = Fusion(window_s=5, sustained_s=15, watch_hold_s=30)
        t = 1000.0
        f.add(t, "sound", "Shout", 0.7)
        self.assertEqual(f.evaluate(t).level, "watch")
        f.add(t + 1, "vision", "rush", 0.8)
        self.assertEqual(f.evaluate(t + 1).level, "alert")
        f.add(t + 2, "words", "बचाओ", 1.0)
        self.assertEqual(f.evaluate(t + 2).level, "emergency")
        self.assertEqual(f.evaluate(t + 100).level, "calm")

    def test_tv_alone_is_only_watch(self):
        f = Fusion()
        for i in range(8):
            f.add(500 + i * 0.5, "sound", "Shout", 0.75)
        self.assertEqual(f.evaluate(504).level, "watch")


class ScorerTest(unittest.TestCase):
    def _run(self, scene, seconds, start=0.0):
        cfg = config_mod.load()
        sim = Simulator(cfg, _FakeHub())
        sim.scene, sim.scene_t = scene, start
        tracker, scorer = Tracker(), AggressionScorer(cfg["vision"]["strike_speed"], cfg["vision"]["rush_speed"], cfg["vision"]["fall_drop"])
        events = []
        t = start
        while t < start + seconds:
            people = tracker.assign(t, sim._poses(t))
            events += [(t, k) for k, *_ in scorer.update(t, people)]
            t += 0.1
        return events

    def test_normal_walking_is_quiet(self):
        self.assertEqual(self._run("normal", 30, start=50.0), [])

    def test_push_is_detected(self):
        kinds = {k for _, k in self._run("push", 3.0, start=10.0)}
        self.assertTrue({"rush", "strike", "fall"} <= kinds, kinds)

    def test_long_fight_is_sustained(self):
        ev = self._run("fight", 19.0, start=20.0)
        strikes = [t for t, k in ev if k == "strike"]
        self.assertGreater(strikes[-1] - strikes[0], 15)


if __name__ == "__main__":
    unittest.main()
