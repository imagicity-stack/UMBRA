"""Tamper-evident access log.

Every entry carries the SHA-256 hash of the entry before it. If anyone edits
or deletes a line, the chain breaks and `verify()` reports exactly where.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

GENESIS = "0" * 64


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _lock_file(fh):
    """Exclusive lock so two programs (the device and the unseal tool) never fork the chain."""
    try:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    except ImportError:  # Windows
        import msvcrt
        fh.seek(0)
        while True:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:
                time.sleep(0.05)


def _unlock_file(fh):
    try:
        import fcntl
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except ImportError:
        import msvcrt
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def _last_entry(fh) -> dict | None:
    fh.seek(0, 2)
    size = fh.tell()
    back = min(size, 65536)
    fh.seek(size - back)
    lines = [l for l in fh.read(back).splitlines() if l.strip()]
    return json.loads(lines[-1]) if lines else None


class AccessLog:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        self._lock = threading.Lock()

    def append(self, event: str, actor: str = "system", **detail) -> dict:
        with self._lock, open(self.path, "r+b") as fh:
            _lock_file(fh)
            try:
                last = _last_entry(fh)
                entry = {
                    "seq": (last["seq"] if last else 0) + 1,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "event": event,
                    "actor": actor,
                    "detail": detail,
                    "prev": last["hash"] if last else GENESIS,
                }
                entry["hash"] = _digest(entry)
                fh.seek(0, 2)
                fh.write((json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                _unlock_file(fh)
            return entry

    def tail(self, n: int = 12) -> list[dict]:
        if not self.path.exists():
            return []
        with self._lock, open(self.path, encoding="utf-8") as fh:
            lines = [l for l in fh if l.strip()]
        return [json.loads(l) for l in lines[-n:]]


def verify(path: str | Path) -> tuple[bool, int, str]:
    """Returns (ok, entries_checked, message)."""
    prev = GENESIS
    n = 0
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("prev") != prev:
                return False, n, f"Chain broken at line {lineno}: an entry before it was changed or removed."
            if _digest(entry) != entry.get("hash"):
                return False, n, f"Line {lineno} was edited after it was written."
            prev = entry["hash"]
            n += 1
    return True, n, f"All {n} entries intact."
