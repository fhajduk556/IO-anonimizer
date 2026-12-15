"""Audit scratch (CPU only): analyze_video with mocked detectors/reader -> plan -> box_at coverage.

Scenarios:
  A) object appears on a non-detection frame -> is it masked from its first visible frame? (WF-21)
  B) 25 fps vs 29.97 fps: 1 s hold after last detection and 1 s detection gap (WF-21, tunable hold_s)
  C) reporter leaves, stranger appears at the same spot within the hold window -> same track -> unmasked? (WF-24)
  D) single low-confidence detection (0.25..0.5) -> dropped instead of mask+review (rule 7.9)
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import DEFAULT_TUNABLES, settings  # noqa: E402
from app.engine import analysis  # noqa: E402
from app.engine.plan import box_at  # noqa: E402
from app.engine.tracking import Detection  # noqa: E402

TUN = dict(DEFAULT_TUNABLES)
REP = np.zeros(128, np.float32); REP[0] = 1
STR = np.zeros(128, np.float32); STR[1] = 1


class Reader:
    def __init__(self, n):
        self.n = n

    def __iter__(self):
        for i in range(self.n):
            f = np.zeros((4, 4, 3), np.uint8)
            f[0, 0, 0] = i % 256
            f[0, 0, 1] = i // 256
            yield f

    def close(self):
        pass


def frame_idx(f):
    return int(f[0, 0, 0]) + 256 * int(f[0, 0, 1])


def run(n, fps, script, embed_fn=None, typ="face"):
    """script(i) -> list of (box, score) visible on frame i (detector output when it runs)."""
    class Det:
        def detect(self, f):
            i = frame_idx(f)
            return [Detection(b, s, raw=np.zeros(15, np.float32) + i) for b, s in script(i)]

    class Emb:
        def embed(self, f, raw):
            return embed_fn(int(raw[0]))

    analysis.FrameReader = lambda p, w, h: Reader(n)
    analysis._prefetch = lambda r, size=6: iter(r)
    analysis.face_detector = lambda: Det()
    analysis.plate_detector = lambda: Det()
    analysis.text_detector = lambda: Det()
    analysis.face_embedder = lambda: Emb()
    info = SimpleNamespace(width=1280, height=720, fps=fps, frames=n, duration_s=n / fps)
    cfg = {"face": typ == "face", "txt": {"plates": typ == "plate", "other": typ == "text"}}
    embs = [REP] if embed_fn else []
    tracks, _ = analysis.analyze_video(Path("x"), info, cfg, TUN, embs, lambda *a: None, settings)
    return tracks


def covered(tracks, i, fps, states=("masked",)):
    t = i / fps
    return any(tr["state"] in states and box_at(tr, t, TUN["hold_s"]) is not None for tr in tracks)


print("settings: face_every", settings.face_every, "plate_every", settings.plate_every,
      "text_every", settings.text_every, "hold_s", TUN["hold_s"])

# A) object visible from frame 7 (odd) to 60
for typ, every in (("face", settings.face_every), ("text", settings.text_every)):
    tr = run(80, 25.0, lambda i: [((100 + 2 * i, 100, 60, 60), 0.9)] if 7 <= i <= 60 else [], typ=typ)
    miss = [i for i in range(7, 61) if not covered(tr, i, 25.0)]
    print(f"A) {typ} (every {every}) first visible frame 7 -> unmasked visible frames: {miss}")

# B) hold / gap at different fps
for fps in (25.0, 29.97, 50.0, 59.94):
    hold = int(round(TUN["hold_s"] * fps))
    last = 40
    tr = run(200, fps, lambda i: [((300, 300, 60, 60), 0.9)] if i <= last else [])
    held = [i for i in range(last + 1, last + hold + 1) if covered(tr, i, fps)]
    # detection gap just under 1 s: visible all the time, detector misses frames (last+1 .. last+gap-1)
    gap = hold - (hold % 2)  # even, so detections land on detection frames
    tr2 = run(200, fps, lambda i: [((300, 300, 60, 60), 0.9)] if (i <= 40 or i >= 40 + gap) else [])
    gap_miss = [i for i in range(40, 40 + gap) if not covered(tr2, i, fps)]
    print(f"B) fps={fps:6.2f}: hold={hold} frames; held after last det: {len(held)}/{hold}; "
          f"gap of {gap} frames ({gap / fps:.3f} s) -> unmasked frames inside gap: {len(gap_miss)}")

# C) reporter at (500,200) frames 0..199, stranger appears at (520,205) from frame 210 (0.4 s later)
def script_c(i):
    if i < 200:
        return [((500, 200, 100, 120), 0.95)]
    if i >= 210:
        return [((520, 205, 100, 120), 0.95)]
    return []


tr = run(500, 25.0, script_c, embed_fn=lambda i: REP if i < 200 else STR)
for t in tr:
    k = t["keyframes"]
    print(f"C) track {t['id']} state={t['state']} sim={t.get('reporter_sim')} t={k[0]['t']:.2f}-{k[-1]['t']:.2f}")
stranger_unmasked = [i for i in range(210, 500) if not covered(tr, i, 25.0)]
print(f"C) stranger frames (210..499) unmasked: {len(stranger_unmasked)}/290")

# D) a face visible for 3 frames with score 0.4 (review band)
tr = run(50, 25.0, lambda i: [((300, 300, 60, 60), 0.4)] if 10 <= i <= 12 else [])
print(f"D) single low-conf (0.4) detection -> tracks in plan: {len(tr)} (expected 1, masked + review)")
