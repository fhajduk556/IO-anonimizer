"""Audyt WF-34 (dziennik), WF-58..WF-61 (statystyki vs baza, CSV, po wygaśnięciu), WF-16 po ponownej edycji."""
import csv
import io
import json
import sqlite3
import time

from audit_files_common import AUD, H, ROOT, client

raw = (AUD / "state.json").read_bytes()
try:
    st = json.loads(raw.decode("utf-8"))
except UnicodeDecodeError:
    st = json.loads(raw.decode("cp1250"))
ids, jid = st["ids"], st["job"]
ed, adm = client("redaktor"), client("admin")
mids = set(ids.values())

rows = adm.get("/api/admin/audit?limit=300").json()["rows"]
mine = [(r["action"], r["details"]) for r in rows if r["object_id"] in mids or r["object_id"] == jid]
print("AUDIT for job:", json.dumps(mine, ensure_ascii=False)[:1500])

# ---- statystyki: baza tylko do odczytu
db = sqlite3.connect(f"file:{(ROOT / 'data' / 'anonimizator.db').as_posix()}?mode=ro", uri=True)
db.row_factory = sqlite3.Row
F = ("words_muted", "faces", "plates", "text_regions", "voices_modified", "process_s", "bytes_in", "bytes_out",
     "duration_s", "frames")
since = time.time() - 30 * 86400
srows = db.execute("select * from statistics where created_at >= ?", (since,)).fetchall()
g = ed.get("/api/stats/global").json()
calc = {f: sum(r[f] or 0 for r in srows) for f in F}
print("global API vs DB sums:", {f: (g["sums"][f], round(calc[f], 2)) for f in F if abs(g["sums"][f] - calc[f]) > 0.01} or "equal")
print("files/sessions:", g["files"], g["sessions"], "DB:", sum(r["kind"] == "file" for r in srows), sum(r["kind"] == "live" for r in srows))
print("rtf_median API", g["rtf_median"], "(files only); incl. sessions would be",
      sorted([r["rtf"] for r in srows if r["rtf"]])[len([r for r in srows if r["rtf"]]) // 2])
cols = [c[1] for c in db.execute("pragma table_info(statistics)")]
print("statistics columns:", cols)
exp = db.execute("select count(*) from statistics s join media m on m.id = s.media_id where m.status='wygasłe'").fetchone()[0]
print("stats rows whose media expired (kept):", exp)
# plan_stats vs wiersze dla naszych plików
for name, mid in ids.items():
    r = db.execute("select * from statistics where media_id=?", (mid,)).fetchone()
    m = db.execute("select * from media where id=?", (mid,)).fetchone()
    plan = ed.get(f"/api/media/{mid}/plan").json()["plan"]
    exp_ = {"words_muted": sum(1 for x in plan["mute"] if x["state"] == "muted"),
            "words_muted_excl_ranges": sum(1 for x in plan["mute"] if x["state"] == "muted" and x.get("w") is not None),
            "faces": sum(1 for t in plan["tracks"] if t["type"] == "face" and t["state"] == "masked"),
            "text_regions": sum(1 for t in plan["tracks"] if t["type"] == "text" and t["state"] == "masked"),
            "voices": sum(1 for s in plan["speakers"] if s["role"] == "other"),
            "process_spec(render_end-analysis_start)": round(m["render_finished"] - m["analysis_started"], 2),
            "rtf_check": round(r["process_s"] / r["duration_s"], 3),
            "avg_fps_check": round(m["analyzed_frames"] / m["image_analysis_s"], 2) if m["image_analysis_s"] else 0}
    print(name, "row:", {k: r[k] for k in ("words_muted", "faces", "text_regions", "voices_modified", "process_s", "rtf", "avg_fps", "frames", "bytes_in", "bytes_out")}, "expected:", exp_)

# ---- CSV
for scope in ("files", "global"):
    r = ed.get(f"/api/stats/export.csv?scope={scope}")
    txt = r.content.decode("utf-8-sig")
    rr = list(csv.reader(io.StringIO(txt), delimiter=";"))
    print("CSV", scope, r.status_code, r.headers.get("content-type"), "header:", rr[0], "rows:", len(rr) - 1)
r = ed.get("/api/stats/export.csv?scope=global&days=-5")
print("CSV days=-5:", r.status_code, r.text[:120])
r = ed.get("/api/stats/global?days=abc")
print("global days=abc:", r.status_code)
r = adm.get("/api/stats/global")
print("admin global:", r.status_code, "admin files:", adm.get("/api/stats/files").status_code)

# ---- WF-16: ponowna edycja po zatwierdzeniu
mov = ids["clip.mov"]
d = ed.get(f"/api/media/{mov}/plan").json()
r = ed.put(f"/api/media/{mov}/plan", json={"plan": d["plan"], "plan_version": d["plan_version"]}, headers=H)
j = ed.get(f"/api/jobs/{jid}").json()
fm = next(f for f in j["files"] if f["id"] == mov)
print("after re-edit:", r.status_code, fm["status"], "approved_at", fm["approved_at"], "has_result", fm["has_result"],
      "download:", ed.get(f"/api/media/{mov}/download").status_code, "job:", j["status"])
# ---- usunięcie zadania -> statystyki zostają
before = len(ed.get("/api/stats/files").json())
r = ed.delete(f"/api/jobs/{jid}", headers=H)
time.sleep(3)
after = ed.get("/api/stats/files").json()
print("delete job:", r.status_code, "stats rows before/after:", before, len(after),
      "plan after delete:", ed.get(f"/api/media/{mov}/plan").status_code,
      "download after delete:", ed.get(f"/api/media/{mov}/download").status_code)
