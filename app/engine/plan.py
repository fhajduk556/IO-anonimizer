"""Plan maskowania (rozdział 7.4) – jedyne wejście renderera, edytowany w przeglądzie."""
from __future__ import annotations

import bisect
import re
from collections import defaultdict

PREFIX = {"face": "OSOBA", "plate": "TABLICA", "text": "TEKST", "manual": "RĘCZNA"}
TRACK_STATES = ("masked", "unmasked", "reporter")
HOLD_SLACK_S = 0.1
REPORTER_LABEL = "REPORTER"
_AUTO_LABEL = re.compile(r"^(%s)-(\d+)$" % "|".join(PREFIX.values()))


def empty_plan(info, config: dict) -> dict:
    return {
        "version": 1,
        "fps": info.fps,
        "width": info.width,
        "height": info.height,
        "duration_s": info.duration_s,
        "frames": info.frames,
        "config": config,
        "reporter": {"profile_id": None, "speaker": None, "proposed_speaker": None},
        "tracks": [],
        "speakers": [],
        "turns": [],
        "words": [],
        "mute": [],
        "flags": [],
        "default_voice": None,
    }


def assign_pseudonyms(tracks: list[dict]) -> None:
    """Pseudonimy stałe w obrębie pliku (WF-23): nadany numer nie zmienia się przy kolejnych zapisach.

    Nowy numer (kolejny wolny) dostaje tylko ścieżka bez pseudonimu, z duplikatem albo taka, która przestała
    być reporterem – etykieta REPORTER nie może zostać na zamaskowanej ścieżce.
    """
    used: dict[str, set[int]] = defaultdict(set)
    seen: set[str] = set()
    fresh = []
    for t in sorted(tracks, key=lambda x: x["keyframes"][0]["t"] if x["keyframes"] else 0):
        prefix = PREFIX.get(t["type"] if t.get("source") != "manual" else "manual", "OBIEKT")
        p = t.get("pseudonym") or ""
        if t.get("state") == "reporter":
            t["pseudonym"] = REPORTER_LABEL
            continue
        m = _AUTO_LABEL.match(p)
        if p and p != REPORTER_LABEL and p not in seen and (m is None or m.group(1) == prefix):
            seen.add(p)
            if m:
                used[prefix].add(int(m.group(2)))
            continue
        fresh.append((t, prefix))
    for t, prefix in fresh:
        n = max(used[prefix], default=0) + 1
        used[prefix].add(n)
        t["pseudonym"] = f"{prefix}-{n:02d}"
        seen.add(t["pseudonym"])


def frame_tol(fps: float | None) -> float:
    """Pół klatki: czasy klatek kluczowych są zaokrąglane, a hold_s·fps klatek trwa nieco dłużej niż hold_s."""
    return 0.5 / (fps if fps and fps > 0 else 24.0)


def max_gap(hold_s: float, fps: float | None) -> float:
    """Najdłuższa luka między klatkami kluczowymi wypełniana interpolacją (hold_s + 1,5 klatki)."""
    return hold_s + max(HOLD_SLACK_S, 3 * frame_tol(fps))


def box_at(track: dict, t: float, hold_s: float, fps: float | None = None) -> list[float] | None:
    """Prostokąt ścieżki w chwili t: interpolacja liniowa między klatkami kluczowymi.

    Luka dłuższa niż max_gap oznacza dwa osobne wystąpienia obiektu.
    """
    kfs = track["keyframes"]
    if not kfs:
        return None
    if track.get("source") == "manual" and track.get("end") is not None:
        if not (track["start"] <= t <= track["end"]):
            return None
        if len(kfs) == 1:
            return kfs[0]["box"]
    tol = frame_tol(fps)
    times = track.get("_times")
    if times is None:
        times = [k["t"] for k in kfs]
        track["_times"] = times
    i = bisect.bisect_right(times, t)
    if i == 0:
        return kfs[0]["box"] if times[0] - t <= tol else None
    if i == len(kfs):
        return kfs[-1]["box"] if t - times[-1] <= tol or track.get("source") == "manual" else None
    a, b = kfs[i - 1], kfs[i]
    gap = b["t"] - a["t"]
    if gap > max_gap(hold_s, fps) and track.get("source") != "manual":
        return None
    r = (t - a["t"]) / gap if gap > 0 else 0.0
    return [a["box"][j] + (b["box"][j] - a["box"][j]) * r for j in range(4)]


def expand(box, margin: float, w: int, h: int) -> tuple[int, int, int, int]:
    x, y, bw, bh = box
    mx, my = bw * margin, bh * margin
    x1, y1 = max(int(x - mx), 0), max(int(y - my), 0)
    x2, y2 = min(int(x + bw + mx + 0.999), w), min(int(y + bh + my + 0.999), h)
    return x1, y1, x2, y2


def review_items(plan: dict) -> list[dict]:
    """Pozycje do przeglądu (WF-38). Nierozwiązane: resolved != True."""
    items = []
    for t in plan["tracks"]:
        if t.get("review") and not t.get("resolved"):
            kind = "low_conf_face" if t["type"] == "face" else f"low_conf_{t['type']}"
            if t.get("review_reason") == "reporter_uncertain":
                kind = "uncertain_reporter"
            items.append({"type": kind, "track": t["id"], "t": t["keyframes"][0]["t"] if t["keyframes"] else 0,
                          "label": t["pseudonym"]})
    for m in plan["mute"]:
        if m.get("review") and not m.get("resolved"):
            items.append({"type": "uncertain_mute", "w": m.get("w"), "t": m["start"], "label": m.get("text", "")})
    for i, f in enumerate(plan["flags"]):
        if not f.get("resolved"):
            items.append({**f, "flag": i, "t": f.get("start", f.get("t", 0))})
    if plan["config"].get("voice", {}).get("modify") and plan["speakers"] and not plan["reporter"].get("speaker_confirmed"):
        if plan["reporter"].get("profile_id") or plan["reporter"].get("proposed_speaker"):
            items.append({"type": "reporter_voice", "t": 0, "label": plan["reporter"].get("proposed_speaker") or ""})
    return sorted(items, key=lambda x: x.get("t", 0))


def plan_stats(plan: dict) -> dict:
    return {
        "words_muted": sum(1 for m in plan["mute"] if m.get("state") == "muted"),
        "faces": sum(1 for t in plan["tracks"] if t["type"] == "face" and t["state"] == "masked"),
        "plates": sum(1 for t in plan["tracks"] if t["type"] == "plate" and t["state"] == "masked"),
        "text_regions": sum(1 for t in plan["tracks"] if t["type"] == "text" and t["state"] == "masked"),
        "voices_modified": sum(1 for s in plan["speakers"] if s.get("role") == "other")
        if plan["config"].get("voice", {}).get("modify") else 0,
    }


def strip_runtime(plan: dict) -> dict:
    for t in plan["tracks"]:
        t.pop("_times", None)
    return plan
