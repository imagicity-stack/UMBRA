"""The hub: shared state, the incident manager and every action a responder can take."""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque

from .accesslog import AccessLog
from .alerts import LEVEL_ICON, Buzzer, make_notifier
from .config import resolve
from .fusion import LEVELS, Fusion
from .memory import RingMemory
from .replay import render_gif
from .vault import Vault


class Hub:
    def __init__(self, cfg, simulate: bool = False):
        self.cfg = cfg
        self.simulate = simulate
        self.lock = threading.RLock()
        self.started = time.time()
        m, f, a = cfg["memory"], cfg["fusion"], cfg["alerts"]

        self.memory = RingMemory(m["minutes"] * 60, m["audio_rate"])
        self.log = AccessLog(resolve(cfg["log"]["path"]))
        self.vault = Vault(resolve(cfg["vault"]["dir"]), resolve(cfg["vault"]["public_key"]), cfg["vault"]["retention_days"])
        self.fusion = Fusion(f["window_s"], f["sustained_s"], f["watch_hold_s"])
        self.notifier = make_notifier(cfg)
        self.buzzer = Buzzer(int(a.get("buzzer_gpio", -1)))

        # live view state
        self.people: list = []
        self.aspect = 16 / 9
        self.motion = 0.0
        self.sound_level = 0.0
        self.sound_label = ("", 0.0)
        self.last_word = ("", 0.0)
        self.timeline: deque = deque(maxlen=300)
        self.tamper_state: dict = {}
        self.level = "calm"
        self.reasons: list = []

        # incidents
        self.incidents: dict[str, dict] = {}
        self.active: str | None = None
        self.last_closed = 0.0
        self.close_cooldown = 0.0
        self.last_watch_log = 0.0
        self.last_purge = 0.0

        self.log.append("system_start", device=cfg["device"]["name"], mode="simulate" if simulate else "live",
                        memory_minutes=m["minutes"], vault_ready=self.vault.ready, alerts=self.notifier.name)
        self.notifier.start(self.handle_remote_action)

    # ------------------------------------------------------------- sensor inputs
    def signal(self, source: str, kind: str, score: float, detail: str = "") -> None:
        t = time.time()
        with self.lock:
            self.fusion.add(t, source, kind, score)
            self.memory.add_label(t, source, kind, score, detail)
            self.timeline.append({"t": t, "source": source, "kind": kind, "score": round(float(score), 2)})
            if source == "words":
                self.last_word = (kind, t)

    def update_vision(self, people, aspect, motion):
        with self.lock:
            self.people, self.aspect, self.motion = people, aspect, motion

    def update_sound(self, level, label, score):
        with self.lock:
            self.sound_level = level
            if label is not None:
                self.sound_label = (label, round(float(score or 0), 2))

    def tamper(self, component: str, message: str) -> None:
        now = time.time()
        with self.lock:
            prev = self.tamper_state.get(component)
            self.tamper_state[component] = {"message": message, "t": now}
            if prev and now - prev["t"] < 30:
                return
        self.log.append("tamper", component=component, message=message)
        snap = self.memory.snapshot()
        inc = self._open_incident("tamper", [f"tamper: {message}"], snap)
        self.buzzer.pattern("tamper")

    # ------------------------------------------------------------- main loop
    def tick(self) -> None:
        now = time.time()
        d = self.fusion.evaluate(now)
        with self.lock:
            # clear tamper flags that have not repeated for 10 s
            for k in [k for k, v in self.tamper_state.items() if now - v["t"] > 10]:
                del self.tamper_state[k]
            self.level, self.reasons = d.level, d.reasons
            if self.tamper_state and LEVELS.index(self.level) < 1:
                self.level, self.reasons = "watch", [f"tamper: {v['message']}" for v in self.tamper_state.values()]

        if d.level == "watch" and now - self.last_watch_log > self.cfg["fusion"]["watch_hold_s"]:
            self.last_watch_log = now
            self.log.append("watch", reasons=d.reasons)

        inc = self.incidents.get(self.active) if self.active else None
        if d.level in ("alert", "emergency"):
            if inc is None and now - self.last_closed > self.close_cooldown:
                self._open_incident(d.level, d.reasons, self.memory.snapshot())
            elif inc and inc["status"] == "open" and d.level == "emergency" and inc["level"] != "emergency":
                self._upgrade(inc, d.reasons)

        inc = self.incidents.get(self.active) if self.active else None
        if inc and inc["status"] == "open":
            a = self.cfg["alerts"]
            if not inc["followup_done"] and now - inc["opened"] >= a["followup_seconds"]:
                inc["followup_done"] = True
                snap = self.memory.snapshot(since=inc["opened"] - 2)
                threading.Thread(target=self._seal, args=(inc, snap, "B"), daemon=True).start()
            if not inc["escalated"] and now - inc["opened"] >= a["escalate_after_s"]:
                self._escalate(inc)

        if now - self.last_purge > 3600:
            self.last_purge = now
            for rid in self.vault.purge_expired():
                self.log.append("auto_deleted", record=rid, reason="retention period ended")

    # ------------------------------------------------------------- incidents
    def _open_incident(self, level, reasons, snap) -> dict:
        iid = uuid.uuid4().hex[:10]
        inc = {
            "id": iid, "opened": time.time(), "opened_str": time.strftime("%H:%M:%S"),
            "level": level, "reasons": list(reasons), "status": "open", "records": [],
            "escalated": False, "followup_done": level == "tamper", "ack_by": None, "msgs": {},
            "sealing": True,
        }
        with self.lock:
            self.incidents[iid] = inc
            if level != "tamper":
                self.active = iid
        self.log.append("incident_opened", incident=iid, level=level, reasons=reasons)
        self.buzzer.pattern(level)
        threading.Thread(target=self._seal, args=(inc, snap, "A"), daemon=True).start()
        threading.Thread(target=self._send_alert, args=(inc,), daemon=True).start()
        return inc

    def _seal(self, inc, snap, part):
        if not self.vault.ready:
            self.log.append("seal_failed", incident=inc["id"], reason="no vault public key")
            inc["sealing"] = False
            return
        try:
            info = self.vault.seal(snap, inc["id"], part, inc["level"], self.cfg["device"]["location"], inc["reasons"])
        except Exception as exc:
            self.log.append("seal_failed", incident=inc["id"], reason=str(exc)[:160])
            inc["sealing"] = False
            return
        inc["records"].append(info["record"])
        inc["sealing"] = False
        self.log.append("sealed", incident=inc["id"], record=info["record"], part=part,
                        kb=info["bytes"] // 1024, frames=info["frames"], audio_s=info["audio_s"])
        if inc["status"] == "false_alarm":  # dismissed while sealing was in progress
            self._shred_all(inc, "false alarm (dismissed during sealing)")

    def _send_alert(self, inc):
        a = self.cfg["alerts"]
        dev = self.cfg["device"]
        poses = self.memory.poses_since(time.time() - a["replay_seconds"])
        gif = render_gif(poses, self.memory.aspect) if poses else None
        icon = LEVEL_ICON.get(inc["level"], "🟠")
        what = "TAMPER WARNING" if inc["level"] == "tamper" else inc["level"].upper()
        text = (f"{icon} UMBRA {what}\n{dev['location']}\n{time.strftime('%d %b %Y, %H:%M:%S')}\n"
                f"Signals: {'; '.join(inc['reasons'])}\n"
                f"The last {self.cfg['memory']['minutes']} minutes are sealed in the vault.\n"
                f"Replay below shows stick figures only.")
        mid = self.notifier.send("responder", text, gif, inc["id"], buttons=inc["level"] != "tamper")
        inc["msgs"]["responder"] = mid
        self.log.append("alert_sent", incident=inc["id"], to="responder", channel=self.notifier.name,
                        replay_frames=len(poses))

    def _upgrade(self, inc, reasons):
        inc["level"] = "emergency"
        inc["reasons"] = sorted(set(inc["reasons"]) | set(reasons))
        self.log.append("upgraded", incident=inc["id"], level="emergency", reasons=reasons)
        self.buzzer.pattern("emergency")
        text = f"🔴 UPGRADED TO EMERGENCY\n{self.cfg['device']['location']}\nSignals: {'; '.join(reasons)}"
        self.notifier.send("responder", text, None, inc["id"], buttons=True)

    def _escalate(self, inc):
        inc["escalated"] = True
        inc["level"] = "emergency"
        self.log.append("escalated", incident=inc["id"], reason=f"no response in {self.cfg['alerts']['escalate_after_s']} s")
        text = (f"🔴 UMBRA: NO RESPONSE IN {self.cfg['alerts']['escalate_after_s']} SECONDS\n"
                f"{self.cfg['device']['location']}\nSignals: {'; '.join(inc['reasons'])}\n"
                f"Please respond or call 112.")
        inc["msgs"]["second"] = self.notifier.send("second", text, None, inc["id"], buttons=True)
        self.buzzer.pattern("emergency")

    def _shred_all(self, inc, reason):
        for rid in list(inc["records"]):
            if self.vault.shred(rid):
                self.log.append("shredded", incident=inc["id"], record=rid, reason=reason)
        inc["records"] = []

    def _close(self, inc, cooldown):
        with self.lock:
            if self.active == inc["id"]:
                self.active = None
            self.last_closed = time.time()
            self.close_cooldown = cooldown

    # ------------------------------------------------------------- responder actions
    def acknowledge(self, iid: str, actor: str) -> str:
        inc = self.incidents.get(iid)
        if not inc or inc["status"] != "open":
            return "Already handled"
        inc["status"], inc["ack_by"] = "acknowledged", actor
        self.log.append("acknowledged", actor=actor, incident=iid)
        for who, mid in inc["msgs"].items():
            self.notifier.update(who, mid, f"✅ Acknowledged by {actor}. Sealed record kept for {self.cfg['vault']['retention_days']} days.")
        self._close(inc, self.cfg["fusion"]["cooldown_s"])
        return "Acknowledged"

    def false_alarm(self, iid: str, actor: str) -> str:
        inc = self.incidents.get(iid)
        if not inc or inc["status"] != "open":
            return "Already handled"
        inc["status"], inc["ack_by"] = "false_alarm", actor
        self.log.append("marked_false_alarm", actor=actor, incident=iid)
        self._shred_all(inc, "false alarm")
        for who, mid in inc["msgs"].items():
            self.notifier.update(who, mid, f"❌ Marked false alarm by {actor}. Sealed record shredded.")
        self._close(inc, 10)
        return "Shredded"

    def hold(self, record: str, actor: str, reason: str = "formal complaint") -> str:
        if self.vault.hold(record, reason):
            self.log.append("hold_set", actor=actor, record=record, reason=reason)
            return "On hold"
        return "Not found"

    def handle_remote_action(self, action, iid, actor):
        if action == "ack":
            return self.acknowledge(iid, actor)
        if action == "false":
            return self.false_alarm(iid, actor)
        return "Unknown action"

    # ------------------------------------------------------------- dashboard
    def state(self) -> dict:
        now = time.time()
        with self.lock:
            incs = sorted(self.incidents.values(), key=lambda i: i["opened"], reverse=True)[:6]
            active = self.incidents.get(self.active) if self.active else None
            esc_in = None
            if active and active["status"] == "open" and not active["escalated"]:
                esc_in = max(0, int(self.cfg["alerts"]["escalate_after_s"] - (now - active["opened"])))
            return {
                "device": self.cfg["device"],
                "simulate": self.simulate,
                "uptime_s": int(now - self.started),
                "level": self.level,
                "reasons": self.reasons,
                "people": self.people,
                "aspect": self.aspect,
                "meters": {
                    "motion": round(self.motion, 2),
                    "sound": round(self.sound_level, 2),
                    "sound_label": self.sound_label[0],
                    "sound_score": self.sound_label[1],
                    "word": self.last_word[0] if now - self.last_word[1] < 8 else "",
                },
                "timeline": [dict(e, ago=round(now - e["t"], 1)) for e in self.timeline if now - e["t"] < 60],
                "memory": self.memory.stats(),
                "vault": {"ready": self.vault.ready, "records": self.vault.records()[:8]},
                "incident": None if not active else {
                    k: active[k] for k in ("id", "opened_str", "level", "reasons", "status", "records", "escalated", "sealing")
                } | {"escalate_in": esc_in},
                "incidents": [{k: i[k] for k in ("id", "opened_str", "level", "status", "ack_by")} for i in incs],
                "tamper": [dict(component=k, **v) for k, v in self.tamper_state.items()],
                "log": [{"seq": e["seq"], "time": e["time"][11:], "event": e["event"], "actor": e["actor"],
                         "hash": e["hash"][:10], "prev": e["prev"][:10]} for e in reversed(self.log.tail(10))],
                "alerts_channel": self.notifier.name,
                "controls": bool(self.cfg["dashboard"].get("responder_controls", True)),
            }
