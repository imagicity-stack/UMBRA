"""Open a sealed record. Needs BOTH key shares, and records who opened it.

  python tools/unseal.py vault/<record>.sealed keyA.share keyB.share --by "IC Head + NGO" --reason "Complaint 12/2027"

Outputs a folder with: meta.json, frames/*.jpg, audio.wav, poses.jsonl,
signals.jsonl, and video.mp4 (frames joined into a video).
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from umbra.accesslog import AccessLog  # noqa: E402
from umbra.vault import unseal  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("record")
ap.add_argument("share_a")
ap.add_argument("share_b")
ap.add_argument("--out", default="opened")
ap.add_argument("--by", required=True, help="who is opening this record")
ap.add_argument("--reason", required=True, help="complaint number or police request")
ap.add_argument("--log", default=str(ROOT / "logs" / "access.log"))
args = ap.parse_args()

log = AccessLog(args.log)
try:
    res = unseal(args.record, args.share_a, args.share_b, args.out)
except Exception as exc:
    log.append("unseal_failed", actor=args.by, record=Path(args.record).stem, reason=args.reason, error=str(exc)[:120])
    sys.exit(f"Could not open record: {exc}")

log.append("unsealed", actor=args.by, record=res["record"], reason=args.reason)
out = Path(res["out"])
frames = sorted((out / "frames").glob("*.jpg"))
if frames:
    try:
        import cv2
        first = cv2.imread(str(frames[0]))
        h, w = first.shape[:2]
        span = float(frames[-1].stem.split("_")[1]) - float(frames[0].stem.split("_")[1])
        fps = max(1.0, (len(frames) - 1) / span) if span > 0 else 8.0
        vw = cv2.VideoWriter(str(out / "video.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        for f in frames:
            vw.write(cv2.imread(str(f)))
        vw.release()
    except Exception as exc:
        print(f"(video not assembled: {exc})")

m = res["meta"]
print(f"Opened {m['record']}  ({m['level']}, {m['location']})")
print(f"  Covers {m['covers_from']} to {m['covers_to']}, {m['frames']} frames, {m['audio_seconds']} s audio")
print(f"  Signals: {'; '.join(m['reasons'])}")
print(f"  Files in: {out}")
print("This opening has been written to the access log.")
