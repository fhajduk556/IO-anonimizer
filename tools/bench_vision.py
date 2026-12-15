"""Szybki test detektorów obrazu: python tools/bench_vision.py [plik_wideo] [sekunda]."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402

from app.engine import gpu  # noqa: E402
from app.engine.vision import face_detector, plate_detector, text_detector  # noqa: E402

gpu.setup_cuda_dlls()
src = sys.argv[1] if len(sys.argv) > 1 else "testdata/test720.mp4"
sec = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
cap = cv2.VideoCapture(src)
cap.set(cv2.CAP_PROP_POS_MSEC, sec * 1000)
ok, frame = cap.read()
assert ok, "nie można odczytać klatki"
for name, det in (("twarze", face_detector()), ("tablice", plate_detector()), ("tekst", text_detector())):
    det.detect(frame)  # rozgrzewka
    t = time.perf_counter()
    n = 10
    for _ in range(n):
        res = det.detect(frame)
    ms = (time.perf_counter() - t) / n * 1000
    print(f"{name:8s} backend={getattr(det, 'backend', '?'):24s} {ms:6.1f} ms  wykryto={len(res)}")
    for d in res[:6]:
        print("          ", [round(v) for v in d.box], round(d.score, 2))
    color = {"twarze": (0, 0, 255), "tablice": (0, 255, 0), "tekst": (255, 0, 0)}[name]
    for d in res:
        x, y, w, h = map(int, d.box)
        cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
cv2.imwrite("testdata/bench_vision.jpg", frame)
print("zapisano testdata/bench_vision.jpg")
