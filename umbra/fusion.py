"""The fusion engine: turns separate signals into one decision.

Rules (from the project plan):
  Watch      one kind of signal on its own. Logged on the device only.
  Alert      two DIFFERENT kinds (vision, sound, words) within `window_s`.
  Emergency  an Alert plus a distress word, or aggression lasting `sustained_s`.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

LEVELS = ["calm", "watch", "alert", "emergency"]


@dataclass
class Decision:
    level: str
    reasons: list = field(default_factory=list)
    sources: list = field(default_factory=list)


class Fusion:
    def __init__(self, window_s=5.0, sustained_s=15.0, watch_hold_s=30.0):
        self.window_s = window_s
        self.sustained_s = sustained_s
        self.watch_hold_s = watch_hold_s
        self.events: deque = deque()  # (t, source, kind, score)

    def add(self, t: float, source: str, kind: str, score: float) -> None:
        self.events.append((t, source, kind, score))

    def _sustained_vision(self, now: float) -> bool:
        """Vision aggression with no gap longer than 3 s, lasting sustained_s."""
        times = [e[0] for e in self.events if e[1] == "vision"]
        if not times or now - times[-1] > 3:
            return False
        start = times[-1]
        for t in reversed(times[:-1]):
            if start - t > 3:
                break
            start = t
        return times[-1] - start >= self.sustained_s

    def evaluate(self, now: float) -> Decision:
        keep = max(self.window_s, self.sustained_s, self.watch_hold_s) + 5
        while self.events and now - self.events[0][0] > keep:
            self.events.popleft()

        recent = [e for e in self.events if now - e[0] <= self.window_s]
        sources = sorted({e[1] for e in recent})
        reasons = []
        for src in sources:
            best = max((e for e in recent if e[1] == src), key=lambda e: e[3])
            reasons.append(f"{src}: {best[2]}")

        alert = len(sources) >= 2
        if alert and ("words" in sources or self._sustained_vision(now)):
            return Decision("emergency", reasons, sources)
        if self._sustained_vision(now):
            return Decision("emergency", reasons + [f"aggression over {int(self.sustained_s)} s"], sources)
        if alert:
            return Decision("alert", reasons, sources)
        held = [e for e in self.events if now - e[0] <= self.watch_hold_s]
        if held:
            last = held[-1]
            return Decision("watch", reasons or [f"{last[1]}: {last[2]}"], sources or [last[1]])
        return Decision("calm")
