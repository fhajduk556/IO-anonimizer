"""Test end-to-end przez API: logowanie z TOTP, profil reportera, przesłanie pliku, analiza, zatwierdzenie, pobranie.

python tools/e2e.py [plik] [--reporter zdjęcie.jpg]
"""
import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import httpx
import pyotp

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://localhost:8443"
H = {"X-Requested-With": "anonimizator"}
STATE = ROOT / "testdata" / "e2e_state.json"
NEW_PW = "NoweHasloAdmina2026!"
ED_PW = "HasloRedaktora2026!"


def ok(r: httpx.Response) -> dict:
    if r.status_code >= 400:
        print("BŁĄD", r.request.method, r.request.url, r.status_code, r.text[:500])
        sys.exit(1)
    return r.json() if "json" in r.headers.get("content-type", "") else {}


def login(c: httpx.Client, user: str, pw: str, st: dict) -> None:
    r = ok(c.post("/api/auth/login", json={"login": user, "password": pw}, headers=H))
    if r["next"] == "setup":
        setup = ok(c.get("/api/auth/totp-setup"))
        st[f"totp_{user}"] = setup["secret"]
        STATE.write_text(json.dumps(st))
        ok(c.post("/api/auth/totp-setup", json={"code": pyotp.TOTP(setup["secret"]).now()}, headers=H))
    else:
        ok(c.post("/api/auth/totp", json={"code": pyotp.TOTP(st[f"totp_{user}"]).now()}, headers=H))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?", default=str(ROOT / "testdata" / "test720.mp4"))
    ap.add_argument("--reporter", default=str(ROOT / "testdata" / "lena.jpg"))
    ap.add_argument("--no-voice", action="store_true")
    a = ap.parse_args()
    st = json.loads(STATE.read_text()) if STATE.exists() else {}

    admin = httpx.Client(base_url=BASE, verify=False, timeout=120)
    if "admin_pw" not in st:
        note = (ROOT / "data" / "PIERWSZE_LOGOWANIE.txt").read_text(encoding="utf-8")
        st["admin_pw"] = note.split("Hasło tymczasowe:")[1].split()[0]
    login(admin, "admin", st["admin_pw"], st)
    if ok(admin.get("/api/auth/me"))["must_change_password"]:
        ok(admin.post("/api/auth/change-password", json={"old_password": st["admin_pw"], "new_password": NEW_PW}, headers=H))
        st["admin_pw"] = NEW_PW
        STATE.write_text(json.dumps(st))
    print("admin zalogowany")

    users = ok(admin.get("/api/admin/users"))
    if not any(u["login"] == "redaktor" for u in users):
        r = ok(admin.post("/api/admin/users", json={"login": "redaktor", "role": "redaktor"}, headers=H))
        st["ed_tmp"] = r["temp_password"]
        STATE.write_text(json.dumps(st))

    reps = ok(admin.get("/api/reporters"))
    rep_id = reps[0]["id"] if reps else None
    if not rep_id and a.reporter:
        img = cv2.imread(a.reporter)
        files = []
        for i, (sc, flip) in enumerate(((1.0, False), (1.3, True), (0.9, False), (1.15, True))):
            im = cv2.resize(img, None, fx=sc, fy=sc)
            if flip:
                im = cv2.flip(im, 1)
            files.append(("photos", (f"rep{i}.jpg", cv2.imencode(".jpg", im)[1].tobytes(), "image/jpeg")))
        r = admin.post("/api/admin/reporters", data={"name": "Reporter testowy", "consent": "true"}, files=files, headers=H)
        rep_id = ok(r)["reporter"]["id"]
        print("profil reportera:", ok(r).get("rejected"))

    ed = httpx.Client(base_url=BASE, verify=False, timeout=120)
    pw = st.get("ed_pw", st.get("ed_tmp"))
    login(ed, "redaktor", pw, st)
    if ok(ed.get("/api/auth/me"))["must_change_password"]:
        ok(ed.post("/api/auth/change-password", json={"old_password": pw, "new_password": ED_PW}, headers=H))
        st["ed_pw"] = ED_PW
        STATE.write_text(json.dumps(st))
    print("redaktor zalogowany")

    src = Path(a.file)
    job = ok(ed.post("/api/jobs", headers=H))
    f = ok(ed.post(f"/api/jobs/{job['id']}/files", json={"name": src.name, "size": src.stat().st_size}, headers=H))
    chunk = f["chunk_size"]
    t0 = time.time()
    with open(src, "rb") as fh:
        off = 0
        while data := fh.read(chunk):
            ok(ed.put(f"/api/media/{f['id']}/upload", params={"offset": off}, content=data,
                      headers={**H, "Content-Type": "application/octet-stream"}))
            off += len(data)
    while True:
        j = ok(ed.get(f"/api/jobs/{job['id']}"))
        m = j["files"][0]
        if m["status"] not in ("przesyłanie", "walidacja"):
            break
        time.sleep(0.5)
    print(f"przesłano i zweryfikowano w {time.time() - t0:.1f} s:", m["status"], m.get("error") or "",
          m["width"], m["height"], m["fps"], m["duration_s"])
    if m["status"] != "przesłane":
        sys.exit(1)
    cfg = {"face": True, "txt": {"plates": True, "other": True},
           "voice": {"mute_pii": not a.no_voice, "modify": not a.no_voice}}
    ok(ed.post(f"/api/jobs/{job['id']}/start", json={"config": cfg, "reporter_id": rep_id}, headers=H))
    t0 = time.time()
    last = None
    while True:
        m = ok(ed.get(f"/api/jobs/{job['id']}"))["files"][0]
        cur = (m["status"], m["stage"], round(m["progress"] or 0, 2))
        if cur != last:
            print(f"  {time.time() - t0:6.1f} s  {cur}")
            last = cur
        if m["status"] in ("do przeglądu", "błąd"):
            break
        time.sleep(1)
    analysis_s = time.time() - t0
    if m["status"] == "błąd":
        print("BŁĄD analizy:", m["error"])
        sys.exit(1)
    p = ok(ed.get(f"/api/media/{m['id']}/plan"))
    plan = p["plan"]
    print(f"analiza {analysis_s:.1f} s (RTF {analysis_s / m['duration_s']:.2f})")
    print("ścieżki:", {t: sum(1 for x in plan["tracks"] if x["type"] == t) for t in ("face", "plate", "text")},
          "reporter:", [x["pseudonym"] for x in plan["tracks"] if x["state"] == "reporter"])
    print("mówcy:", [(s["id"], s.get("role"), s.get("language")) for s in plan.get("speakers", [])])
    print("wyciszenia:", [(round(x["start"], 1), x["text"], x["category"]) for x in plan.get("mute", [])])
    words = [w["text"] for seg in plan.get("transcript", []) for w in seg.get("words", [])] if plan.get("transcript") else []
    if words:
        print("transkrypcja:", " ".join(words)[:600])
    print("do przeglądu:", len(p["review"]), [r.get("reason") or r.get("kind") for r in p["review"][:8]])
    ok(ed.post(f"/api/media/{m['id']}/approve", json={"confirm_unresolved": True}, headers=H))
    t0 = time.time()
    while True:
        m = ok(ed.get(f"/api/jobs/{job['id']}"))["files"][0]
        if m["status"] in ("gotowe", "błąd", "do przeglądu"):
            break
        time.sleep(1)
    print(f"render {time.time() - t0:.1f} s ->", m["status"], m.get("error") or "")
    if m["status"] != "gotowe":
        p = ok(ed.get(f"/api/media/{m['id']}/plan"))
        print("pozostałości:", [x for x in p["review"]][:5])
        if m["status"] != "do przeglądu":
            sys.exit(1)
        return
    out = ROOT / "testdata" / f"wynik_{src.stem}.{m['container']}"
    with ed.stream("GET", f"/api/media/{m['id']}/download") as r:
        with open(out, "wb") as fh:
            for b in r.iter_bytes():
                fh.write(b)
    print("pobrano:", out, out.stat().st_size)
    print("statystyki:", ok(ed.get("/api/stats/files"))[0])


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    main()
