"""Audit (GPU, lekko): pokrycie tablic przez PlateDetector.detect (kafelki + zapas z detektora tekstu).

python tools/audit_eng_plate_text.py [raw]   raw = dodatkowo surowe wyniki detektora tekstu w skali 1x/2x
"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
RAW = "raw" in sys.argv
sys.argv = sys.argv[:1]
from tools.audit_eng_plate_real import car  # noqa: E402
from app.config import DEFAULT_TUNABLES as TUN  # noqa: E402
from app.engine.vision import plate_detector, plate_like, text_detector  # noqa: E402

FB = lambda im: plate_like(text_detector().detect(im), im.shape[1], im.shape[0], 0.3)


def eu_plate(text="KR 12345", w=520, h=114):
    p = np.full((h, w, 3), 255, np.uint8)
    cv2.rectangle(p, (0, 0), (w - 1, h - 1), (0, 0, 0), 4)
    band = int(w * 0.085)
    p[:, :band] = (153, 51, 0)
    cv2.putText(p, "PL", (int(band * 0.15), int(h * 0.88)), cv2.FONT_HERSHEY_SIMPLEX, h / 120, (255, 255, 255), 2)
    cv2.putText(p, text, (band + 14, int(h * 0.80)), cv2.FONT_HERSHEY_DUPLEX, h / 38, (0, 0, 0), max(2, h // 18))
    return p


def car_scene(pw, seed=1):
    """Kopia z audit_eng_vision.py (tamten moduł uruchamia pełny przegląd przy imporcie)."""
    rng = np.random.default_rng(seed)
    img = np.full((720, 1280, 3), 110, np.uint8)
    img += rng.integers(0, 25, img.shape, dtype=np.uint8)
    img = cv2.GaussianBlur(img, (5, 5), 0)
    cx, cy = 640, 420
    bw, bh = int(pw * 4.0), int(pw * 1.6)
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 2), (cx + bw // 2, cy + bh // 2), (40, 40, 140), -1)
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 2), (cx - bw // 2 + bw // 6, cy - bh // 4), (0, 0, 230), -1)
    cv2.rectangle(img, (cx + bw // 2 - bw // 6, cy - bh // 2), (cx + bw // 2, cy - bh // 4), (0, 0, 230), -1)
    plate = cv2.resize(eu_plate(), (pw, max(int(pw / 4.56), 8)), interpolation=cv2.INTER_AREA)
    ph = plate.shape[0]
    x0, y0 = cx - pw // 2, cy
    img[y0:y0 + ph, x0:x0 + pw] = plate
    return img, (x0, y0, pw, ph)


def cov(gt, boxes):
    x, y, w, h = gt
    m = np.zeros((1440, 2560), np.uint8)
    for bx, by, bw, bh in boxes:
        m[int(max(by, 0)):int(by + bh + 1), int(max(bx, 0)):int(bx + bw + 1)] = 1
    return float(m[y:y + h, x:x + w].mean())


pd, td = plate_detector(), text_detector()
print("\nPlateDetector.detect (score >= plate_conf_review", TUN["plate_conf_review"], ")")
for name, fn in (("real", car), ("vision", car_scene)):
    for pw in (40, 50, 60, 80, 100, 150, 250):
        img, gt = fn(pw)
        t0 = time.perf_counter()
        dets = pd.detect(img, extra=FB(img), text=td.detect)
        ms = (time.perf_counter() - t0) * 1000
        m = TUN["margin_plate"]
        boxes = [(d.box[0] - d.box[2] * m, d.box[1] - d.box[3] * m, d.box[2] * (1 + 2 * m), d.box[3] * (1 + 2 * m))
                 for d in dets if d.score >= TUN["plate_conf_review"]]
        print(f"  {name:6s} w={pw:3d}: cov={cov(gt, boxes):.2f} dets={[(round(d.score, 2), [int(v) for v in d.box]) for d in dets][:4]} {ms:.0f} ms")
noise = np.random.default_rng(5).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
print("  noise:", [(round(d.score, 2), [int(v) for v in d.box]) for d in pd.detect(noise, extra=FB(noise), text=td.detect)][:6])
lena = cv2.resize(cv2.imread(str(ROOT / "testdata" / "messi5.jpg")), (1280, 720))
print("  messi5 (no plates):", [(round(d.score, 2), [int(v) for v in d.box]) for d in pd.detect(lena, extra=FB(lena), text=td.detect)][:6])

if RAW:
    for pw in (40, 60, 100):
        img, gt = car(pw)
        for s in (1, 2):
            big = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC) if s > 1 else img
            r = [(round(d.score, 2), [int(v / s) for v in d.box]) for d in td.detect(big)]
            print(f"  text x{s} w={pw}: {r[:5]}")
