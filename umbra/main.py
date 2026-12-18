"""Start Umbra.

  python -m umbra.main               live: camera + microphone
  python -m umbra.main --simulate    rehearsal: virtual room, no hardware
"""

from __future__ import annotations

import argparse
import signal
import sys
import threading
import time

from . import config as config_mod
from .hub import Hub

BANNER = r"""
   _   _ __  __ ____  ____      _
  | | | |  \/  | __ )|  _ \    / \
  | | | | |\/| |  _ \| |_) |  / _ \
  | |_| | |  | | |_) |  _ <  / ___ \
   \___/|_|  |_|____/|_| \_\/_/   \_\
     sees the shadow, not the person  |  The Elden Heights School
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description="Umbra")
    ap.add_argument("--config", default=None, help="path to config.toml")
    ap.add_argument("--simulate", action="store_true", help="virtual room, no camera or mic needed")
    ap.add_argument("--no-vision", action="store_true")
    ap.add_argument("--no-sound", action="store_true")
    ap.add_argument("--no-words", action="store_true")
    ap.add_argument("--port", type=int, default=None)
    args = ap.parse_args(argv)

    cfg = config_mod.load(args.config)
    print(BANNER, flush=True)
    hub = Hub(cfg, simulate=args.simulate)
    if not hub.vault.ready:
        print("!! No vault key found. Run  python tools/keygen.py  first, or alerts cannot be sealed.\n", flush=True)

    sensors, simulator = [], None
    if args.simulate:
        from .simulate import Simulator
        simulator = Simulator(cfg, hub)
        sensors.append(simulator)
    else:
        if cfg["vision"]["enabled"] and not args.no_vision:
            from .vision import VisionSensor
            sensors.append(VisionSensor(cfg, hub))
        if cfg["sound"]["enabled"] and not args.no_sound:
            from .sound import SoundSensor
            sensors.append(SoundSensor(cfg, hub, use_words=not args.no_words))
    for s in sensors:
        s.start()

    from .dashboard import create_app
    app = create_app(hub, simulator)
    port = args.port or int(cfg["dashboard"]["port"])
    web = threading.Thread(target=lambda: app.run(host=cfg["dashboard"]["host"], port=port, threaded=True, use_reloader=False),
                           daemon=True, name="dashboard")
    web.start()
    print(f"Dashboard:  http://localhost:{port}   (on the same WiFi: http://<this-device-ip>:{port})", flush=True)
    print(f"Memory:     last {cfg['memory']['minutes']} minutes, RAM only", flush=True)
    print(f"Alerts via: {hub.notifier.name}", flush=True)
    print("Press Ctrl+C to stop. Stopping wipes the memory.\n", flush=True)

    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    try:
        while not stopping.is_set():
            hub.tick()
            for s in sensors:
                if not s.is_alive() and not getattr(s, "_reported", False):
                    s._reported = True
                    hub.log.append("sensor_stopped", sensor=s.name)
                    print(f"!! The {s.name} sensor stopped. Check the error above.", flush=True)
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    hub.memory.wipe()
    hub.log.append("system_stop", memory="wiped")
    print("\nStopped. Rolling memory wiped.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
