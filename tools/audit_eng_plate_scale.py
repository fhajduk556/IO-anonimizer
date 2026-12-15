"""Audit (GPU, jeden model): wynik detektora tablic w funkcji rozmiaru tablicy na wejściu modelu.

Tablica z audit_eng_plate_real.car(pw) w kadrze 720p; wycinek wokół tablicy skalowany tak, by tablica miała
na wejściu modelu (640) zadaną szerokość. Pokazuje, czy problemem jest skala, czy wygląd tablicy.
"""
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.argv = sys.argv[:1]
from tools.audit_eng_plate_real import car  # noqa: E402
from app.engine.vision import plate_detector  # noqa: E402

pd = plate_detector()
print("backend", pd.backend, "input", pd.size)
for pw in (40, 60, 100):
    img, (gx, gy, gw, gh) = car(pw)
    row = []
    for target in (40, 60, 90, 120, 180, 260):
        s = target / pw
        side = int(640 / s)
        cx, cy = gx + gw // 2, gy + gh // 2
        x0, y0 = max(cx - side // 2, 0), max(cy - side // 2, 0)
        crop = img[y0:y0 + side, x0:x0 + side]
        res = pd._run(crop)
        best = max((sc for (b, sc) in res if abs(b[0] + x0 - gx) < gw and abs(b[1] + y0 - gy) < 3 * gh), default=0.0)
        row.append(f"{target}px:{best:.3f}")
    print(f"plate {pw:3d}px in 720p ->", " ".join(row))
