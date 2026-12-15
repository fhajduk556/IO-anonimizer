"""Security audit runtime tests against the running server (scratch).

Creates throwaway users prefixed 'audsec_' (deactivated at the end). Never touches admin/redaktor lockout.
"""
import json
import socket
import ssl
import sys
import time
import warnings
from pathlib import Path

import cv2
import httpx
import numpy as np
import pyotp

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
BASE = "https://localhost:8443"
H = {"X-Requested-With": "anonimizator"}
ST = json.loads((ROOT / "testdata" / "e2e_state.json").read_text())
OUT = ROOT / "tools" / "audit_sec_users.json"
results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, info: str = "") -> None:
    results.append((name, bool(cond), info))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""))


def _settle(resp: httpx.Response) -> None:
    # server commits the DB session only after the response is sent (see audit finding) – give it time
    if resp.request.method != "GET":
        time.sleep(0.6)


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, verify=False, timeout=120, event_hooks={"response": [_settle]})


def login(c, user, pw, secret):
    r = c.post("/api/auth/login", json={"login": user, "password": pw}, headers=H)
    r.raise_for_status()
    assert r.json()["next"] == "totp", r.text
    r = c.post("/api/auth/totp", json={"code": pyotp.TOTP(secret).now()}, headers=H)
    assert r.status_code == 200, (r.status_code, r.text)
    return r


def onboard(admin, login_, role):
    """Create user via admin API and complete first login (TOTP setup + password change)."""
    r = admin.post("/api/admin/users", json={"login": login_, "role": role}, headers=H)
    if r.status_code == 409:
        uid = next(u["id"] for u in admin.get("/api/admin/users").json() if u["login"] == login_)
        r = admin.patch(f"/api/admin/users/{uid}", json={"reset_password": True, "reset_2fa": True, "unlock": True,
                                                          "active": True, "role": role}, headers=H)
        tmp = r.json()["temp_password"]
    else:
        tmp = r.json()["temp_password"]
        uid = r.json()["user"]["id"]
    c = client()
    r = c.post("/api/auth/login", json={"login": login_, "password": tmp}, headers=H)
    assert r.json()["next"] == "setup", r.text
    rs = c.get("/api/auth/totp-setup")
    assert rs.status_code == 200, (rs.status_code, rs.text, dict(c.cookies))
    setup = rs.json()
    r = c.post("/api/auth/totp-setup", json={"code": pyotp.TOTP(setup["secret"]).now()}, headers=H)
    codes = r.json()["recovery_codes"]
    pw = "AudytBezpiecz2026!" + login_
    r2 = c.post("/api/auth/change-password", json={"old_password": tmp, "new_password": pw}, headers=H)
    assert r2.status_code == 200, r2.text
    return {"c": c, "id": uid, "pw": pw, "secret": setup["secret"], "codes": codes, "setup": setup, "tmp": tmp}


def main():
    # ---------------------------------------------------------------- transport
    for ver, name in ((ssl.TLSVersion.TLSv1, "TLS1.0"), (ssl.TLSVersion.TLSv1_1, "TLS1.1")):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = ver
            ctx.maximum_version = ver
            ctx.set_ciphers("ALL:@SECLEVEL=0")
            with socket.create_connection(("127.0.0.1", 8443), timeout=3) as s, ctx.wrap_socket(s) as t:
                check(f"NF-17 {name} rejected", False, t.version())
        except (ssl.SSLError, OSError) as e:
            check(f"NF-17 {name} rejected", True, type(e).__name__)
    try:
        r = httpx.get("http://localhost:8443/api/health", timeout=3)
        check("NF-17 plain HTTP on 8443 refused", r.status_code >= 400, str(r.status_code))
    except Exception as e:
        check("NF-17 plain HTTP on 8443 refused", True, type(e).__name__)

    # ---------------------------------------------------------------- admin login, cookie flags
    admin = client()
    r = admin.post("/api/auth/login", json={"login": "admin", "password": ST["admin_pw"]}, headers=H)
    sc = r.headers.get("set-cookie", "")
    check("NF-17 cookie HttpOnly/Secure/SameSite", all(x in sc.lower() for x in ("httponly", "secure", "samesite=strict")), sc[:160])
    check("WF-01 password stage only -> /me 401", admin.get("/api/auth/me").status_code == 401)
    r = admin.post("/api/auth/totp", json={"code": "000000"}, headers=H)
    check("WF-01 wrong TOTP rejected", r.status_code == 401, str(r.status_code))
    r = admin.post("/api/auth/totp", json={"code": pyotp.TOTP(ST["totp_admin"]).now()}, headers=H)
    check("WF-01 admin full login", r.status_code == 200)
    hdrs = admin.get("/api/auth/me").headers
    check("NF-17 HSTS header", "strict-transport-security" in hdrs)
    r = admin.post("/api/admin/users", json={"login": "x_csrf", "role": "redaktor"})
    check("CSRF header enforced", r.status_code == 403, str(r.status_code))

    # ---------------------------------------------------------------- users
    upr = onboard(admin, "audsec_upr", "uprawniony")
    ed2 = onboard(admin, "audsec_ed2", "redaktor")
    adm2 = onboard(admin, "audsec_adm2", "admin")
    check("WF-02 QR + text secret", upr["setup"]["qr"].startswith("data:image/png;base64,") and len(upr["setup"]["secret"]) >= 16)
    check("WF-02 10 backup codes", len(upr["codes"]) == 10 and len(set(upr["codes"])) == 10)
    OUT.write_text(json.dumps({k: {kk: vv for kk, vv in v.items() if kk not in ("c", "setup")}
                               for k, v in (("upr", upr), ("ed2", ed2), ("adm2", adm2))}))

    # temp-password user is forced to change password
    r = admin.post("/api/admin/users", json={"login": "audsec_tmp", "role": "redaktor"}, headers=H)
    if r.status_code == 409:
        uid = next(u["id"] for u in admin.get("/api/admin/users").json() if u["login"] == "audsec_tmp")
        r = admin.patch(f"/api/admin/users/{uid}", json={"reset_password": True, "reset_2fa": True, "unlock": True, "active": True}, headers=H)
        tmp_pw, tmp_id = r.json()["temp_password"], uid
    else:
        tmp_pw, tmp_id = r.json()["temp_password"], r.json()["user"]["id"]
    c = client()
    c.post("/api/auth/login", json={"login": "audsec_tmp", "password": tmp_pw}, headers=H)
    sec = c.get("/api/auth/totp-setup").json()["secret"]
    c.post("/api/auth/totp-setup", json={"code": pyotp.TOTP(sec).now()}, headers=H)
    check("WF-05 temp password forces change", c.get("/api/jobs").status_code == 403)
    r = c.post("/api/auth/change-password", json={"old_password": tmp_pw, "new_password": "short11char"}, headers=H)
    check("WF-01 password <12 chars rejected", r.status_code == 400, str(r.status_code))

    # backup code login, single-use
    c = client()
    c.post("/api/auth/login", json={"login": "audsec_upr", "password": upr["pw"]}, headers=H)
    r = c.post("/api/auth/totp", json={"recovery_code": upr["codes"][0]}, headers=H)
    check("WF-02 backup code works", r.status_code == 200, str(r.status_code))
    c2 = client()
    c2.post("/api/auth/login", json={"login": "audsec_upr", "password": upr["pw"]}, headers=H)
    r = c2.post("/api/auth/totp", json={"recovery_code": upr["codes"][0]}, headers=H)
    check("WF-02 backup code single-use", r.status_code == 401, str(r.status_code))
    # TOTP replay: same code twice
    code = pyotp.TOTP(upr["secret"]).now()
    c3 = client(); c3.post("/api/auth/login", json={"login": "audsec_upr", "password": upr["pw"]}, headers=H)
    r1 = c3.post("/api/auth/totp", json={"code": code}, headers=H)
    c4 = client(); c4.post("/api/auth/login", json={"login": "audsec_upr", "password": upr["pw"]}, headers=H)
    r2 = c4.post("/api/auth/totp", json={"code": code}, headers=H)
    check("TOTP replay of same code rejected (ASVS 2.8.4)", not (r1.status_code == 200 and r2.status_code == 200),
          f"{r1.status_code},{r2.status_code}")

    # ---------------------------------------------------------------- lockout on throwaway users
    r = admin.post("/api/admin/users", json={"login": "audsec_lock", "role": "redaktor"}, headers=H)
    if r.status_code == 409:
        lid = next(u["id"] for u in admin.get("/api/admin/users").json() if u["login"] == "audsec_lock")
        r = admin.patch(f"/api/admin/users/{lid}", json={"reset_password": True, "reset_2fa": True, "unlock": True, "active": True}, headers=H)
        lpw = r.json()["temp_password"]
    else:
        lpw, lid = r.json()["temp_password"], r.json()["user"]["id"]
    c = client()
    codes = [c.post("/api/auth/login", json={"login": "audsec_lock", "password": "wrong-password-x"}, headers=H).status_code for _ in range(5)]
    r = c.post("/api/auth/login", json={"login": "audsec_lock", "password": lpw}, headers=H)
    check("WF-03 lock after 5 bad passwords (correct pw then refused)", r.status_code == 423, f"{codes} then {r.status_code} {r.text[:80]}")
    r = c.post("/api/auth/login", json={"login": "audsec_nonexistent", "password": "wrong-password-x"}, headers=H)
    check("user enumeration: locked (423) vs unknown (401) distinguishable", False, f"unknown -> {r.status_code}")
    u = next(u for u in admin.get("/api/admin/users").json() if u["login"] == "audsec_lock")
    check("WF-03 admin sees lock", u["locked"])
    admin.patch(f"/api/admin/users/{lid}", json={"unlock": True}, headers=H)
    # 5 bad TOTP codes (in setup stage) also lock
    c = client()
    c.post("/api/auth/login", json={"login": "audsec_lock", "password": lpw}, headers=H)
    codes = [c.post("/api/auth/totp-setup", json={"code": "000000"}, headers=H).status_code for _ in range(5)]
    r = c.post("/api/auth/login", json={"login": "audsec_lock", "password": lpw}, headers=H)
    check("WF-03 lock after 5 bad TOTP codes", r.status_code == 423, f"{codes} then {r.status_code}")
    # mixed: 4 bad pw, then good pw + 1 bad totp -> locked?
    admin.patch(f"/api/admin/users/{lid}", json={"unlock": True}, headers=H)
    c = client()
    for _ in range(4):
        c.post("/api/auth/login", json={"login": "audsec_lock", "password": "wrong-password-x"}, headers=H)
    c.post("/api/auth/login", json={"login": "audsec_lock", "password": lpw}, headers=H)
    c.post("/api/auth/totp-setup", json={"code": "000000"}, headers=H)
    r = c.post("/api/auth/login", json={"login": "audsec_lock", "password": lpw}, headers=H)
    check("WF-03 mixed pw+code failures counted together", r.status_code == 423, str(r.status_code))
    admin.patch(f"/api/admin/users/{lid}", json={"unlock": True, "active": False}, headers=H)

    # ---------------------------------------------------------------- role matrix
    ed = client(); login(ed, "redaktor", ST["ed_pw"], ST["totp_redaktor"])
    jobs = ed.get("/api/jobs").json()
    gj = next((j for j in jobs if j["status"] == "gotowe" and j["files"]), None)
    mid = gj["files"][0]["id"] if gj else "none"
    jid = gj["id"] if gj else "none"
    lives = ed.get("/api/live/history").json()
    rec = next((l["recording"] for l in lives if l["recording"]), None)
    roles = {"redaktor": ed, "uprawniony": upr["c"], "admin": admin}
    matrix = [
        ("GET", "/api/jobs", None, {"redaktor"}),
        ("POST", "/api/jobs", None, {"redaktor"}),
        ("GET", f"/api/jobs/{jid}", None, {"redaktor"}),
        ("GET", f"/api/media/{mid}/plan", None, {"redaktor"}),
        ("GET", f"/api/media/{mid}/proxy", None, {"redaktor"}),
        ("GET", f"/api/media/{mid}/download", None, {"redaktor"}),
        ("GET", f"/api/jobs/{jid}/download.zip", None, {"redaktor"}),
        ("GET", "/api/live/status", None, {"redaktor"}),
        ("GET", "/api/live/history", None, {"redaktor"}),
        ("GET", "/api/stats/global", None, {"redaktor", "uprawniony", "admin"}),
        ("GET", "/api/stats/files", None, {"redaktor", "uprawniony", "admin"}),
        ("GET", "/api/recovery/jobs", None, {"uprawniony"}),
        ("POST", "/api/recovery", {"job_id": "x", "reason": "x" * 25, "case_no": "1", "totp": "000000"}, {"uprawniony"}),
        ("POST", "/api/recovery/none/decision", {"approve": True, "totp": "000000"}, {"admin"}),
        ("GET", "/api/admin/users", None, {"admin"}),
        ("GET", "/api/admin/audit", None, {"admin"}),
        ("GET", "/api/admin/settings", None, {"admin"}),
        ("GET", "/api/admin/jobs", None, {"admin"}),
        ("PATCH", "/api/admin/reporters/none", {"name": "zz"}, {"admin"}),
    ]
    if rec:
        matrix.append(("GET", f"/api/live/recording/{rec}", None, {"redaktor"}))
    for method, path, body, allowed in matrix:
        got = {}
        for role, c in roles.items():
            hdr = {**H, "Range": "bytes=0-99"}
            r = c.request(method, path, json=body, headers=hdr) if body is not None else c.request(method, path, headers=hdr)
            got[role] = r.status_code
            if method == "POST" and path == "/api/jobs" and r.status_code == 200:
                ed.delete(f"/api/jobs/{r.json()['id']}", headers=H)
        bad = [role for role, code in got.items() if (role in allowed) == (code in (401, 403))]
        check(f"WF-04 matrix {method} {path.replace(mid, '{mid}').replace(jid, '{jid}')}", not bad, json.dumps(got))

    # ---------------------------------------------------------------- IDOR (second editor)
    e2 = ed2["c"]
    for method, path in (("GET", f"/api/jobs/{jid}"), ("GET", f"/api/media/{mid}/plan"), ("GET", f"/api/media/{mid}/proxy"),
                         ("GET", f"/api/media/{mid}/download"), ("GET", f"/api/jobs/{jid}/download.zip"),
                         ("GET", f"/api/media/{mid}/upload"), ("POST", f"/api/media/{mid}/approve"),
                         ("PUT", f"/api/media/{mid}/plan")) + ((("GET", f"/api/live/recording/{rec}"),) if rec else ()):
        r = e2.request(method, path, headers=H, json={} if method != "GET" else None)
        check(f"NF-19 IDOR editor2 {method} {path.split('/')[2]}/../{path.split('/')[-1]}", r.status_code in (403, 404), str(r.status_code))
    sts = ed.get("/api/stats/files").json()
    if sts:
        r = e2.get(f"/api/stats/files/{sts[0]['id']}")
        check("NF-19 IDOR stats of other editor", r.status_code in (403, 404), str(r.status_code))
    check("NF-19 editor2 job list excludes others", all(j["id"] != jid for j in e2.get("/api/jobs").json()))

    # ---------------------------------------------------------------- WF-56 deletion
    j_ed = ed.post("/api/jobs", headers=H).json()["id"]
    r = e2.delete(f"/api/jobs/{j_ed}", headers=H)
    check("WF-56 other editor cannot delete", r.status_code in (403, 404), str(r.status_code))
    r = upr["c"].delete(f"/api/jobs/{j_ed}", headers=H)
    check("WF-56 uprawniony cannot delete", r.status_code in (403, 404), str(r.status_code))
    r = ed.delete(f"/api/jobs/{j_ed}", headers=H)
    st = ed.get(f"/api/jobs/{j_ed}").json().get("status")
    check("WF-56 owner deletes -> wygasłe", r.status_code == 200 and st == "wygasłe", f"{r.status_code} {st}")
    j_ed = ed.post("/api/jobs", headers=H).json()["id"]
    r = admin.delete(f"/api/jobs/{j_ed}", headers=H)
    st = ed.get(f"/api/jobs/{j_ed}").json().get("status")
    check("WF-56 admin deletes -> wygasłe", r.status_code == 200 and st == "wygasłe", f"{r.status_code} {st}")
    r = ed.get(f"/api/jobs/{j_ed}")
    check("WF-55 expired job still listed", any(j["id"] == j_ed for j in ed.get("/api/jobs").json()))

    # ---------------------------------------------------------------- WF-54 retention settings
    orig = admin.get("/api/admin/settings").json()["values"]
    keep = {"retention_files_s": orig["retention_files_s"], "retention_live_s": orig["retention_live_s"]}
    try:
        for k in ("retention_files_s", "retention_live_s"):
            res = {v: admin.put("/api/admin/settings", json={k: v}, headers=H).status_code for v in (4, 5, 604800, 604801, -1)}
            check(f"WF-54 {k} range 5..604800", res == {4: 400, 5: 200, 604800: 200, 604801: 400, -1: 400}, json.dumps(res))
        r = admin.put("/api/admin/settings", json={"retention_files_s": "abc"}, headers=H)
        check("WF-54 non-numeric retention -> 4xx (not 500)", 400 <= r.status_code < 500, str(r.status_code))
        r = admin.put("/api/admin/settings", json={"retention_files_s": 5.9}, headers=H)
        check("WF-54 fractional retention handled", r.status_code in (200, 400), f"{r.status_code} -> {admin.get('/api/admin/settings').json()['values']['retention_files_s']}")
        r = admin.put("/api/admin/settings", json={"face_conf_mask": "abc"}, headers=H)
        check("settings: non-numeric threshold -> 4xx (not 500)", 400 <= r.status_code < 500, str(r.status_code))
    finally:
        r = admin.put("/api/admin/settings", json=keep, headers=H)
        now_v = admin.get("/api/admin/settings").json()["values"]
        check("retention settings restored", all(now_v[k] == v for k, v in keep.items()), json.dumps(keep))

    # ---------------------------------------------------------------- WF-05 2FA reset / deactivate
    r = admin.patch(f"/api/admin/users/{tmp_id}", json={"reset_2fa": True}, headers=H)
    c = client()
    r = c.post("/api/auth/login", json={"login": "audsec_tmp", "password": tmp_pw}, headers=H)
    check("WF-05 2FA reset -> next login requires setup", r.json().get("next") == "setup", r.text[:80])
    e2b = client(); login(e2b, "audsec_ed2", ed2["pw"], ed2["secret"])
    admin.patch(f"/api/admin/users/{ed2['id']}", json={"active": False}, headers=H)
    check("WF-05 deactivation kills sessions", e2b.get("/api/auth/me").status_code == 401)
    r = client().post("/api/auth/login", json={"login": "audsec_ed2", "password": ed2["pw"]}, headers=H)
    check("WF-05 deactivated cannot login", r.status_code == 401, str(r.status_code))
    admin.patch(f"/api/admin/users/{ed2['id']}", json={"active": True}, headers=H)
    r = admin.patch(f"/api/admin/users/{tmp_id}", json={"active": False}, headers=H)

    # ---------------------------------------------------------------- WF-06 logout
    c = client(); login(c, "audsec_adm2", adm2["pw"], adm2["secret"])
    cookie = c.cookies.get("anon_session")
    c.post("/api/auth/logout", headers=H)
    c2 = client(); c2.cookies.set("anon_session", cookie, domain="localhost")
    check("WF-06 logout invalidates server-side session", c2.get("/api/auth/me").status_code == 401)

    # ---------------------------------------------------------------- audit log immutability via API
    for m in ("DELETE", "PUT", "PATCH", "POST"):
        r = admin.request(m, "/api/admin/audit", headers=H)
        check(f"WF-62 {m} /api/admin/audit not allowed", r.status_code in (404, 405), str(r.status_code))
    a = admin.get("/api/admin/audit", params={"limit": 500}).json()
    acts = {x["action"] for x in a["rows"]}
    check("WF-62 audit chain ok", a["chain_ok"], str(a.get("chain_broken_at")))
    for need in ("auth.login", "auth.fail_password", "auth.locked", "user.created", "user.2fa_reset", "settings.changed",
                 "job.deleted", "user.deactivated"):
        check(f"WF-62 audit has {need}", need in acts)
    check("WF-62 logout audited", "auth.logout" in acts)

    print("\nSUMMARY:", sum(ok for _, ok, _ in results), "/", len(results))
    for n, ok, info in results:
        if not ok:
            print("  FAIL", n, info)


if __name__ == "__main__":
    main()
