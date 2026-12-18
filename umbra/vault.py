"""The sealed vault.

When an alert fires, the 10-minute memory is packed and encrypted:

  * a fresh AES-256-GCM key encrypts the record,
  * that key is wrapped with the vault's RSA public key,
  * the device only ever holds the PUBLIC key, so it cannot open its own records.

The matching private key never exists in one place. `keygen` splits it into two
shares held by two different people. Both shares are needed to open a record.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
import time
import uuid
import wave
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"UMBRA-VAULT-1\n"
OAEP = padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


# ---------------------------------------------------------------- keys
def keygen(out_dir: str | Path, holder_a: str = "keyholder_A", holder_b: str = "keyholder_B") -> dict:
    """Create a vault key pair. Saves the public key and two private-key shares."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    check = hashlib.sha256(private_pem).hexdigest()[:16]
    share_a = secrets.token_bytes(len(private_pem))
    share_b = bytes(x ^ y for x, y in zip(private_pem, share_a))
    (out / "vault_public.pem").write_bytes(public_pem)
    paths = {}
    for name, share in ((holder_a, share_a), (holder_b, share_b)):
        p = out / f"{name}.share"
        p.write_text(json.dumps({"holder": name, "check": check, "share": base64.b64encode(share).decode()}))
        paths[name] = str(p)
    return {"public_key": str(out / "vault_public.pem"), "shares": paths, "check": check}


def combine_shares(path_a: str | Path, path_b: str | Path):
    a = json.loads(Path(path_a).read_text())
    b = json.loads(Path(path_b).read_text())
    if a["check"] != b["check"]:
        raise ValueError("These two shares do not belong to the same vault key.")
    pem = bytes(x ^ y for x, y in zip(base64.b64decode(a["share"]), base64.b64decode(b["share"])))
    if hashlib.sha256(pem).hexdigest()[:16] != a["check"]:
        raise ValueError("Shares combined to an invalid key. One share is damaged.")
    return serialization.load_pem_private_key(pem, password=None)


# ---------------------------------------------------------------- packing
def _pack(snapshot, meta: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("meta.json", json.dumps(meta, indent=2, ensure_ascii=False))
        for i, (t, jpg) in enumerate(snapshot.frames):
            z.writestr(f"frames/{i:06d}_{t:.3f}.jpg", jpg)
        if snapshot.audio:
            wav = io.BytesIO()
            with wave.open(wav, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(snapshot.audio_rate)
                w.writeframes(b"".join(p for _, p in snapshot.audio))
            z.writestr("audio.wav", wav.getvalue())
            z.writestr("audio_start.txt", f"{snapshot.audio[0][0]:.3f}")
        z.writestr("poses.jsonl", "\n".join(json.dumps({"t": t, "people": p}) for t, p in snapshot.poses))
        z.writestr("signals.jsonl", "\n".join(json.dumps(dict(zip(("t", "source", "kind", "score", "detail"), l))) for l in snapshot.labels))
    return buf.getvalue()


class Vault:
    def __init__(self, vault_dir: str | Path, public_key_path: str | Path, retention_days: int = 30):
        self.dir = Path(vault_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.retention_s = retention_days * 86400
        self.public_key = None
        pk = Path(public_key_path)
        if pk.exists():
            self.public_key = serialization.load_pem_public_key(pk.read_bytes())

    @property
    def ready(self) -> bool:
        return self.public_key is not None

    def seal(self, snapshot, incident_id: str, part: str, level: str, location: str, reasons: list) -> dict:
        if not self.ready:
            raise RuntimeError("No vault public key. Run: python tools/keygen.py")
        record_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{incident_id[:6]}-{part}"
        firsts = [d[0][0] for d in (snapshot.frames, snapshot.audio, snapshot.poses) if d]
        covers_from = max(snapshot.start, min(firsts)) if firsts else snapshot.start
        meta = {
            "record": record_id,
            "incident": incident_id,
            "part": part,
            "level": level,
            "location": location,
            "reasons": reasons,
            "sealed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "covers_from": time.strftime("%H:%M:%S", time.localtime(covers_from)),
            "covers_to": time.strftime("%H:%M:%S", time.localtime(snapshot.taken_at)),
            "frames": len(snapshot.frames),
            "audio_seconds": round(sum(len(p) for _, p in snapshot.audio) / 2 / snapshot.audio_rate, 1),
        }
        plain = _pack(snapshot, meta)
        key = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        cipher = AESGCM(key).encrypt(nonce, plain, MAGIC)
        del plain  # drop the plaintext reference immediately
        header = {
            "record": record_id,
            "incident": incident_id,
            "part": part,
            "level": level,
            "sealed_at": meta["sealed_at"],
            "created_ts": time.time(),
            "wrapped_key": base64.b64encode(self.public_key.encrypt(key, OAEP)).decode(),
            "nonce": base64.b64encode(nonce).decode(),
            "sha256": hashlib.sha256(cipher).hexdigest(),
        }
        path = self.dir / f"{record_id}.sealed"
        tmp = path.with_suffix(".tmp")
        with open(tmp, "wb") as fh:
            fh.write(MAGIC + json.dumps(header).encode() + b"\n" + cipher)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return {"record": record_id, "bytes": path.stat().st_size, "frames": meta["frames"], "audio_s": meta["audio_seconds"]}

    # ---- lifecycle ------------------------------------------------------
    def _path(self, record_id: str) -> Path:
        p = (self.dir / f"{record_id}.sealed").resolve()
        if p.parent != self.dir.resolve():
            raise ValueError("bad record id")
        return p

    def shred(self, record_id: str) -> bool:
        p = self._path(record_id)
        if not p.exists():
            return False
        size = p.stat().st_size
        with open(p, "r+b") as fh:
            for _ in range(2):
                fh.seek(0)
                fh.write(os.urandom(size))
                fh.flush()
                os.fsync(fh.fileno())
        p.unlink()
        hold = p.with_suffix(".hold")
        if hold.exists():
            hold.unlink()
        return True

    def hold(self, record_id: str, reason: str) -> bool:
        p = self._path(record_id)
        if not p.exists():
            return False
        p.with_suffix(".hold").write_text(reason)
        return True

    def purge_expired(self) -> list[str]:
        removed = []
        now = time.time()
        for p in self.dir.glob("*.sealed"):
            if p.with_suffix(".hold").exists():
                continue
            if now - p.stat().st_mtime > self.retention_s:
                rid = p.stem
                self.shred(rid)
                removed.append(rid)
        return removed

    def records(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.sealed"), reverse=True):
            try:
                with open(p, "rb") as fh:
                    fh.read(len(MAGIC))
                    header = json.loads(fh.readline())
            except Exception:
                continue
            age = time.time() - p.stat().st_mtime
            out.append({
                "record": header["record"],
                "incident": header["incident"],
                "part": header["part"],
                "level": header["level"],
                "sealed_at": header["sealed_at"],
                "kb": round(p.stat().st_size / 1024),
                "hold": p.with_suffix(".hold").exists(),
                "days_left": max(0, round((self.retention_s - age) / 86400, 1)),
            })
        return out


# ---------------------------------------------------------------- opening
def unseal(record_path: str | Path, share_a: str | Path, share_b: str | Path, out_dir: str | Path) -> dict:
    """Open a sealed record. Needs BOTH key shares."""
    private_key = combine_shares(share_a, share_b)
    data = Path(record_path).read_bytes()
    if not data.startswith(MAGIC):
        raise ValueError("Not a Umbra vault record.")
    rest = data[len(MAGIC):]
    nl = rest.index(b"\n")
    header = json.loads(rest[:nl])
    cipher = rest[nl + 1:]
    if hashlib.sha256(cipher).hexdigest() != header["sha256"]:
        raise ValueError("Record is damaged or was altered.")
    key = private_key.decrypt(base64.b64decode(header["wrapped_key"]), OAEP)
    plain = AESGCM(key).decrypt(base64.b64decode(header["nonce"]), cipher, MAGIC)
    out = Path(out_dir) / header["record"]
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        z.extractall(out)
    return {"record": header["record"], "out": str(out), "meta": json.loads((out / "meta.json").read_text())}
