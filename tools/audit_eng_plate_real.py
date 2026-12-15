"""Audit scratch: more realistic EU plate (TrueType font, EU band with 'PL', rounded border) on a car-like photo."""
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.engine.vision import plate_detector  # noqa: E402

OUT = ROOT / "testdata" / "audit_eng"


def plate(text="WE 4K217", w=520, h=114):
    im = Image.new("RGB", (w, h), (250, 250, 250))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=10, outline=(0, 0, 0), width=5)
    band = 46
    d.rounded_rectangle([4, 4, band, h - 5], radius=6, fill=(0, 51, 153))
    for k in range(12):  # EU stars ring
        a = 2 * np.pi * k / 12
        cx, cy = band / 2 + 4 + 12 * np.cos(a), 34 + 12 * np.sin(a)
        d.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=(255, 204, 0))
    f_small = ImageFont.truetype("arialbd.ttf", 26)
    d.text((band / 2 + 4, 88), "PL", font=f_small, fill=(255, 255, 255), anchor="mm")
    try:
        font = ImageFont.truetype("bahnschrift.ttf", 92)
    except OSError:
        font = ImageFont.truetype("arialbd.ttf", 84)
    d.text(((w + band) / 2, h / 2 + 2), text, font=font, fill=(10, 10, 10), anchor="mm")
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)


def car(pw):
    img = np.full((720, 1280, 3), 150, np.uint8)
    img[400:] = (70, 75, 80)  # road
    cx, cy = 640, 380
    bw, bh = int(pw * 3.6), int(pw * 2.2)
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 2), (cx + bw // 2, cy + bh // 2), (35, 35, 35), -1)  # body
    cv2.rectangle(img, (cx - bw // 2 + bw // 10, cy - bh // 2 - bh // 3), (cx + bw // 2 - bw // 10, cy - bh // 2),
                  (90, 70, 60), -1)  # rear window
    cv2.rectangle(img, (cx - bw // 2, cy - bh // 4), (cx - bw // 2 + bw // 7, cy), (20, 20, 200), -1)
    cv2.rectangle(img, (cx + bw // 2 - bw // 7, cy - bh // 4), (cx + bw // 2, cy), (20, 20, 200), -1)
    cv2.rectangle(img, (cx - bw // 2 - 5, cy + bh // 4), (cx + bw // 2 + 5, cy + bh // 2), (55, 55, 55), -1)
    p = cv2.resize(plate(), (pw, int(pw / 4.56)), interpolation=cv2.INTER_AREA)
    ph = p.shape[0]
    img[cy:cy + ph, cx - pw // 2:cx + pw // 2 + (pw % 2)] = p
    img = cv2.GaussianBlur(img, (3, 3), 0)
    return img, (cx - pw // 2, cy, pw, ph)


pd = plate_detector()
for pw in (40, 50, 60, 80, 100, 150, 250):
    img, gt = car(pw)
    if pw == 100:
        cv2.imwrite(str(OUT / "plate_real_100.jpg"), img)
    res = pd._run(img)
    hit = [(round(s, 3), [int(v) for v in b]) for b, s in res]
    print(f"w={pw:3d} gt={gt} -> {hit}")
