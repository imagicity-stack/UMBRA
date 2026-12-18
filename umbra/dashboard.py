"""The control-room dashboard (Flask). Shows stick figures only, never camera images."""

from __future__ import annotations

import logging
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

STATIC = Path(__file__).resolve().parent / "static"


def create_app(hub, simulator=None) -> Flask:
    app = Flask(__name__, static_folder=None)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/api/state")
    def state():
        s = hub.state()
        s["scenes"] = [] if simulator is None else ["normal", "tv", "push", "bachao", "incident", "fight", "cover", "uncover"]
        return jsonify(s)

    def _actor():
        return f"dashboard:{request.remote_addr}"

    @app.post("/api/incident/<iid>/<action>")
    def incident_action(iid, action):
        if not hub.cfg["dashboard"].get("responder_controls", True):
            return jsonify(ok=False, msg="Responder controls are switched off"), 403
        if action == "ack":
            msg = hub.acknowledge(iid, _actor())
        elif action == "false":
            msg = hub.false_alarm(iid, _actor())
        else:
            return jsonify(ok=False, msg="unknown action"), 400
        return jsonify(ok=True, msg=msg)

    @app.post("/api/vault/<record>/hold")
    def hold(record):
        if not hub.cfg["dashboard"].get("responder_controls", True):
            return jsonify(ok=False, msg="Responder controls are switched off"), 403
        return jsonify(ok=True, msg=hub.hold(record, _actor()))

    @app.post("/api/sim/<action>")
    def sim(action):
        if simulator is None:
            return jsonify(ok=False, msg="Not in simulate mode"), 400
        return jsonify(ok=True, msg=simulator.trigger(action))

    return app
