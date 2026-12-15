"""Audit scratch (CPU): PII categories from spec 7.8, live window-boundary split, beep and voice-param checks."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import DEFAULT_TUNABLES as TUN  # noqa: E402
from app.engine import pii  # noqa: E402
from app.engine.voice import apply_beeps, apply_voice_plan, random_params, speaker_regions  # noqa: E402


def words(text, lang="pl", t0=0.0, dur=0.3):
    out = []
    for i, w in enumerate(text.split()):
        out.append({"start": t0 + i * dur, "end": t0 + (i + 1) * dur - 0.02, "text": w, "lang": lang})
    return out


CASES = [
    ("imie_nazwisko", "pl", "Rozmawiałem wczoraj z panem Nowakiem o budowie", ["Nowakiem"]),
    ("imie_nazwisko", "pl", "Wtedy przyszedł Marek Kowalski i powiedział", ["Marek", "Kowalski"]),
    ("adres", "pl", "Mieszkam przy ulicy Długa dwanaście w Krakowie", ["Długa", "dwanaście"]),
    ("adres", "pl", "Biuro jest na Floriańskiej 3 od wtorku", ["Floriańskiej", "3"]),
    ("telefon", "pl", "Proszę dzwonić sześćset dwanaście trzysta czterdzieści pięć sześćset siedemdziesiąt osiem dziękuję",
     ["sześćset", "dwanaście", "trzysta", "czterdzieści", "pięć", "siedemdziesiąt", "osiem"]),
    ("email", "pl", "pisz na jan kropka kowalski małpa serwer kropka pl dzięki", ["jan", "kropka", "kowalski", "małpa", "serwer", "pl"]),
    ("pesel_dokument", "pl", "mój PESEL to 44051401359 i tyle", ["44051401359"]),
    ("pesel_dokument", "pl", "dowód osobisty seria A B C numer 1 2 3 4 5 6", ["A", "B", "C", "1", "6"]),
    ("rejestracja", "pl", "samochód na numerach K R jeden dwa trzy cztery pięć odjechał", ["K", "R", "jeden", "pięć"]),
    ("rejestracja", "pl", "widziałem auto WA 12345 wczoraj", ["WA", "12345"]),
    ("rejestracja", "pl", "tablica ka er jeden dwa trzy cztery pięć", ["ka", "er", "jeden", "pięć"]),
    ("rachunek", "pl", "numer konta 61 1090 1014 0000 0712 1981 2874 proszę", ["61", "2874"]),
    ("data_urodzenia", "pl", "urodzony trzeciego maja tysiąc dziewięćset osiemdziesiątego piątego roku w Gdańsku",
     ["trzeciego", "maja", "tysiąc", "piątego"]),
    ("imie_nazwisko", "en", "I spoke with John Smith yesterday", ["John", "Smith"]),
    ("data_urodzenia", "en", "I was born on the third of May nineteen eighty five", ["third", "May", "nineteen"]),
    ("negative", "pl", "Spotkanie odbyło się w Gdańsku w ratuszu miejskim", []),
]
print("PII rules + NER (spec 7.8):")
for cat, lang, text, must in CASES:
    w = words(text, lang)
    hits = pii.detect(w, TUN["pii_categories"])
    muted = {w[i]["text"]: h.category for h in hits for i in h.words}
    missing = [m for m in must if m not in muted]
    cats = sorted(set(muted.values()))
    status = "OK" if not missing and (cat in cats or cat == "negative") else "MISS"
    if cat == "negative" and muted:
        status = "FALSE+"
    print(f"  [{status:6}] {cat:15} muted={list(muted)} cats={cats} missing={missing}")

# live: 5 s windows processed independently (only 1 s of past context) -> number split by the window edge
print("\nLive window boundary (live.py _audio: ASR per 5 s window, PII detection per window):")
full = words("Mój numer telefonu to sześćset dwanaście trzysta czterdzieści pięć sześćset siedemdziesiąt osiem", "pl",
             t0=2.6, dur=0.3)
edge = 5.0
win1 = [x for x in full if x["start"] < edge]
win2_ctx = [x for x in full if x["end"] > edge - 1.0]
h_full = {full[i]["text"] for h in pii.detect(full, TUN["pii_categories"]) for i in h.words}
h1 = {win1[i]["text"] for h in pii.detect(win1, TUN["pii_categories"]) for i in h.words}
h2 = {win2_ctx[i]["text"] for h in pii.detect(win2_ctx, TUN["pii_categories"]) for i in h.words}
print("  whole utterance muted:", sorted(h_full))
print("  window N (before 5.0 s) words:", [x["text"] for x in win1], "-> muted:", sorted(h1))
print("  window N+1 (with 1 s context) words:", [x["text"] for x in win2_ctx], "-> muted:", sorted(h2))

# beeps
sr = 48000
rng = np.random.default_rng(0)
audio = (rng.standard_normal(sr * 3) * 0.3).astype(np.float32)
out = apply_beeps(audio, sr, [(1.0, 1.5)], TUN["beep_hz"], TUN["beep_dbfs"], TUN["beep_margin_s"])
seg = out[int(0.9 * sr):int(1.6 * sr)]
spec = np.abs(np.fft.rfft(seg))
peak = np.fft.rfftfreq(len(seg), 1 / sr)[spec.argmax()]
corr = np.corrcoef(seg, audio[int(0.9 * sr):int(1.6 * sr)])[0, 1]
rms_db = 20 * np.log10(np.sqrt(np.mean(seg[2000:-2000] ** 2)) * np.sqrt(2))
print(f"\nWF-28 beep: peak {peak:.0f} Hz, level {rms_db:.1f} dBFS (peak-equivalent), corr with original {corr:.4f}, "
      f"untouched before 0.9 s: {np.array_equal(out[:int(0.899 * sr)], audio[:int(0.899 * sr)])}, "
      f"replaced from 0.9 s: {not np.allclose(out[int(0.9 * sr) + 10], audio[int(0.9 * sr) + 10])}")

# voice params
ps = [random_params(TUN) for _ in range(2000)]
st = np.array([p["pitch_semitones"] for p in ps])
fr = np.array([p["formant_ratio"] for p in ps])
print(f"WF-29 params: |pitch| in [{np.abs(st).min():.2f},{np.abs(st).max():.2f}] st, both signs: "
      f"{(st > 0).any() and (st < 0).any()}, formant in [{fr.min():.3f},{fr.max():.3f}], "
      f"pitch-up with formant<1: {np.mean((st > 0) & (fr < 1)):.2%}, pitch-down with formant>1: {np.mean((st < 0) & (fr > 1)):.2%}")

# crossfade at region boundaries: does original audio leak into modified regions?
sr = 16000
t = np.arange(sr * 2) / sr
orig = (0.5 * np.sin(2 * np.pi * 150 * t)).astype(np.float32)
regions = [(0.0, 1.0, {"pitch_semitones": 5.0, "formant_ratio": 1.15}),
           (1.0, 2.0, {"pitch_semitones": -5.0, "formant_ratio": 0.9})]
mod, failed = apply_voice_plan(orig, sr, regions)
n = int(0.015 * sr)
b = sr
mix_end = np.corrcoef(mod[b - n:b], orig[b - n:b])[0, 1]
mix_start = np.corrcoef(mod[b:b + n], orig[b:b + n])[0, 1]
mid = np.corrcoef(mod[b // 2:b // 2 + n], orig[b // 2:b // 2 + n])[0, 1]
print(f"voice region boundary (15 ms xfade): corr with ORIGINAL just before boundary {mix_end:.2f}, "
      f"just after {mix_start:.2f}, mid-region {mid:.2f}")
