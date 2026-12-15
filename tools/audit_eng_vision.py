"""Audit scratch: detector sensitivity for WF-18 (face size/occlusion), WF-19 (EU plate width), WF-20 (text height)."""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "testdata" / "audit_eng"
OUT.mkdir(parents=True, exist_ok=True)

from app.engine.vision import face_detector, plate_detector, text_detector  # noqa: E402
from app.config import DEFAULT_TUNABLES as TUN  # noqa: E402


def bg(w=1280, h=720, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 110, np.uint8)
    img += rng.integers(0, 25, img.shape, dtype=np.uint8)
    return cv2.GaussianBlur(img, (5, 5), 0)


def cover(box, dets):
    """Fraction of GT box covered by union of detections (each expanded by margin)."""
    x, y, w, h = box
    m = np.zeros((720 * 2, 1280 * 2), np.uint8)
    for d in dets:
        dx, dy, dw, dh = d
        m[int(max(dy, 0)):int(dy + dh + 1), int(max(dx, 0)):int(dx + dw + 1)] = 1
    return float(m[y:y + h, x:x + w].mean())


# ------------------------------------------------------------- faces
fd = face_detector()
print("face backend", fd.backend, "fixed", fd.fixed, "graph", bool(fd.graph), "floor", fd.floor)
lena = cv2.imread(str(ROOT / "testdata" / "lena.jpg"))
d0 = max(fd.detect(lena), key=lambda d: d.score)
fx, fy, fw, fh = [int(v) for v in d0.box]
print("lena face box", (fx, fy, fw, fh), "score", round(d0.score, 3))
# crop with context (2x face) so the detector sees head + shoulders
cx, cy = fx + fw // 2, fy + fh // 2
r = int(max(fw, fh) * 1.2)
crop = lena[max(cy - r, 0):cy + r, max(cx - r, 0):cx + r]
face_frac = fh / crop.shape[0]
print("\nWF-18 face height sweep (score >= 0.5 -> mask, 0.25..0.5 -> mask+review)")
for target_h in (20, 24, 28, 32, 40, 64, 120):
    scale = target_h / (face_frac * crop.shape[0])
    c = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    for variant in ("full", "eyes_bar", "lower_half", "half_side"):
        img = bg()
        x0, y0 = 600, 300
        im = c.copy()
        ch, cw = im.shape[:2]
        fh_s = int(fh * scale)
        top = (ch - fh_s) // 2
        if variant == "eyes_bar":
            im[top + int(fh_s * 0.25): top + int(fh_s * 0.5), :] = 0
        elif variant == "lower_half":
            im[top + int(fh_s * 0.5): top + fh_s, :] = (200, 200, 200)
        elif variant == "half_side":
            im[:, cw // 2:] = (60, 60, 60)
        img[y0:y0 + ch, x0:x0 + cw] = im
        dets = fd.detect(img)
        gt = (x0 + (cw - int(fw * scale)) // 2, y0 + top, int(fw * scale), fh_s)
        best = max((d for d in dets), key=lambda d: cover(gt, [d.box]), default=None)
        if best is None:
            print(f"  h={target_h:3d} {variant:10s}: NOT DETECTED")
            continue
        bx = best.box
        # coverage after renderer margin (20% each side)
        m = TUN["margin_face"]
        exp = (bx[0] - bx[2] * m, bx[1] - bx[3] * m, bx[2] * (1 + 2 * m), bx[3] * (1 + 2 * m))
        print(f"  h={target_h:3d} {variant:10s}: score={best.score:.2f} cov_raw={cover(gt, [bx]):.2f} "
              f"cov_masked={cover(gt, [exp]):.2f}")

# 1080p frame path (multi-scale / tiles)
img = cv2.resize(bg(), (1920, 1080))
s = 32 / (face_frac * crop.shape[0])
c = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
img[500:500 + c.shape[0], 900:900 + c.shape[1]] = c
dets = fd.detect(img)
print("1080p 32px face:", [(round(d.score, 2), [int(v) for v in d.box]) for d in dets if d.score > 0.2])

# ------------------------------------------------------------- plates


def eu_plate(text="KR 12345", w=520, h=114):
    p = np.full((h, w, 3), 255, np.uint8)
    cv2.rectangle(p, (0, 0), (w - 1, h - 1), (0, 0, 0), 4)
    band = int(w * 0.085)
    p[:, :band] = (153, 51, 0)  # BGR EU blue
    cv2.putText(p, "PL", (int(band * 0.15), int(h * 0.88)), cv2.FONT_HERSHEY_SIMPLEX, h / 120, (255, 255, 255), 2)
    cv2.putText(p, text, (band + 14, int(h * 0.80)), cv2.FONT_HERSHEY_DUPLEX, h / 38, (0, 0, 0), max(2, h // 18))
    return p


def car_scene(pw, seed=1):
    img = bg(seed=seed)
    # crude car rear: dark body, lights, bumper
    cx, cy = 640, 420
    bw = int(pw * 4.0)
    bh = int(pw * 1.6)
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 2), (cx + bw // 2, cy + bh // 2), (40, 40, 140), -1)
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 2), (cx - bw // 2 + bw // 6, cy - bh // 4), (0, 0, 230), -1)
    cv2.rectangle(img, (cx + bw // 2 - bw // 6, cy - bh // 2), (cx + bw // 2, cy - bh // 4), (0, 0, 230), -1)
    plate = cv2.resize(eu_plate(), (pw, max(int(pw / 4.56), 8)), interpolation=cv2.INTER_AREA)
    ph = plate.shape[0]
    x0, y0 = cx - pw // 2, cy
    img[y0:y0 + ph, x0:x0 + pw] = plate
    return img, (x0, y0, pw, ph)


pd = plate_detector()
print("\nWF-19 plate width sweep; backend", pd.backend, "input", pd.size,
      "| tracker thresholds: mask>=", TUN["plate_conf_mask"], "review>=", TUN["plate_conf_review"])
all_scores = []
for pw in (30, 40, 50, 60, 80, 120, 200, 300):
    img, gt = car_scene(pw)
    raw = pd._run(img)
    all_scores += [s for _, s in raw]
    dets = pd.detect(img)
    best = max(dets, key=lambda d: cover(gt, [d.box]), default=None)
    if pw == 60:
        cv2.imwrite(str(OUT / "plate_scene_60.jpg"), img)
    if best is None or cover(gt, [best.box]) == 0:
        print(f"  w={pw:3d}px: NOT DETECTED (raw outputs: {[round(s, 3) for _, s in raw][:5]})")
    else:
        print(f"  w={pw:3d}px: score={best.score:.3f} cov={cover(gt, [best.box]):.2f} "
              f"{'MASK' if best.score >= 0.5 else 'MASK+REVIEW' if best.score >= 0.25 else 'DROPPED by tracker'}")
# plain white box like the one in test720 ("WA 12345" without EU band)
img = bg()
cv2.rectangle(img, (420, 420), (680, 475), (255, 255, 255), -1)
cv2.putText(img, "WA 12345", (440, 462), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 0), 2)
print("  plain white 'WA 12345' box (as in test720):", [round(s, 3) for _, s in pd._run(img)])
noise = np.random.default_rng(5).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
raw_noise = pd._run(noise)
print("  raw outputs on noise:", len(raw_noise), "min score over all runs:",
      round(min(all_scores + [s for _, s in raw_noise]), 3) if (all_scores or raw_noise) else None)
o = pd.sess.get_outputs()[0]
print("  plate model output", o.name, o.shape)

# ------------------------------------------------------------- text
td = text_detector()
print("\nWF-20 text cap-height sweep; backend", td.backend, "| mask>=", TUN["text_conf_mask"])
for cap in (8, 10, 12, 14, 16, 24, 40):
    img = bg()
    txt = "Jan Kowalski ul. Dluga 14 tel 600 123 456"
    fs = cv2.getFontScaleFromHeight(cv2.FONT_HERSHEY_SIMPLEX, cap, 1)
    (tw, th), base = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)
    x0, y0 = 60, 400
    cv2.putText(img, txt, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, fs, (20, 20, 20), max(1, cap // 10), cv2.LINE_AA)
    gt = (x0, y0 - th, tw, th + base)
    dets = td.detect(img)
    m = TUN["margin_text"]
    exp = [(d.box[0] - d.box[2] * m, d.box[1] - d.box[3] * m, d.box[2] * (1 + 2 * m), d.box[3] * (1 + 2 * m))
           for d in dets if d.score >= TUN["text_conf_review"]]
    print(f"  cap={cap:2d}px: dets={len(dets)} scores={[round(d.score, 2) for d in dets][:6]} "
          f"cov_masked={cover(gt, exp):.2f}")
