"""Faza 3: weryfikacja plików wynikowych (WF-14, WF-15, WF-28, WF-34..WF-37) – ffprobe, piksele, dźwięk."""
import json
import subprocess
import zipfile

import numpy as np

from audit_files_common import AUD, ROOT

FF = str(ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe")
FP = str(ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe")
raw_state = (AUD / "state.json").read_bytes()
try:
    st = json.loads(raw_state.decode("utf-8"))
except UnicodeDecodeError:
    st = json.loads(raw_state.decode("cp1250"))
p2 = st["phase2"]


def probe(path):
    r = subprocess.run([FP, "-v", "error", "-count_frames", "-print_format", "json", "-show_format", "-show_streams",
                        "-show_chapters", str(path)], capture_output=True)
    return json.loads(r.stdout)


def summary(path):
    d = probe(path)
    f = d["format"]
    ss = [{k: s.get(k) for k in ("index", "codec_type", "codec_name", "width", "height", "nb_read_frames",
                                 "sample_rate", "channels", "bit_rate", "r_frame_rate")}
          | {"attached_pic": s.get("disposition", {}).get("attached_pic"), "tags": s.get("tags")} for s in d["streams"]]
    return {"format": f.get("format_name"), "brand": f.get("tags", {}).get("major_brand"), "format_tags": f.get("tags"),
            "bit_rate": f.get("bit_rate"), "duration": f.get("duration"), "streams": ss, "chapters": len(d.get("chapters", []))}


def frame(path, n, w=1280, h=720):
    r = subprocess.run([FF, "-v", "error", "-i", str(path), "-map", "0:v:0", "-vf", f"select=eq(n\\,{n})", "-fps_mode", "passthrough",
                        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(h, w, 3)


def region(img, box, shrink=3):
    x, y, bw, bh = [int(round(v)) for v in box]
    x1, y1 = max(x + shrink, 0), max(y + shrink, 0)
    x2, y2 = min(x + bw - shrink, img.shape[1]), min(y + bh - shrink, img.shape[0])
    return img[y1:y2, x1:x2]


def black(reg):
    return float((reg.max(axis=2) < 20).mean()) if reg.size else None


def audio(path, sr=48000):
    r = subprocess.run([FF, "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    return np.frombuffer(r.stdout, np.float32), sr


def tone(a, sr, s, e):
    seg = a[int(s * sr):int(e * sr)]
    if len(seg) < 64:
        return None
    sp = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    fr = np.fft.rfftfreq(len(seg), 1 / sr)
    peak = fr[sp.argmax()]
    ratio = sp[(fr > 950) & (fr < 1050)].sum() / max(sp.sum(), 1e-12)
    rms = 20 * np.log10(np.sqrt((seg ** 2).mean()) + 1e-12)
    return {"peak_hz": round(float(peak)), "ratio_1k": round(float(ratio), 3), "rms_dbfs": round(float(rms), 1)}


rep = {}
pairs = {"clip_meta.mp4": "out_clip_meta.mp4", "clip.mov": "out_clip.mov", "audio_tags.mp3": "out_audio_tags.mp3"}
for src, dst in pairs.items():
    a, b = summary(AUD / src), summary(AUD / dst)
    rep[src] = {"in": a, "out": b}
    raw = (AUD / dst).read_bytes()
    rep[src]["strings"] = {s: (s.encode() in raw) for s in ("Kowalski", "iPhone", "Apple", "52.2297", "50.0614", "Canon",
                                                           "Tajny", "Mikrofon", "Lavf", "Lavc", "LAME", "ID3", "Xing",
                                                           "Nagrania", "JFIF")}
    rep[src]["head"] = raw[:12].hex()

# --- piksele MP4
mp4_in, mp4_out = AUD / "clip_meta.mp4", AUD / "out_clip_meta.mp4"
fps = 25.0
ed = p2["edits"]
pix = {}
man = ed["manual"]
checks = [("manual t=0.8 boxA (before start)", 0.8, [40, 40, 200, 150], False),
          ("manual t=1.0 boxA", 1.0, [40, 40, 200, 150], True),
          ("manual t=1.5 interp box", 1.5, [220, 40, 200, 150], True),
          ("manual t=2.0 boxB", 2.0, [400, 40, 200, 150], True),
          ("manual t=2.6 boxB (held)", 2.6, [400, 40, 200, 150], True),
          ("manual t=3.2 boxB (after end)", 3.2, [400, 40, 200, 150], False)]
for name, t, box, expect in checks:
    n = int(round(t * fps))
    fo, fi = frame(mp4_out, n), frame(mp4_in, n)
    pix[name] = {"frame": n, "black_out": black(region(fo, box)), "black_in": black(region(fi, box)), "expect_black": expect}
for key in ("unmasked", "masked_check"):
    if key in ed:
        e = ed[key]
        n = int(round(e["t"] * fps))
        fo, fi = frame(mp4_out, n), frame(mp4_in, n)
        ro, ri = region(fo, e["box"]), region(fi, e["box"])
        pix[key] = {"track": e["id"], "type": e["type"], "frame": n, "box": e["box"], "black_out": black(ro),
                    "black_in": black(ri), "mad": float(np.abs(ro.astype(int) - ri.astype(int)).mean())}
rep["pixels"] = pix

# --- dźwięk
aud = {}
a, sr = audio(mp4_out)
ai, _ = audio(mp4_in)
for key in ("word_muted", "range_muted"):
    if key in ed:
        s, e = ed[key]["start"], ed[key]["end"]
        aud[key] = {"range": (s, e), "core": tone(a, sr, s, e), "margin_before[s-0.09,s-0.01]": tone(a, sr, s - 0.09, s - 0.01),
                    "margin_after[e+0.01,e+0.09]": tone(a, sr, e + 0.01, e + 0.09),
                    "outside_before[s-0.25,s-0.13]": tone(a, sr, s - 0.25, s - 0.13),
                    "outside_after[e+0.13,e+0.25]": tone(a, sr, e + 0.13, e + 0.25),
                    "input_core": tone(ai, sr, s, e)}
if "word_unmuted" in ed:
    s, e = ed["word_unmuted"]["start"], ed["word_unmuted"]["end"]
    aud["word_unmuted"] = {"range": (s, e), "core": tone(a, sr, s, e)}
fp = p2["final_plans"]["clip_meta.mp4"]
aud["other_auto_mutes"] = [(m["start"], m["end"], m["state"], tone(a, sr, m["start"], m["end"])) for m in fp["mute"]
                           if m.get("source") == "auto"]
a3, _ = audio(AUD / "out_audio_tags.mp3")
aud["mp3_range_2.0_2.5"] = {"core": tone(a3, sr, 2.0, 2.5), "margin_before": tone(a3, sr, 1.91, 1.99),
                            "margin_after": tone(a3, sr, 2.51, 2.59), "outside": tone(a3, sr, 1.75, 1.87)}
fp3 = p2["final_plans"]["audio_tags.mp3"]
aud["mp3_auto_mutes"] = [(m["start"], m["end"], m["text"], m["state"], tone(a3, sr, m["start"], m["end"])) for m in fp3["mute"]]
rep["audio"] = aud
with zipfile.ZipFile(AUD / "out_all.zip") as z:
    rep["zip"] = [(i.filename, i.file_size) for i in z.infolist()]
rep["sizes"] = {k: (AUD / v).stat().st_size for k, v in pairs.items()}
(AUD / "verify.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
