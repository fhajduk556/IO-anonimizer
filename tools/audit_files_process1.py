"""Faza 1: zadanie z MP4 (metadane + dodatkowe strumienie), MOV (PCM) i MP3 (ID3 + okładka) -> analiza."""
import json
import time

from audit_files_common import AUD, H, client, upload, wait_validated

ed = client("redaktor")
jid = ed.post("/api/jobs", headers=H).json()["id"]
ids = {}
for fname in ("clip_meta.mp4", "clip.mov", "audio_tags.mp3"):
    ids[fname] = upload(ed, jid, AUD / fname)["id"]
j = wait_validated(ed, jid)
print("job status after upload:", j["status"], [(m["name"], m["status"], m["frames"], m["fps"]) for m in j["files"]])
cfg = {"face": True, "txt": {"plates": True, "other": True}, "voice": {"mute_pii": True, "modify": True}}
r = ed.post(f"/api/jobs/{jid}/start", json={"config": cfg, "reporter_id": None}, headers=H)
print("start:", r.status_code, r.json()["status"])
state = {"job": jid, "ids": ids, "t_start": time.time()}
(AUD / "state.json").write_text(json.dumps(state))
seen, t0 = [], time.time()
while time.time() - t0 < 1800:
    j = ed.get(f"/api/jobs/{jid}").json()
    snap = (j["status"],) + tuple((m["name"][:5], m["status"], m["stage"], round(m["progress"]), m["eta_s"]) for m in j["files"])
    if not seen or snap[:1] + tuple(x[:3] for x in snap[1:]) != seen[-1][:1] + tuple(x[:3] for x in seen[-1][1:]):
        print(f"{time.time() - t0:6.0f}s", snap, flush=True)
    seen.append(snap)
    if all(m["status"] in ("do przeglądu", "błąd") for m in j["files"]):
        break
    time.sleep(3)
state["job_after"] = j
(AUD / "state.json").write_text(json.dumps(state))
print("final:", j["status"], "expires_at-now=", round(j["expires_at"] - time.time()) if j["expires_at"] else None)
for m in j["files"]:
    print(m["name"], m["status"], m.get("error"))
