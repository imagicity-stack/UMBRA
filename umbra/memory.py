"""The 10-minute rolling memory.

Everything here lives in RAM only. Nothing in this module ever writes to disk.
Old data is dropped every time new data arrives, so the memory always holds
exactly the last N minutes and nothing older.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field


@dataclass
class Snapshot:
    """A frozen copy of the memory at the moment an alert fires."""

    taken_at: float
    start: float
    frames: list = field(default_factory=list)   # (t, jpeg_bytes)
    audio: list = field(default_factory=list)    # (t, int16_pcm_bytes)
    poses: list = field(default_factory=list)    # (t, people)
    labels: list = field(default_factory=list)   # (t, source, kind, score, detail)
    audio_rate: int = 16000
    aspect: float = 16 / 9


class RingMemory:
    def __init__(self, seconds: float, audio_rate: int = 16000):
        self.seconds = float(seconds)
        self.audio_rate = audio_rate
        self.aspect = 16 / 9
        self._lock = threading.Lock()
        self._frames: deque = deque()
        self._audio: deque = deque()
        self._poses: deque = deque()
        self._labels: deque = deque()
        self._bytes = 0
        self.started = time.time()

    # ---- writing -------------------------------------------------------
    def add_frame(self, t: float, jpeg: bytes) -> None:
        with self._lock:
            self._frames.append((t, jpeg))
            self._bytes += len(jpeg)
            self._evict(t)

    def add_audio(self, t: float, pcm: bytes) -> None:
        with self._lock:
            self._audio.append((t, pcm))
            self._bytes += len(pcm)
            self._evict(t)

    def add_pose(self, t: float, people: list) -> None:
        with self._lock:
            self._poses.append((t, people))
            self._evict(t)

    def add_label(self, t: float, source: str, kind: str, score: float, detail: str = "") -> None:
        with self._lock:
            self._labels.append((t, source, kind, round(float(score), 3), detail))
            self._evict(t)

    def _evict(self, now: float) -> None:
        cutoff = now - self.seconds
        while self._frames and self._frames[0][0] < cutoff:
            self._bytes -= len(self._frames.popleft()[1])
        while self._audio and self._audio[0][0] < cutoff:
            self._bytes -= len(self._audio.popleft()[1])
        while self._poses and self._poses[0][0] < cutoff:
            self._poses.popleft()
        while self._labels and self._labels[0][0] < cutoff:
            self._labels.popleft()

    # ---- reading -------------------------------------------------------
    def snapshot(self, since: float | None = None) -> Snapshot:
        """Copy (by reference; bytes are immutable) everything since `since`."""
        now = time.time()
        with self._lock:
            self._evict(now)
            start = since if since is not None else now - self.seconds
            return Snapshot(
                taken_at=now,
                start=start,
                frames=[x for x in self._frames if x[0] >= start],
                audio=[x for x in self._audio if x[0] >= start],
                poses=[x for x in self._poses if x[0] >= start],
                labels=[x for x in self._labels if x[0] >= start],
                audio_rate=self.audio_rate,
                aspect=self.aspect,
            )

    def poses_since(self, t0: float) -> list:
        with self._lock:
            return [x for x in self._poses if x[0] >= t0]

    def stats(self) -> dict:
        now = time.time()
        with self._lock:
            self._evict(now)
            oldest = min(
                [d[0][0] for d in (self._frames, self._audio, self._poses) if d] or [now]
            )
            return {
                "capacity_s": self.seconds,
                "held_s": round(min(self.seconds, now - oldest), 1),
                "frames": len(self._frames),
                "audio_s": round(sum(len(a[1]) for a in self._audio) / 2 / self.audio_rate, 1),
                "poses": len(self._poses),
                "ram_mb": round(self._bytes / 1_048_576, 1),
                "disk_bytes": 0,  # by design: the rolling memory never touches disk
            }

    def wipe(self) -> None:
        with self._lock:
            self._frames.clear()
            self._audio.clear()
            self._poses.clear()
            self._labels.clear()
            self._bytes = 0
