"""Modyfikacja głosu (Praat „Change gender”: PSOLA + przesunięcie formantów) oraz wyciszanie sygnałem 1 kHz."""
from __future__ import annotations

import logging
import math
import secrets

import numpy as np

log = logging.getLogger("anon.voice")
_rng = secrets.SystemRandom()


def random_params(t: dict) -> dict:
    st = _rng.uniform(t["pitch_min_st"], t["pitch_max_st"]) * _rng.choice((-1, 1))
    fr = _rng.uniform(t["formant_min"], t["formant_max"])
    # przesunięcie formantów w tę samą stronę co wysokość daje bardziej naturalny głos
    if (st > 0) != (fr > 1.0) and abs(fr - 1.0) < 0.05:
        fr = 1.0 + (0.08 if st > 0 else -0.08)
    return {"pitch_semitones": round(st, 2), "formant_ratio": round(fr, 3)}


def modify(samples: np.ndarray, sr: int, pitch_semitones: float, formant_ratio: float) -> np.ndarray:
    """Zmienia wysokość (półtony) i formanty. Długość sygnału zostaje zachowana."""
    import parselmouth
    from parselmouth.praat import call
    if len(samples) < sr * 0.05:
        return samples
    snd = parselmouth.Sound(samples.astype(np.float64), sampling_frequency=sr)
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=60, pitch_ceiling=500)
    median = call(pitch, "Get quantile", 0, 0, 0.5, "Hertz")
    if not median or math.isnan(median):
        median = 140.0
    new_median = float(np.clip(median * 2 ** (pitch_semitones / 12.0), 50, 600))
    out = call(snd, "Change gender", 60, 500, float(formant_ratio), new_median, 1.0, 1.0)
    y = out.values[0].astype(np.float32)
    if len(y) >= len(samples):
        return y[:len(samples)]
    return np.pad(y, (0, len(samples) - len(y)))


def _fade(n: int) -> np.ndarray:
    return np.linspace(0.0, 1.0, n, dtype=np.float32)


def apply_voice_plan(audio: np.ndarray, sr: int, regions: list[tuple[float, float, dict | None]],
                     xfade_s: float = 0.015) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """regions: (start, end, params|None). None = bez zmian (reporter).

    Zwraca dźwięk oraz zakresy, których nie udało się zmodyfikować (zostają wyciszone – fail-closed).
    """
    out = audio.copy()
    failed: list[tuple[float, float]] = []
    pad = int(0.25 * sr)
    xf = max(int(xfade_s * sr), 1)
    for start, end, params in regions:
        if params is None:
            continue
        a, b = max(int(start * sr), 0), min(int(end * sr), len(audio))
        if b - a <= 0:
            continue
        lo, hi = max(a - pad, 0), min(b + pad, len(audio))
        try:
            y = modify(audio[lo:hi], sr, params["pitch_semitones"], params["formant_ratio"])[a - lo:b - lo]
        except Exception as e:  # fail-closed: fragment bez modyfikacji nie może trafić do wyniku
            log.warning("Modyfikacja głosu nie powiodła się (%.2f-%.2f): %s", start, end, e)
            out[a:b] = 0.0
            failed.append((start, end))
            continue
        seg = y.copy()
        n = min(xf, len(seg) // 2)
        if n > 0:
            f = _fade(n)
            if a > 0:
                seg[:n] = seg[:n] * f + out[a:a + n] * (1 - f)
            if b < len(audio):
                seg[-n:] = seg[-n:] * f[::-1] + out[b - n:b] * (1 - f[::-1])
        out[a:b] = seg
    return out, failed


def apply_beeps(audio: np.ndarray, sr: int, ranges: list[tuple[float, float]], hz: float = 1000.0,
                dbfs: float = -20.0, margin: float = 0.1) -> np.ndarray:
    """Zastępuje zakresy (z marginesem) sygnałem sinusoidalnym. Oryginał nie jest zachowany."""
    out = audio.copy()
    amp = 10 ** (dbfs / 20.0)
    ramp = int(0.005 * sr)
    for start, end in merge_ranges([(s - margin, e + margin) for s, e in ranges]):
        a, b = max(int(start * sr), 0), min(int(math.ceil(end * sr)), len(out))
        if b <= a:
            continue
        t = np.arange(a, b, dtype=np.float32) / sr
        tone = (amp * np.sin(2 * np.pi * hz * t)).astype(np.float32)
        n = min(ramp, (b - a) // 2)
        if n > 0:
            env = np.ones(b - a, np.float32)
            env[:n] = _fade(n)
            env[-n:] = _fade(n)[::-1]
            tone *= env
        out[a:b] = tone
    return out


def merge_ranges(ranges: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def speaker_regions(duration: float, turns: list[dict], speakers: dict[str, dict], modify_enabled: bool,
                    default_params: dict) -> list[tuple[float, float, dict | None]]:
    """Dzieli oś czasu na regiony z parametrami modyfikacji.

    Zasada bezpieczeństwa: wszystko poza wypowiedziami reportera jest modyfikowane
    (także fragmenty nieprzypisane do mówcy); przy nakładaniu się reportera z innym
    mówcą wygrywa modyfikacja.
    """
    if not modify_enabled:
        return []
    step = 0.01
    n = int(math.ceil(duration / step)) + 1
    label = np.full(n, -1, np.int32)  # -1 = nieprzypisane
    ids = {sid: i for i, sid in enumerate(speakers)}
    reporter = {ids[s] for s, v in speakers.items() if v.get("role") == "reporter"}
    for t in turns:
        a, b = int(t["start"] / step), int(math.ceil(t["end"] / step))
        idx = ids.get(t["speaker"])
        if idx is None:
            continue
        seg = label[a:b]
        if idx in reporter:
            seg[seg == -1] = idx
        else:
            seg[(seg == -1) | np.isin(seg, list(reporter))] = idx
    regions = []
    inv = {i: s for s, i in ids.items()}
    start = 0
    for i in range(1, n + 1):
        if i == n or label[i] != label[start]:
            lab = int(label[start])
            s, e = start * step, min(i * step, duration)
            if lab in reporter:
                regions.append((s, e, None))
            elif lab == -1:
                regions.append((s, e, default_params))
            else:
                sp = speakers[inv[lab]]
                regions.append((s, e, {"pitch_semitones": sp["pitch_semitones"], "formant_ratio": sp["formant_ratio"]}))
            start = i
    # łączymy sąsiednie regiony o tych samych parametrach (mniej szwów)
    merged: list[tuple[float, float, dict | None]] = []
    for r in regions:
        if merged and merged[-1][2] == r[2]:
            merged[-1] = (merged[-1][0], r[1], r[2])
        else:
            merged.append(r)
    return merged
