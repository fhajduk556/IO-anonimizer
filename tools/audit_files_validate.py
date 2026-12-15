"""Audyt WF-09..WF-11, WF-16: walidacja, wznawianie przesyłania, limity, blokada startu, odmowa pobrania.
Zadania testowe nie są uruchamiane (brak analizy) i są usuwane na końcu."""
from audit_files_common import AUD, H, ROOT, client, upload, wait_validated

ed = client("redaktor")
adm = client("admin")
res = []


def rec(name, cond, info=""):
    res.append((name, "OK" if cond else "FAIL", info))


jid = ed.post("/api/jobs", headers=H).json()["id"]
# rozszerzenie MKV
r = ed.post(f"/api/jobs/{jid}/files", json={"name": "film.mkv", "size": 1000}, headers=H)
rec("add .mkv -> 400", r.status_code == 400, f"{r.status_code} {r.json().get('detail')}")
r = ed.post(f"/api/jobs/{jid}/files", json={"name": "duzy.mp4", "size": 20 * 1024 ** 3 + 1}, headers=H)
rec("add >20GiB -> 400", r.status_code == 400, f"{r.status_code} {r.json().get('detail')}")
r = ed.post(f"/api/jobs/{jid}/files", json={"name": "rowno20GiB.mp4", "size": 20 * 1024 ** 3}, headers=H)
rec("add ==20GiB (spec: <21474836480) -> 400", r.status_code == 400, f"{r.status_code}")
pending_id = r.json().get("id")

for fname in ["small640.mp4", "fake.mp4", "mpeg4.mp4", "big4096.mp4", "long31.mp4", "mkv_as.mp4", "hevc.mp4",
              "mp4_as.mp3"]:
    upload(ed, jid, AUD / fname)

# wznawianie: test720 (8.8 MB) w dwóch fragmentach z symulowanym przerwaniem
src = ROOT / "testdata" / "test720.mp4"
data = src.read_bytes()
f = ed.post(f"/api/jobs/{jid}/files", json={"name": "wznow.mp4", "size": len(data)}, headers=H).json()
mid, ch = f["id"], f["chunk_size"]
r = ed.put(f"/api/media/{mid}/upload", params={"offset": 0}, content=data[:ch], headers={**H, "Content-Type": "application/octet-stream"})
rec("chunk1 accepted", r.status_code == 200, r.text[:100])
r = ed.put(f"/api/media/{mid}/upload", params={"offset": 0}, content=data[:ch], headers={**H, "Content-Type": "application/octet-stream"})
rec("repeat chunk at stale offset -> 409 + received_bytes", r.status_code == 409 and r.json()["detail"].get("received_bytes") == ch, r.text[:150])
st = ed.get(f"/api/media/{mid}/upload").json()
rec("GET upload status after interruption", st["received_bytes"] == ch and st["status"] == "przesyłanie", str(st))
r = ed.put(f"/api/media/{mid}/upload", params={"offset": ch}, content=data[ch:ch + 1000], headers={**H, "Content-Type": "application/octet-stream"})
rec("non-final chunk not multiple of 1MiB -> 400", r.status_code == 400, f"{r.status_code}")
r = ed.put(f"/api/media/{mid}/upload", params={"offset": ch}, content=data[ch:], headers={**H, "Content-Type": "application/octet-stream"})
rec("resume final chunk", r.status_code == 200 and r.json()["status"] == "walidacja", r.text[:100])

j = wait_validated(ed, jid, 60)
for m in j["files"]:
    res.append((f"file {m['name']}", m["status"], (m.get("error") or "") + f" frames={m.get('frames')} {m.get('width')}x{m.get('height')}"))

# limit 10 plików (liczone bez odrzuconych)
n_ok = 0
for i in range(12):
    r = ed.post(f"/api/jobs/{jid}/files", json={"name": f"x{i}.mp4", "size": 100}, headers=H)
    if r.status_code != 200:
        rec("11th non-rejected file -> 400", True, f"accepted {n_ok} more; {r.json().get('detail')}")
        break
    n_ok += 1
active = [m for m in ed.get(f"/api/jobs/{jid}").json()["files"] if m["status"] != "odrzucony"]
rec("max 10 active files", len(active) == 10, f"active={len(active)}")

# brak możliwości usunięcia pliku z zadania -> start zablokowany przez porzucony wpis
r = ed.post(f"/api/jobs/{jid}/start", json={"config": {"face": True}}, headers=H)
rec("start with abandoned 'przesyłanie' entry blocked (no API to remove file)", r.status_code == 400, f"{r.status_code} {r.json().get('detail')}")
for meth in ("DELETE",):
    r = ed.request(meth, f"/api/media/{pending_id}", headers=H)
    rec("DELETE /api/media/{id} exists", r.status_code < 400, f"{r.status_code}")

# pobranie przed zatwierdzeniem
hevc = next(m for m in j["files"] if m["name"] == "hevc.mp4")
r = ed.get(f"/api/media/{hevc['id']}/download")
rec("download before approval -> 403", r.status_code == 403, f"{r.status_code} {r.text[:120]}")
r = ed.get(f"/api/media/{hevc['id']}/download", headers={"Range": "bytes=0-100"})
rec("download w/ Range before approval -> 403", r.status_code == 403, f"{r.status_code}")
r = ed.get(f"/api/jobs/{jid}/download.zip")
rec("zip before approval -> 403", r.status_code == 403, f"{r.status_code} {r.text[:120]}")
r = adm.get(f"/api/media/{hevc['id']}/download")
rec("admin direct download -> 403", r.status_code in (401, 403, 404), f"{r.status_code}")
r = ed.get(f"/api/media/{hevc['id']}/proxy")
rec("proxy before analysis -> 409", r.status_code == 409, f"{r.status_code}")
r = ed.get(f"/api/media/{hevc['id']}/download", headers={"X-Requested-With": ""}, cookies={})
r2 = __import__("httpx").get(f"https://localhost:8443/api/media/{hevc['id']}/download", verify=False)
rec("anonymous direct URL -> 401/403", r2.status_code in (401, 403), f"{r2.status_code}")
ed.delete(f"/api/jobs/{jid}", headers=H)

# konfiguracja: brak pól / MP3 bez VOICE
j2 = ed.post("/api/jobs", headers=H).json()["id"]
upload(ed, j2, AUD / "audio_tags.mp3")
upload(ed, j2, AUD / "hevc.mp4")
wait_validated(ed, j2, 60)
r = ed.post(f"/api/jobs/{j2}/start", json={"config": {"face": False, "txt": {}, "voice": {}}}, headers=H)
rec("start with nothing selected -> 400", r.status_code == 400, f"{r.status_code} {r.json().get('detail')}")
ed.delete(f"/api/jobs/{j2}", headers=H)
j3 = ed.post("/api/jobs", headers=H).json()["id"]
upload(ed, j3, AUD / "audio_tags.mp3")
jj = wait_validated(ed, j3, 60)
rec("mp3 with ID3+cover accepted", jj["files"][0]["status"] == "przesłane", str(jj["files"][0].get("error")))
r = ed.post(f"/api/jobs/{j3}/start", json={"config": {"face": True, "txt": {"plates": True}, "voice": {}}}, headers=H)
rec("mp3-only job with FACE/TXT only -> 400", r.status_code == 400, f"{r.status_code} {r.json().get('detail')}")
r = ed.post(f"/api/jobs/{j3}/start", json={"config": {"face": True}, "reporter_id": "nie-istnieje"}, headers=H)
rec("bad body types -> not 500", r.status_code != 500, f"{r.status_code}")
r = ed.post(f"/api/jobs/{j3}/start", json={"config": {"face": True, "txt": "x"}}, headers=H)
rec("config.txt as string -> not 500", r.status_code != 500, f"{r.status_code} {r.text[:120]}")
ed.delete(f"/api/jobs/{j3}", headers=H)

for name, status, info in res:
    print(f"{status:12} {name:70} {info}")
