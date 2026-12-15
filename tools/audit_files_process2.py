"""Faza 2: edycje planu jak w edytorze (odmaskowanie, maska ręczna z 2 klatkami kluczowymi, wyciszenie słowa,
przywrócenie słowa, wyciszenie zakresu), zatwierdzenie, renderowanie, pobranie (+ZIP)."""
import copy
import json
import time

from audit_files_common import AUD, H, client

st = json.loads((AUD / "state.json").read_text())
ed = client("redaktor")
jid, ids = st["job"], st["ids"]
out = {"edits": {}}


def span(t):
    return t["keyframes"][0]["t"], t["keyframes"][-1]["t"]


def put(mid, plan, ver):
    r = ed.put(f"/api/media/{mid}/plan", json={"plan": plan, "plan_version": ver}, headers=H)
    return r


# ---------------- MP4
mid = ids["clip_meta.mp4"]
d = ed.get(f"/api/media/{mid}/plan").json()
plan, ver = d["plan"], d["plan_version"]
(AUD / "plan_mp4_before.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))
print("tracks:", [(t["id"], t["type"], t["state"], len(t["keyframes"]), span(t)) for t in plan["tracks"]])
print("mute:", [(m.get("w"), m["start"], m["end"], m["text"], m["category"]) for m in plan["mute"]])
print("review items:", len(d["review"]), [i["type"] for i in d["review"]])

# odporność PUT
for name, body in (("no plan key", {"plan_version": ver}),
                   ("kf without box", {"plan": {**plan, "tracks": [{"id": "X", "type": "face", "state": "masked",
                                                                     "keyframes": [{"t": 1}]}]}, "plan_version": ver}),
                   ("box as string", {"plan": {**plan, "tracks": [{"id": "X", "type": "face", "state": "masked",
                                                                    "keyframes": [{"t": 1, "box": "abc"}]}]}, "plan_version": ver}),
                   ("plan_version stale", {"plan": plan, "plan_version": ver - 1})):
    r = ed.put(f"/api/media/{mid}/plan", json=body, headers=H)
    out.setdefault("put_robustness", []).append((name, r.status_code, r.text[:120]))

p2 = copy.deepcopy(plan)
cands = sorted([t for t in p2["tracks"] if t["state"] == "masked" and len(t["keyframes"]) >= 3],
               key=lambda t: -(span(t)[1] - span(t)[0]))
unm = cands[0] if cands else None
if unm:
    unm["state"] = "unmasked"
    unm["resolved"] = True
    k = unm["keyframes"][len(unm["keyframes"]) // 2]
    out["edits"]["unmasked"] = {"id": unm["id"], "type": unm["type"], "t": k["t"], "box": k["box"]}
    masked_other = next((t for t in cands[1:]), None)
    if masked_other:
        k2 = masked_other["keyframes"][len(masked_other["keyframes"]) // 2]
        out["edits"]["masked_check"] = {"id": masked_other["id"], "type": masked_other["type"], "t": k2["t"], "box": k2["box"]}
manual = {"id": "M-audit1", "pseudonym": "", "type": "text", "state": "masked", "source": "manual", "conf": 1,
          "review": False, "start": 1.0, "end": 3.0,
          "keyframes": [{"t": 1.0, "box": [40, 40, 200, 150]}, {"t": 2.0, "box": [400, 40, 200, 150]}]}
p2["tracks"].append(manual)
out["edits"]["manual"] = manual
muted_idx = {m.get("w") for m in p2["mute"]}
busy = [(m["start"] - 0.5, m["end"] + 0.5) for m in p2["mute"]]
word = None
for i, w in enumerate(p2["words"]):
    if i in muted_idx or w["end"] - w["start"] < 0.15 or w["start"] < 0.5:
        continue
    if any(a < w["end"] and b > w["start"] for a, b in busy):
        continue
    word = (i, w)
    break
if word:
    i, w = word
    p2["mute"].append({"w": i, "start": w["start"], "end": w["end"], "text": w["text"], "category": "ręczne",
                       "speaker": w.get("speaker"), "state": "muted", "source": "manual"})
    out["edits"]["word_muted"] = {"w": i, "start": w["start"], "end": w["end"], "text": w["text"]}
    busy.append((w["start"] - 0.5, w["end"] + 0.5))
auto = [m for m in p2["mute"] if m.get("source") == "auto"]
if auto:
    auto[0]["state"] = "unmuted"
    auto[0]["resolved"] = True
    out["edits"]["word_unmuted"] = {"w": auto[0].get("w"), "start": auto[0]["start"], "end": auto[0]["end"], "text": auto[0]["text"]}
for s0 in (7.0, 8.0, 5.0, 4.0, 9.0):
    if not any(a < s0 + 0.5 and b > s0 for a, b in busy):
        p2["mute"].append({"w": None, "start": s0, "end": s0 + 0.5, "text": "", "category": "ręczne", "state": "muted",
                           "source": "manual"})
        out["edits"]["range_muted"] = {"start": s0, "end": s0 + 0.5}
        break
r = put(mid, p2, ver)
print("PUT mp4:", r.status_code, r.text[:200] if r.status_code != 200 else "")
d2 = ed.get(f"/api/media/{mid}/plan").json()
pm = next((t for t in d2["plan"]["tracks"] if t["id"] == "M-audit1"), None)
out["persisted_manual"] = pm
out["persisted_unmasked"] = [t["state"] for t in d2["plan"]["tracks"] if unm and t["id"] == unm["id"]]
(AUD / "plan_mp4_after_edit.json").write_text(json.dumps(d2, ensure_ascii=False, indent=1))
r = ed.post(f"/api/media/{mid}/approve", json={}, headers=H)
out["approve_no_confirm"] = (r.status_code, r.text[:200])
if r.status_code == 409:
    r = ed.post(f"/api/media/{mid}/approve", json={"confirm_unresolved": True}, headers=H)
out["approve_mp4"] = (r.status_code, r.json().get("status"))
r = ed.post(f"/api/media/{mid}/approve", json={"confirm_unresolved": True}, headers=H)
out["approve_twice"] = (r.status_code, r.text[:100])

# ---------------- MOV: bez zmian
mov = ids["clip.mov"]
r = ed.post(f"/api/media/{mov}/approve", json={"confirm_unresolved": True}, headers=H)
out["approve_mov"] = (r.status_code, r.json().get("status"))

# ---------------- MP3: wyciszenie zakresu 2.0-2.5
mp3 = ids["audio_tags.mp3"]
d = ed.get(f"/api/media/{mp3}/plan").json()
(AUD / "plan_mp3_before.json").write_text(json.dumps(d, ensure_ascii=False, indent=1))
p3 = copy.deepcopy(d["plan"])
p3["mute"].append({"w": None, "start": 2.0, "end": 2.5, "text": "", "category": "ręczne", "state": "muted", "source": "manual"})
r = put(mp3, p3, d["plan_version"])
out["put_mp3"] = r.status_code
out["mp3_auto_mutes"] = [(m["start"], m["end"], m["text"]) for m in d["plan"]["mute"]]
r = ed.post(f"/api/media/{mp3}/approve", json={"confirm_unresolved": True}, headers=H)
out["approve_mp3"] = (r.status_code, r.json().get("status"))

t0, seen = time.time(), []
while time.time() - t0 < 1500:
    j = ed.get(f"/api/jobs/{jid}").json()
    snap = (j["status"], tuple((m["name"][:5], m["status"]) for m in j["files"]))
    if not seen or seen[-1] != snap:
        print(f"{time.time() - t0:6.0f}s", snap, [(m["stage"], m["progress"], m["eta_s"]) for m in j["files"]], flush=True)
        seen.append(snap)
    if all(m["status"] in ("gotowe", "błąd") for m in j["files"]):
        break
    time.sleep(3)
out["render_time_s"] = time.time() - t0
out["job_final"] = j
for m in j["files"]:
    dst = AUD / f"out_{m['name']}"
    with ed.stream("GET", f"/api/media/{m['id']}/download") as r:
        out.setdefault("download", []).append((m["name"], r.status_code, r.headers.get("content-disposition")))
        with open(dst, "wb") as fh:
            for b in r.iter_bytes():
                fh.write(b)
r = ed.get(f"/api/jobs/{jid}/download.zip")
(AUD / "out_all.zip").write_bytes(r.content)
out["zip"] = (r.status_code, len(r.content))
for m in j["files"]:
    out.setdefault("final_plans", {})[m["name"]] = ed.get(f"/api/media/{m['id']}/plan").json()["plan"]
out["stats_files"] = ed.get("/api/stats/files").json()[:6]
out["stats_global"] = ed.get("/api/stats/global").json()
st["phase2"] = out
(AUD / "state.json").write_text(json.dumps(st, ensure_ascii=False))
print(json.dumps({k: v for k, v in out.items() if k not in ("final_plans", "job_final", "persisted_manual")}, ensure_ascii=False, indent=1)[:6000])
