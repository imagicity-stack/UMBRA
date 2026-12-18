"""Create the vault key.

  python tools/keygen.py --holder-a "IC_Head" --holder-b "NGO_Partner"

Writes:
  keys/vault_public.pem        stays on the device (can only LOCK records)
  keys/<holder-a>.share        give to keyholder A on a pen drive, then delete here
  keys/<holder-b>.share        give to keyholder B on a pen drive, then delete here

Neither share alone can open anything. Both together can.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from umbra.vault import keygen  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "keys"))
ap.add_argument("--holder-a", default="keyholder_A")
ap.add_argument("--holder-b", default="keyholder_B")
ap.add_argument("--force", action="store_true", help="replace an existing key (old records become unopenable)")
args = ap.parse_args()

if (Path(args.out) / "vault_public.pem").exists() and not args.force:
    sys.exit("A vault key already exists. Use --force to replace it (records sealed with the old key will need the old shares).")

info = keygen(args.out, args.holder_a, args.holder_b)
print("Vault key created.")
print(f"  Public key (keep on device): {info['public_key']}")
for holder, path in info["shares"].items():
    print(f"  Share for {holder}: {path}")
print("\nNext: copy each .share file to a separate pen drive, hand them to the two keyholders,")
print("then delete the .share files from this device. Check code:", info["check"])
