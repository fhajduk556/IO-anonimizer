"""Wspólny klient HTTP do skryptów audytu (logowanie redaktora/admina, przesyłanie)."""
import json
import time
import warnings
from pathlib import Path

import httpx
import pyotp

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
AUD = ROOT / "testdata" / "audit"
BASE = "https://localhost:8443"
H = {"X-Requested-With": "anonimizator"}
ST = json.loads((ROOT / "testdata" / "e2e_state.json").read_text())


def client(user: str = "redaktor") -> httpx.Client:
    c = httpx.Client(base_url=BASE, verify=False, timeout=300)
    jar = AUD / f"cookies_{user}.json"
    if jar.exists():
        for k, v in json.loads(jar.read_text()).items():
            c.cookies.set(k, v)
        if c.get("/api/auth/me").status_code == 200:
            return c
        c.cookies.clear()
    pw = ST["ed_pw"] if user == "redaktor" else ST["admin_pw"]
    r = c.post("/api/auth/login", json={"login": user, "password": pw}, headers=H)
    assert r.status_code == 200, r.text
    for _ in range(3):
        r = c.post("/api/auth/totp", json={"code": pyotp.TOTP(ST[f"totp_{user}"]).now()}, headers=H)
        if r.status_code == 200:
            break
        time.sleep(31)  # kod już użyty w tym oknie (ochrona przed powtórzeniem)
    assert r.status_code == 200, r.text
    jar.write_text(json.dumps(dict(c.cookies)))
    return c


def upload(c: httpx.Client, jid: str, path: Path, name: str | None = None) -> dict:
    f = c.post(f"/api/jobs/{jid}/files", json={"name": name or path.name, "size": path.stat().st_size}, headers=H)
    if f.status_code != 200:
        return {"add_status": f.status_code, "add_detail": f.json().get("detail")}
    f = f.json()
    chunk, off = f["chunk_size"], 0
    with open(path, "rb") as fh:
        while data := fh.read(chunk):
            r = c.put(f"/api/media/{f['id']}/upload", params={"offset": off}, content=data,
                      headers={**H, "Content-Type": "application/octet-stream"})
            assert r.status_code == 200, (r.status_code, r.text)
            off += len(data)
    return {"id": f["id"]}


def wait_validated(c: httpx.Client, jid: str, timeout: float = 120) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{jid}").json()
        if not any(m["status"] in ("przesyłanie", "walidacja") for m in j["files"]):
            return j
        time.sleep(1)
    return c.get(f"/api/jobs/{jid}").json()
