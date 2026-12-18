"""Rehearsal mode: a virtual room with two stick figures and scripted scenes.

No camera or microphone needed. The simulated stick figures go through the
REAL tracker, aggression scorer, tamper check, fusion engine, memory, vault
and alerts, so this mode tests the whole system end to end.

Scenes (buttons on the dashboard):
  normal    two people walk and talk
  tv        a loud fight is heard from a TV, but nobody moves      -> Watch only
  push      one person rushes, pushes, the other falls             -> Watch (vision only)
  bachao    someone shouts a distress word                         -> Watch (words only)
  incident  push + scream + "bachao" together                      -> Emergency
  fight     repeated blows for 18 seconds                          -> Emergency (sustained)
  cover     the camera is covered                                  -> Tamper alert
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from . import skeleton as sk
from .vision import AggressionScorer, CameraTamper, Tracker

ACTIONS = ["normal", "tv", "push", "bachao", "incident", "fight", "cover", "uncover"]
T_UNIT = 0.13      # torso length in normalised image height
HIP_Y = 0.56
ASPECT = 16 / 9


def ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def lerp(a, b, r):
    return (a[0] + (b[0] - a[0]) * r, a[1] + (b[1] - a[1]) * r)


def make_person(cx, phase, facing=1, reach=0.0, fall=0.0, hip_y=HIP_Y):
    """Return 13 normalised keypoints for a stick figure."""
    s = math.sin(phase)
    body = [
        (0.0, -1.42),                              # nose
        (-0.22, -1.0), (0.22, -1.0),               # shoulders
        (-0.30, -0.55), (0.30, -0.55),             # elbows
        (-0.34 - 0.10 * s, -0.12), (0.34 + 0.10 * s, -0.12),  # wrists
        (-0.15, 0.0), (0.15, 0.0),                 # hips
        (-0.15 + 0.12 * s, 0.9), (0.15 - 0.12 * s, 0.9),      # knees
        (-0.15 + 0.25 * s, 1.8), (0.15 - 0.25 * s, 1.8),      # ankles
    ]
    if reach > 0:
        el, wr = (sk.REL, sk.RWR) if facing > 0 else (sk.LEL, sk.LWR)
        body[el] = lerp(body[el], (facing * 0.62, -0.95), reach)
        body[wr] = lerp(body[wr], (facing * 1.28, -0.95), reach)
    if fall:
        phi = math.radians(fall)
        piv = (0.0, 1.8)
        out = []
        for x, y in body:
            rx, ry = x - piv[0], y - piv[1]
            out.append((piv[0] + rx * math.cos(phi) - ry * math.sin(phi),
                        piv[1] + rx * math.sin(phi) + ry * math.cos(phi)))
        body = out
    return [(cx + x * T_UNIT / ASPECT, hip_y + y * T_UNIT) for x, y in body]


class Simulator(threading.Thread):
    def __init__(self, cfg, hub):
        super().__init__(daemon=True, name="simulator")
        self.cfg, self.hub = cfg, hub
        v, t = cfg["vision"], cfg["tamper"]
        self.tracker = Tracker()
        self.scorer = AggressionScorer(v["strike_speed"], v["rush_speed"], v["fall_drop"], ASPECT)
        self.tamper = CameraTamper(t["dark_threshold"], t["flat_threshold"], t["seconds"])
        self.stop_flag = threading.Event()
        self.scene, self.scene_t = "normal", time.time()
        self.covered = False
        self.sound_until, self.sound_kinds = 0.0, []
        self.pending_words: list[tuple[float, str]] = []
        self.rng = np.random.default_rng(7)
        self.hub.memory.aspect = ASPECT

    # ---- scene control ----------------------------------------------------
    def trigger(self, action: str) -> str:
        now = time.time()
        if action not in ACTIONS:
            return "unknown scene"
        if action == "cover":
            self.covered = True
        elif action == "uncover":
            self.covered = False
        elif action == "tv":
            self.sound_until, self.sound_kinds = now + 4, [("Shout", 0.74), ("Screaming", 0.58)]
        elif action == "bachao":
            self.pending_words.append((now + 0.2, "बचाओ"))
        elif action == "incident":
            self.scene, self.scene_t = "push", now
            self.sound_until, self.sound_kinds = now + 3.5, [("Screaming", 0.81), ("Slap, smack", 0.52)]
            self.pending_words.append((now + 1.6, "बचाओ"))
        elif action == "fight":
            self.scene, self.scene_t = "fight", now
            self.sound_until, self.sound_kinds = now + 18, [("Shout", 0.66), ("Thump, thud", 0.48)]
        else:
            self.scene, self.scene_t = action, now
        self.hub.log.append("simulation_scene", scene=action)
        return f"scene: {action}"

    # ---- choreography ------------------------------------------------------
    def _poses(self, now):
        u = now - self.scene_t
        ph_a, ph_b = now * 2.2, now * 1.9 + 1.3
        a_x = 0.34 + 0.035 * math.sin(now * 0.45)
        b_x = 0.66 + 0.035 * math.sin(now * 0.37 + 1.0)
        a = dict(cx=a_x, phase=ph_a, facing=1)
        b = dict(cx=b_x, phase=ph_b, facing=-1)

        if self.scene == "push":
            a_rest = 0.34
            if u < 3:
                a["cx"] = a_rest + 0.15 * ease(u / 0.7)
            else:
                a["cx"] = a_rest + 0.15 * (1 - ease((u - 3) / 2.0))
            a["reach"] = ease((u - 0.55) / 0.2) * (1 - ease((u - 1.6) / 0.6))
            b["cx"] = 0.66 + 0.05 * ease((u - 0.75) / 0.3)
            b["fall"] = 82 * ease((u - 0.8) / 0.55) * (1 - ease((u - 7) / 1.5))
            b["phase"] = 0 if u > 0.8 else ph_b
            if u > 9:
                self.scene = "normal"
        elif self.scene == "fight":
            a["cx"] = 0.34 + 0.16 * ease(u / 0.8)
            b["cx"] = 0.65
            a["phase"] = b["phase"] = 0
            if 1.0 < u < 18:
                a["reach"] = 0.5 + 0.5 * math.sin((u - 1.0) * 2 * math.pi * 1.6 - math.pi / 2)
                b["cx"] = 0.65 + 0.012 * math.sin(u * 9)
            if u > 18:
                a["cx"] = 0.50 - 0.16 * ease((u - 18) / 2)
            if u > 21:
                self.scene = "normal"
        return [make_person(**a), make_person(**b)]

    # ---- frames and audio ----------------------------------------------------
    def _frame(self, people_kp):
        import cv2

        w, h = 640, 360
        if self.covered:
            return np.full((h, w, 3), 4, np.uint8)
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (48, 44, 40)
        cv2.rectangle(img, (0, int(h * 0.80)), (w, h), (70, 66, 60), -1)
        cv2.rectangle(img, (40, 40), (180, 230), (90, 80, 70), -1)        # a door
        cv2.rectangle(img, (460, 70), (600, 160), (110, 104, 96), -1)    # a notice board
        for kp in people_kp:
            pts = [(int(x * w), int(y * h)) for x, y in kp]
            for a, b in sk.EDGES:
                cv2.line(img, pts[a], pts[b], (210, 205, 200), 6, cv2.LINE_AA)
            cv2.circle(img, pts[sk.NOSE], 15, (210, 205, 200), -1, cv2.LINE_AA)
        img = cv2.add(img, self.rng.integers(0, 12, img.shape, dtype=np.uint8))
        return img

    def _audio(self, loud: bool, n: int):
        amp = 9000 if loud else 260
        x = self.rng.normal(0, amp, n)
        return np.clip(x, -32767, 32767).astype(np.int16).tobytes()

    # ---- loop ----------------------------------------------------------------
    def run(self):
        import cv2

        rate = int(self.cfg["memory"]["audio_rate"])
        frame_gap = 1.0 / self.cfg["memory"]["video_fps"]
        quality = [int(cv2.IMWRITE_JPEG_QUALITY), int(self.cfg["memory"]["jpeg_quality"])]
        last_frame = last_audio = last_sound_fire = 0.0
        self.hub.log.append("simulator_started", scenes=ACTIONS)
        while not self.stop_flag.is_set():
            now = time.time()
            people_kp = [] if self.covered else self._poses(now)
            people = self.tracker.assign(now, people_kp)
            self.hub.memory.add_pose(now, people)
            for kind, score, detail in self.scorer.update(now, people):
                self.hub.signal("vision", kind, score, detail)
            self.hub.update_vision(people, ASPECT, self.scorer.motion_level)

            if now - last_frame >= frame_gap:
                last_frame = now
                frame = self._frame(people_kp)
                ok, jpg = cv2.imencode(".jpg", frame, quality)
                if ok:
                    self.hub.memory.add_frame(now, jpg.tobytes())
                gray = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
                msg = self.tamper.check(now, gray)
                if msg:
                    self.hub.tamper("camera", msg)

            loud = now < self.sound_until
            if now - last_audio >= 0.25:
                last_audio = now
                self.hub.memory.add_audio(now, self._audio(loud, rate // 4))
                if loud:
                    kind, score = self.sound_kinds[int(now * 2) % len(self.sound_kinds)]
                    self.hub.update_sound(0.75 + 0.2 * self.rng.random(), kind, score)
                else:
                    self.hub.update_sound(0.04 + 0.03 * self.rng.random(), "Speech", 0.41)
            if loud and now - last_sound_fire >= 0.7:
                last_sound_fire = now
                kind, score = self.sound_kinds[int(now * 2) % len(self.sound_kinds)]
                self.hub.signal("sound", kind, score, "simulated")

            for item in list(self.pending_words):
                if now >= item[0]:
                    self.pending_words.remove(item)
                    self.hub.signal("words", item[1], 1.0, "simulated")
            time.sleep(0.1)
