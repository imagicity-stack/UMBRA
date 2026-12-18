"""Check that nobody has edited or deleted entries in the access log.

  python tools/verify_log.py            (checks logs/access.log)
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from umbra.accesslog import verify  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else ROOT / "logs" / "access.log"
ok, n, msg = verify(path)
print(("OK    " if ok else "BROKEN ") + msg)
sys.exit(0 if ok else 1)
