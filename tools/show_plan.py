"""Podgląd planu ostatniego zadania redaktora: python tools/show_plan.py [od_s] [do_s]."""
import json
import sys
import warnings
from pathlib import Path

import httpx
import pyotp

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
st = json.loads((ROOT / "testdata" / "e2e_state.json").read_text())
H = {"X-Requested-With": "anonimizator"}
c = httpx.Client(base_url="https://localhost:8443", verify=False, timeout=60)
c.post("/api/auth/login", json={"login": "redaktor", "password": st["ed_pw"]}, headers=H)
c.post("/api/auth/totp", json={"code": pyotp.TOTP(st["totp_redaktor"]).now()}, headers=H)
job = c.get("/api/jobs").json()[0]
plan = c.get(f"/api/media/{job['files'][0]['id']}/plan").json()["plan"]
print("klucze planu:", list(plan))
a, b = (float(sys.argv[1]), float(sys.argv[2])) if len(sys.argv) > 2 else (0, 1e9)
for w in plan.get("words", []):
    if a <= w["start"] <= b:
        print(f"{w['start']:6.2f} {w.get('prob', 0):.2f} {w.get('speaker')} {w.get('lang')} {w['text']}")
print("mówcy:", json.dumps(plan.get("speakers"), ensure_ascii=False)[:800])
print("flagi:", json.dumps(plan.get("flags"), ensure_ascii=False)[:800])
