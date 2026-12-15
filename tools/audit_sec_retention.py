"""NF-20 / WF-55 / WF-57 runtime test: 5 s retention job, crypto-shredding timing, work-dir plaintext (scratch)."""
import sqlite3
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit_sec_api import H, ROOT, ST, check, client, login, results  # noqa: E402

WORK = ROOT / "work"
seen: dict[str, float] = {}
stop = threading.Event()


def watch_work():
    while not stop.is_set():
        try:
            for p in WORK.rglob("*"):
                if p.is_file():
                    seen.setdefault(str(p.relative_to(WORK)), time.time())
        except OSError:
            pass
        time.sleep(0.3)


def db():
    return sqlite3.connect(f"file:{(ROOT / 'data' / 'anonimizator.db').as_posix()}?mode=ro", uri=True)


def main():
    admin = client(); login(admin, "admin", ST["admin_pw"], ST["totp_admin"])
    ed = client(); login(ed, "redaktor", ST["ed_pw"], ST["totp_redaktor"])
    keep = {k: admin.get("/api/admin/settings").json()["values"][k] for k in ("retention_files_s", "retention_live_s")}
    try:
        admin.put("/api/admin/settings", json={"retention_files_s": 5}, headers=H)
        job = ed.post("/api/jobs", headers=H).json()
    finally:
        admin.put("/api/admin/settings", json=keep, headers=H)
    check("restored retention", admin.get("/api/admin/settings").json()["values"]["retention_files_s"] == keep["retention_files_s"])
    jid = job["id"]
    check("job got retention 5 s", job["retention_s"] == 5, str(job["retention_s"]))
    threading.Thread(target=watch_work, daemon=True).start()
    src = ROOT / "testdata" / "test720.mp4"
    f = ed.post(f"/api/jobs/{jid}/files", json={"name": src.name, "size": src.stat().st_size}, headers=H).json()
    with open(src, "rb") as fh:
        off = 0
        while data := fh.read(f["chunk_size"]):
            ed.put(f"/api/media/{f['id']}/upload", params={"offset": off}, content=data,
                   headers={**H, "Content-Type": "application/octet-stream"})
            off += len(data)
    while ed.get(f"/api/jobs/{jid}").json()["files"][0]["status"] in ("przesyłanie", "walidacja"):
        time.sleep(0.5)
    exp = db().execute("select expires_at, status from jobs where id=?", (jid,)).fetchone()
    check("uploaded-but-not-started job has an expiry (retention applies)", exp[0] is not None, f"expires_at={exp[0]} status={exp[1]}")
    r = ed.post(f"/api/jobs/{jid}/start", json={"config": {"face": True, "txt": {"plates": False, "other": False},
                                                          "voice": {"mute_pii": False, "modify": False}}}, headers=H)
    print("start", r.status_code)
    t0 = time.time()
    while True:
        m = ed.get(f"/api/jobs/{jid}").json()["files"][0]
        if m["status"] in ("do przeglądu", "błąd", "wygasłe"):
            break
        if time.time() - t0 > 900:
            print("timeout"); break
        time.sleep(0.5)
    print("analysis ->", m["status"], round(time.time() - t0), "s")
    # poll key destruction + file deletion
    vault = ROOT / "data" / "vault" / jid
    key_t = files_t = None
    t_end = time.time() + 120
    while time.time() < t_end and (key_t is None or files_t is None):
        row = db().execute("select j.expires_at, k.destroyed_at, j.status from jobs j join keys k on k.key_id=j.key_id where j.id=?", (jid,)).fetchone()
        if row[1] is not None and key_t is None:
            key_t = row[1]
        if key_t is not None and files_t is None and not vault.exists():
            files_t = time.time()
        time.sleep(0.1)
    expires_at = row[0]
    check("NF-20 key destroyed <=5 s after expiry", key_t is not None and key_t - expires_at <= 5,
          f"lag={None if key_t is None else round(key_t - expires_at, 2)} s")
    check("NF-20 files deleted <=60 s after expiry", files_t is not None and files_t - expires_at <= 60,
          f"lag={None if files_t is None else round(files_t - expires_at, 2)} s")
    j = ed.get(f"/api/jobs/{jid}").json()
    check("WF-55 status wygasłe, no content", j["status"] == "wygasłe" and all(x["name"] is None for x in j["files"]), j["status"])
    r = ed.get(f"/api/media/{f['id']}/plan")
    check("WF-55 plan inaccessible after expiry", r.status_code == 410, str(r.status_code))
    stop.set()
    time.sleep(0.5)
    left = [p for p in WORK.rglob("*") if p.is_file()]
    print("work-dir files seen during processing:", sorted(seen))
    plain = [n for n in seen if n.endswith((".mp4", ".mov", ".mp3", ".wav"))]
    check("WF-57 no plaintext media in on-disk work dir (local mode, ANON_WORK_DIR not tmpfs)", not plain, str(plain))
    check("WF-57 work dir cleaned after stage", not left, str(left))


if __name__ == "__main__":
    import warnings
    warnings.filterwarnings("ignore")
    main()
    print("\nSUMMARY:", sum(ok for _, ok, _ in results), "/", len(results))
    for n, ok, info in results:
        if not ok:
            print("  FAIL", n, info)
