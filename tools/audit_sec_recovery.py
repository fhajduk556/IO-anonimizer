"""Recovery workflow (WF-49..WF-52) + reporter profile validation (WF-07/08) runtime tests (scratch)."""
import json
import sqlite3
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pyotp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_sec_api import H, ROOT, ST, check, client, login, results  # noqa: E402

U = json.loads((ROOT / "tools" / "audit_sec_users.json").read_text())
JOB = sys.argv[1] if len(sys.argv) > 1 else "c8f7229d-d756-4353-ab9e-8eaf33bc28c7"
EXPIRED = "7453b575"


def db():
    return sqlite3.connect(f"file:{(ROOT / 'data' / 'anonimizator.db').as_posix()}?mode=ro", uri=True)


def recovery():
    admin = client(); login(admin, "admin", ST["admin_pw"], ST["totp_admin"])
    upr = client(); login(upr, "audsec_upr", U["upr"]["pw"], U["upr"]["secret"])
    ed = client(); login(ed, "redaktor", ST["ed_pw"], ST["totp_redaktor"])
    totp = lambda: pyotp.TOTP(U["upr"]["secret"]).now()
    good = {"job_id": JOB, "reason": "Postępowanie sądowe – wezwanie sądu nr 1", "case_no": "II K 123/26"}

    codes = [upr.post("/api/recovery", json={**good, "totp": "000000"}, headers=H).status_code for _ in range(6)]
    locked = next(u for u in admin.get("/api/admin/users").json() if u["login"] == "audsec_upr")["locked"]
    check("WF-50 request without valid TOTP rejected", set(codes) == {401}, str(codes))
    check("WF-50 TOTP brute force on recovery counts toward lockout", locked, f"6 bad codes, locked={locked}")
    if locked:
        admin.patch(f"/api/admin/users/{U['upr']['id']}", json={"unlock": True}, headers=H)
    r = upr.post("/api/recovery", json={**good, "reason": "x" * 19, "totp": totp()}, headers=H)
    check("WF-49 reason <20 chars rejected", r.status_code == 400, str(r.status_code))
    r = upr.post("/api/recovery", json={**good, "reason": " " * 10 + "a" * 15 + " " * 10, "totp": totp()}, headers=H)
    check("WF-49 reason padded with spaces rejected", r.status_code == 400, str(r.status_code))
    r = upr.post("/api/recovery", json={**good, "case_no": "  ", "totp": totp()}, headers=H)
    check("WF-49 empty case number rejected", r.status_code == 400, str(r.status_code))
    exp_id = db().execute("select id from jobs where id like ?", (EXPIRED + "%",)).fetchone()[0]
    r = upr.post("/api/recovery", json={**good, "job_id": exp_id, "totp": totp()}, headers=H)
    check("WF-52 request for expired job -> 410 with message", r.status_code == 410, f"{r.status_code} {r.text[:90]}")
    r = upr.get("/api/recovery/jobs")
    check("WF-52 expired jobs not offered", all(j["id"] != exp_id for j in r.json()))

    rq = upr.post("/api/recovery", json={**good, "totp": totp()}, headers=H).json()
    check("WF-49 valid request -> oczekuje", rq.get("status") == "oczekuje", str(rq.get("status")))
    rid = rq["id"]
    r = upr.post(f"/api/recovery/{rid}/link", headers=H)
    check("WF-51 no link before approval", r.status_code == 409, str(r.status_code))
    r = upr.post(f"/api/recovery/{rid}/decision", json={"approve": True, "totp": totp()}, headers=H)
    check("WF-50 requester (uprawniony) cannot approve", r.status_code == 403, str(r.status_code))
    # requester promoted to admin still cannot approve own request
    admin.patch(f"/api/admin/users/{U['upr']['id']}", json={"role": "admin"}, headers=H)
    r = upr.post(f"/api/recovery/{rid}/decision", json={"approve": True, "totp": totp()}, headers=H)
    check("WF-50 requester promoted to admin cannot self-approve", r.status_code == 403, str(r.status_code))
    admin.patch(f"/api/admin/users/{U['upr']['id']}", json={"role": "uprawniony"}, headers=H)
    r = admin.post(f"/api/recovery/{rid}/decision", json={"approve": True, "totp": "000000"}, headers=H)
    check("approver must give TOTP", r.status_code == 401, str(r.status_code))
    r = admin.post(f"/api/recovery/{rid}/decision", json={"approve": True, "totp": pyotp.TOTP(ST["totp_admin"]).now()}, headers=H)
    check("WF-50 other admin approves", r.status_code == 200 and r.json()["status"] == "zatwierdzony", r.text[:100])
    r = ed.post(f"/api/recovery/{rid}/link", headers=H)
    check("WF-51 editor cannot get link", r.status_code == 403, str(r.status_code))
    t0 = time.time()
    link = upr.post(f"/api/recovery/{rid}/link", headers=H).json()
    check("WF-51 link valid 15 min", abs(link["expires_at"] - t0 - 900) < 5, str(round(link["expires_at"] - t0)))
    r = upr.post(f"/api/recovery/{rid}/link", headers=H)
    check("WF-51 link issued only once", r.status_code == 409, str(r.status_code))
    r = admin.get(link["url"])
    check("WF-51 admin cannot use link", r.status_code == 403, str(r.status_code))
    with upr.stream("GET", link["url"]) as r:
        body = b"".join(r.iter_bytes())
        code, cd = r.status_code, r.headers.get("content-disposition")
    check("WF-51 requester downloads original", code == 200 and b"ftyp" in body[:64], f"{code} {len(body)} B {cd}")
    r = upr.get(link["url"])
    check("WF-51 second use rejected", r.status_code == 403, str(r.status_code))
    st = [x for x in upr.get("/api/recovery").json() if x["id"] == rid][0]["status"]
    check("WF-51 status pobrany", st == "pobrany", st)
    rows = admin.get("/api/admin/audit", params={"limit": 200}).json()["rows"]
    acts = {(x["action"], x["object_id"]): x for x in rows}
    for a in ("recovery.requested", "recovery.approved", "recovery.link_issued", "recovery.downloaded"):
        check(f"WF-51 audit {a}", (a, rid) in acts)
    d = acts.get(("recovery.downloaded", rid), {}).get("details", {})
    check("WF-51 download audit has reason/case/job/user", d.get("reason") and d.get("case_no") and d.get("job"),
          json.dumps(d, ensure_ascii=False)[:120])
    check("WF-50 bad TOTP on recovery audited", any(x["action"] == "recovery.bad_totp" for x in rows))
    # rejection path
    rq2 = upr.post("/api/recovery", json={**good, "totp": totp()}, headers=H).json()
    admin.post(f"/api/recovery/{rq2['id']}/decision", json={"approve": False, "totp": pyotp.TOTP(ST["totp_admin"]).now()}, headers=H)
    r = upr.post(f"/api/recovery/{rq2['id']}/link", headers=H)
    check("rejected request -> no link", r.status_code == 409, str(r.status_code))
    # recovery after approval but job deleted (retention passed) -> 410 at link use
    return admin, upr, ed


def mk(img, scale=1.0, fmt=".jpg", flip=False):
    im = cv2.resize(img, None, fx=scale, fy=scale) if scale != 1.0 else img
    if flip:
        im = cv2.flip(im, 1)
    return cv2.imencode(fmt, im)[1].tobytes()


def reporters(admin, ed):
    lena = cv2.imread(str(ROOT / "testdata" / "lena.jpg"))
    messi = cv2.imread(str(ROOT / "testdata" / "messi5.jpg"))
    good = [("photos", (f"l{i}.jpg", mk(lena, s, flip=f), "image/jpeg")) for i, (s, f) in enumerate(((1.0, 0), (1.2, 1), (0.9, 0)))]
    post = lambda files, consent="true", name="Audyt reporter": admin.post(
        "/api/admin/reporters", data={"name": name, "consent": consent}, files=files, headers=H)
    r = post(good, consent="false")
    check("WF-08 consent required", r.status_code == 400, str(r.status_code))
    r = post(good[:2])
    check("WF-07 <3 photos rejected", r.status_code == 400, str(r.status_code))
    r = post(good * 4)
    check("WF-07 >10 photos rejected", r.status_code == 400, str(r.status_code))
    blank = np.full((600, 600, 3), 128, np.uint8)
    r = post([("photos", (f"b{i}.jpg", mk(blank), "image/jpeg")) for i in range(3)])
    check("WF-07 no-face photos rejected with message", r.status_code == 400 and "twarzy" in r.text, r.text[:150])
    r = post(good[:2] + [("photos", ("small.jpg", mk(lena, 0.25), "image/jpeg"))])
    check("WF-07 face <112 px rejected", r.status_code == 400 and "112" in r.text, r.text[:200])
    r = post(good[:2] + [("photos", ("fake.jpg", b"not an image at all", "image/jpeg"))])
    check("WF-07 non-image rejected", r.status_code == 400, r.text[:150])
    two = np.concatenate([lena, lena], axis=1)
    r = post(good[:2] + [("photos", ("two.jpg", mk(two), "image/jpeg"))])
    check("WF-07 two faces rejected", r.status_code == 400 and "jedna" in r.text, r.text[:200])
    m3 = [("photos", (f"m{i}.jpg", mk(messi, s, flip=f), "image/jpeg")) for i, (s, f) in enumerate(((3.0, 0), (3.5, 1), (3.2, 0)))]
    r = post(good + m3[:1])
    check("WF-07 different person photo flagged (3 lena + 1 messi)", "inną osobę" in r.text, f"{r.status_code} {r.text[:250]}")
    if r.status_code == 200:
        admin.delete(f"/api/admin/reporters/{r.json()['reporter']['id']}", headers=H)
    r = post(good[:2] + m3[:2])
    check("WF-07 2 lena + 2 messi -> mixed set not accepted", r.status_code == 400 or "inną osobę" in r.text, f"{r.status_code} {r.text[:250]}")
    if r.status_code == 200:
        admin.delete(f"/api/admin/reporters/{r.json()['reporter']['id']}", headers=H)
    png = [("photos", ("p.png", mk(lena, 1.1, ".png"), "image/png"))]
    r = post(good + png)
    ok = r.status_code == 200
    check("WF-07 valid JPG+PNG profile created", ok, r.text[:200])
    if not ok:
        return
    rp = r.json()["reporter"]
    rid = rp["id"]
    check("WF-08 consent_at/consent_by recorded", rp["consent_at"] and rp["consent_by"], json.dumps(rp)[:150])
    row = db().execute("select key_id, photos from reporters where id=?", (rid,)).fetchone()
    files = list((ROOT / "data" / "vault" / "reporters" / rid).iterdir())
    check("NF-16 reporter photos encrypted (ANV1)", all(f.read_bytes()[:4] == b"ANV1" for f in files), str([f.name for f in files]))
    # deleting photos down to 3 then trying below 3
    r = admin.delete(f"/api/admin/reporters/{rid}/photos/0", headers=H)
    r = admin.delete(f"/api/admin/reporters/{rid}/photos/0", headers=H)
    check("WF-07 cannot go below 3 photos", r.status_code == 400, str(r.status_code))
    r = ed.post(f"/api/admin/reporters", data={"name": "x", "consent": "true"}, files=good, headers=H)
    check("WF-07 editor cannot create profile", r.status_code == 403, str(r.status_code))
    r = admin.delete(f"/api/admin/reporters/{rid}", headers=H)
    time.sleep(1)
    k = db().execute("select wrapped_dek is null from keys where key_id=?", (row[0],)).fetchone()
    check("WF-07 delete removes photos+embeddings and key", not (ROOT / "data" / "vault" / "reporters" / rid).exists() and k[0] == 1,
          f"dir_exists={(ROOT / 'data' / 'vault' / 'reporters' / rid).exists()} key_destroyed={k[0]}")


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    admin, upr, ed = recovery()
    reporters(admin, ed)
    print("\nSUMMARY:", sum(ok for _, ok, _ in results), "/", len(results))
    for n, ok, info in results:
        if not ok:
            print("  FAIL", n, info)
