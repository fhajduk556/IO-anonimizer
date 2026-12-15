"""Bieżący kod TOTP testowego konta z testdata/e2e_state.json (tylko do testów lokalnych).

python tools/test_totp.py redaktor|admin|<login>
"""
import json
import sys
import time
from pathlib import Path

import pyotp

st = json.loads((Path(__file__).resolve().parent.parent / "testdata" / "e2e_state.json").read_text())
user = sys.argv[1] if len(sys.argv) > 1 else "redaktor"
left = 30 - int(time.time()) % 30
if left < 8:
    time.sleep(left + 1)
print(pyotp.TOTP(st[f"totp_{user}"]).now())
