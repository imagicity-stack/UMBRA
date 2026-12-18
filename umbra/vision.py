"""Camera, pose estimation and the aggression scorer.

The camera frame is turned into stick figures straight away. The scorer only
ever looks at stick figures: it never sees faces, skin, clothes or identity.

What it looks for (all measured in torso-lengths, so distance from the camera
does not matter):
  strike : a wrist moving very fast while close to another person
  rush   : two people closing the gap between them very fast
  fall   : hips dropping sharply while the body turns horizontal
"""

from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np

from . import skeleton as sk


# ====================================================================== tracker
class Tracker:
    """Keeps the same id on the same person from frame to frame."""

    def __init__(self, max_jump: float = 0.25):
        self.max_jump = max_jump
        self.tracks: dict[int, tuple] = {}  # id -> (center, last_seen)
        self.next_id = 1

    def assign(self, t: float, people_kp: list) -> list[dict]:
        centers = [sk.hip_center(kp) for kp in people_kp]
        free = dict(self.tracks)
        out = []
        for kp, c in sorted(zip(people_kp, centers), key=lambda x: x[1][0]):
            best, best_d = None, self.max_jump
            for tid, (tc, _) in free.items():
                d = sk.dist(c, tc)
                if d < best_d:
                    best, best_d = tid, d
            if best is None:
                best = self.next_id
                self.next_id += 1
            else:
                free.pop(best)
            self.tracks[best] = (c, t)
            out.append({"id": best, "kp": [[round(x, 4), round(y, 4)] for x, y in kp]})
        for tid in list(self.tracks):
            if t - self.tracks[tid][1] > 2.0:
                del self.tracks[tid]
        return out


# ====================================================================== scorer
class AggressionScorer:
    def __init__(self, strike_speed=3.0, rush_speed=1.4, fall_drop=0.9, aspect=16 / 9):
        self.strike_speed = strike_speed
        self.rush_speed = rush_speed
        self.fall_drop = fall_drop
        self.aspect = aspect
        self.hist: dict[int, deque] = {}
        self.last_fire: dict[tuple, float] = {}
        self.motion_level = 0.0

    def _past(self, tid, t, lag=0.25):
        """The history entry closest to `lag` seconds ago."""
        h = self.hist.get(tid)
        if not h or len(h) < 2:
            return None
        target = t - lag
        best = min(h, key=lambda e: abs(e[0] - target))
        if t - best[0] < 0.08:
            return None
        return best

    def _fire(self, events, t, tid, kind, score, detail):
        key = (tid, kind)
        if t - self.last_fire.get(key, 0) < 1.0:
            return
        self.last_fire[key] = t
        events.append((kind, round(min(1.0, score), 2), detail))

    def update(self, t: float, people: list[dict]) -> list[tuple]:
        events: list[tuple] = []
        levels = [0.0]
        now = {p["id"]: sk.scaled(p["kp"], self.aspect) for p in people}

        for tid, kp in now.items():
            self.hist.setdefault(tid, deque(maxlen=40)).append((t, kp))
        for tid in list(self.hist):
            if tid not in now and t - self.hist[tid][-1][0] > 2.0:
                del self.hist[tid]

        ids = list(now)
        for tid in ids:
            kp = now[tid]
            T = sk.torso_len(kp)
            past = self._past(tid, t)
            others = [now[o] for o in ids if o != tid]

            # --- strike: fast wrist near someone else
            if past:
                dt = t - past[0]
                for w in (sk.LWR, sk.RWR):
                    v = sk.dist(kp[w], past[1][w]) / dt / T
                    near = any(
                        min(sk.dist(kp[w], q) for q in o) < 0.9 * sk.torso_len(o) for o in others
                    )
                    if near:
                        levels.append(v / self.strike_speed)
                        if v > self.strike_speed:
                            self._fire(events, t, tid, "strike", v / (2 * self.strike_speed), f"person {tid}, wrist {v:.1f} torso/s")

            # --- fall: hips drop fast and body goes horizontal
            h = self.hist[tid]
            window = [e for e in h if t - e[0] <= 1.0]
            if len(window) >= 3:
                top = min(window, key=lambda e: sk.hip_center(e[1])[1])
                T0 = max(sk.torso_len(e[1]) for e in window)
                drop = (sk.hip_center(kp)[1] - sk.hip_center(top[1])[1]) / T0
                body = (sk.shoulder_center(kp)[0] - sk.hip_center(kp)[0], sk.shoulder_center(kp)[1] - sk.hip_center(kp)[1])
                horizontal = abs(body[0]) > abs(body[1])
                levels.append(drop / self.fall_drop if horizontal else 0)
                if drop > self.fall_drop and horizontal:
                    self._fire(events, t, tid, "fall", drop / (1.5 * self.fall_drop), f"person {tid} went down")

        # --- rush: two people closing in fast
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pa, pb = self._past(a, t), self._past(b, t)
                if not (pa and pb):
                    continue
                Tm = (sk.torso_len(now[a]) + sk.torso_len(now[b])) / 2
                d_now = sk.dist(sk.hip_center(now[a]), sk.hip_center(now[b]))
                d_then = sk.dist(sk.hip_center(pa[1]), sk.hip_center(pb[1]))
                dt = t - min(pa[0], pb[0])
                closing = (d_then - d_now) / dt / Tm
                if d_now < 2.5 * Tm:
                    levels.append(closing / self.rush_speed)
                    if closing > self.rush_speed:
                        self._fire(events, t, (a, b), "rush", closing / (2 * self.rush_speed), f"persons {a} and {b} closing {closing:.1f} torso/s")

        target = max(0.0, min(1.0, max(levels)))
        self.motion_level = max(target, self.motion_level * 0.85)
        return events


def in_zone(kp, zones) -> bool:
    c = sk.hip_center(kp)
    return any(z[0] <= c[0] <= z[2] and z[1] <= c[1] <= z[3] for z in zones)


# ====================================================================== tamper
class CameraTamper:
    def __init__(self, dark=18, flat=7, seconds=3.0):
        self.dark, self.flat, self.seconds = dark, flat, seconds
        self.bad_since = None
        self.reported = False

    def check(self, t, gray_small) -> str | None:
        mean, std = float(gray_small.mean()), float(gray_small.std())
        bad = mean < self.dark or std < self.flat
        if not bad:
            self.bad_since, self.reported = None, False
            return None
        self.bad_since = self.bad_since or t
        if not self.reported and t - self.bad_since >= self.seconds:
            self.reported = True
            return "camera covered or blacked out"
        return None


# ====================================================================== sensor
class VisionSensor(threading.Thread):
    """Reads the camera, keeps frames in RAM, turns people into stick figures."""

    def __init__(self, cfg, hub):
        super().__init__(daemon=True, name="vision")
        self.cfg, self.hub = cfg, hub
        v = cfg["vision"]
        self.zones = v.get("exclude_zones", [])
        self.tracker = Tracker()
        self.scorer = AggressionScorer(v["strike_speed"], v["rush_speed"], v["fall_drop"])
        t = cfg["tamper"]
        self.tamper = CameraTamper(t["dark_threshold"], t["flat_threshold"], t["seconds"])
        self.stop_flag = threading.Event()

    def _open_camera(self):
        v = self.cfg["vision"]
        if v.get("camera") == "picamera":
            from picamera2 import Picamera2  # installed with Raspberry Pi OS
            cam = Picamera2()
            cam.configure(cam.create_video_configuration(main={"size": (1280, 720), "format": "RGB888"}))
            cam.start()
            return ("picamera", cam)
        import cv2
        cap = cv2.VideoCapture(int(v.get("camera_index", 0)))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        if not cap.isOpened():
            raise RuntimeError("Could not open the camera. Check camera_index in config.toml.")
        return ("usb", cap)

    def _read(self, cam):
        kind, dev = cam
        if kind == "picamera":
            rgb = dev.capture_array()
            return True, rgb[:, :, ::-1].copy()  # to BGR for OpenCV
        return dev.read()

    def run(self):
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python import vision as mpv
        from .config import resolve

        v, m = self.cfg["vision"], self.cfg["memory"]
        opts = mpv.PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(resolve(v["model"]))),
            running_mode=mpv.RunningMode.VIDEO,
            num_poses=int(v["max_people"]),
        )
        landmarker = mpv.PoseLandmarker.create_from_options(opts)
        cam = self._open_camera()
        self.hub.log.append("camera_started", detail=v.get("camera", "usb"))
        frame_gap = 1.0 / m["video_fps"]
        last_store = 0.0
        last_ok = time.time()
        t0 = time.monotonic()
        width = int(m["video_width"])
        quality = [int(cv2.IMWRITE_JPEG_QUALITY), int(m["jpeg_quality"])]

        while not self.stop_flag.is_set():
            ok, frame = self._read(cam)
            t = time.time()
            if not ok or frame is None:
                if t - last_ok > 3:
                    self.hub.tamper("camera", "camera disconnected or not sending frames")
                    last_ok = t
                time.sleep(0.05)
                continue
            last_ok = t
            h, w = frame.shape[:2]
            small = cv2.resize(frame, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
            aspect = small.shape[1] / small.shape[0]
            self.scorer.aspect = aspect
            self.hub.memory.aspect = aspect

            # 1) keep the frame in RAM (rolling 10 minutes)
            if t - last_store >= frame_gap:
                ok_jpg, jpg = cv2.imencode(".jpg", small, quality)
                if ok_jpg:
                    self.hub.memory.add_frame(t, jpg.tobytes())
                last_store = t

            # 2) tamper check on a tiny grey thumbnail
            gray = cv2.cvtColor(cv2.resize(small, (64, 36)), cv2.COLOR_BGR2GRAY)
            msg = self.tamper.check(t, gray)
            if msg:
                self.hub.tamper("camera", msg)

            # 3) stick figures
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            ts_ms = int((time.monotonic() - t0) * 1000)
            res = landmarker.detect_for_video(img, ts_ms)
            people_kp = []
            for lms in res.pose_landmarks or []:
                kp = [(lms[i].x, lms[i].y) for i in sk.MP_KEEP]
                if not in_zone(kp, self.zones):
                    people_kp.append(kp)
            people = self.tracker.assign(t, people_kp)
            self.hub.memory.add_pose(t, people)

            # 4) score movement
            for kind, score, detail in self.scorer.update(t, people):
                self.hub.signal("vision", kind, score, detail)
            self.hub.update_vision(people, aspect, self.scorer.motion_level)

        landmarker.close()
