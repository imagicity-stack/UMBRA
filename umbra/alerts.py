"""Alert delivery: Telegram (with Acknowledge / False alarm buttons), console, buzzer."""

from __future__ import annotations

import json
import threading
import time

LEVEL_ICON = {"alert": "🟠", "emergency": "🔴", "tamper": "⚠️", "info": "🟢"}


class ConsoleNotifier:
    """Used when no Telegram bot is configured. Prints alerts to the terminal."""

    name = "console"

    def send(self, who, text, gif=None, incident_id=None, buttons=False):
        print(f"\n[ALERT to {who}] {text}\n", flush=True)
        return None

    def update(self, who, message_id, text):
        print(f"[UPDATE to {who}] {text}", flush=True)

    def start(self, on_action):
        pass


class TelegramNotifier:
    name = "telegram"

    def __init__(self, token: str, chats: dict):
        import requests

        self.http = requests.Session()
        self.base = f"https://api.telegram.org/bot{token}"
        self.chats = {k: str(v) for k, v in chats.items() if v}
        self.offset = 0
        self.on_action = None

    def _call(self, method, files=None, **data):
        try:
            r = self.http.post(f"{self.base}/{method}", data=data, files=files, timeout=20)
            return r.json()
        except Exception as exc:
            print(f"[telegram] {method} failed: {exc}", flush=True)
            return {}

    def send(self, who, text, gif=None, incident_id=None, buttons=False):
        chat = self.chats.get(who)
        if not chat:
            return None
        markup = None
        if buttons and incident_id:
            markup = json.dumps({"inline_keyboard": [[
                {"text": "✅ Acknowledge", "callback_data": f"ack:{incident_id}"},
                {"text": "❌ False alarm", "callback_data": f"false:{incident_id}"},
            ]]})
        extra = {"reply_markup": markup} if markup else {}
        if gif:
            res = self._call("sendAnimation", files={"animation": ("replay.gif", gif, "image/gif")},
                             chat_id=chat, caption=text, **extra)
        else:
            res = self._call("sendMessage", chat_id=chat, text=text, **extra)
        return (res.get("result") or {}).get("message_id")

    def update(self, who, message_id, text):
        chat = self.chats.get(who)
        if chat and message_id:
            self._call("editMessageReplyMarkup", chat_id=chat, message_id=message_id,
                       reply_markup=json.dumps({"inline_keyboard": []}))
            self._call("sendMessage", chat_id=chat, text=text, reply_to_message_id=message_id)

    def start(self, on_action):
        self.on_action = on_action
        threading.Thread(target=self._poll, daemon=True, name="telegram").start()

    def _poll(self):
        allowed = set(self.chats.values())
        while True:
            res = self._call("getUpdates", offset=self.offset, timeout=25,
                             allowed_updates=json.dumps(["callback_query"]))
            for upd in res.get("result", []):
                self.offset = upd["update_id"] + 1
                cq = upd.get("callback_query")
                if not cq:
                    continue
                chat = str(cq.get("message", {}).get("chat", {}).get("id"))
                who = cq.get("from", {}).get("first_name", "responder")
                if chat not in allowed:
                    self._call("answerCallbackQuery", callback_query_id=cq["id"], text="Not authorised")
                    continue
                action, _, incident_id = cq.get("data", "").partition(":")
                reply = self.on_action(action, incident_id, f"telegram:{who}") if self.on_action else "ok"
                self._call("answerCallbackQuery", callback_query_id=cq["id"], text=reply or "Done")
            if not res:
                time.sleep(3)


class Buzzer:
    def __init__(self, pin: int):
        self.dev = None
        if pin >= 0:
            try:
                from gpiozero import Buzzer as GB
                self.dev = GB(pin)
            except Exception as exc:
                print(f"[buzzer] not available: {exc}", flush=True)

    def pattern(self, level):
        if not self.dev:
            return
        beeps = {"alert": 3, "emergency": 8, "tamper": 2}.get(level, 1)
        threading.Thread(target=self._beep, args=(beeps,), daemon=True).start()

    def _beep(self, n):
        for _ in range(n):
            self.dev.on(); time.sleep(0.15); self.dev.off(); time.sleep(0.1)


def make_notifier(cfg):
    a = cfg["alerts"]
    if a.get("telegram_token") and a.get("responder_chat_id"):
        return TelegramNotifier(a["telegram_token"], {"responder": a["responder_chat_id"], "second": a.get("second_chat_id")})
    return ConsoleNotifier()
