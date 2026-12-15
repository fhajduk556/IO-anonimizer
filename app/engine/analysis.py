"""Analiza obrazu i dźwięku – tworzy plan maskowania (Komponent 2)."""
from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np

from . import pii
from .asr import SUPPORTED, asr, top_language
from .diarization import diarizer, merge_turns
from .media import FrameReader, ProbeInfo, extract_audio, read_wav
from .plan import assign_pseudonyms
from .tracking import ByteTracker, Track
from .vision import cosine, face_detector, face_embedder, plate_detector, plate_like, text_detector
from .voice import random_params

log = logging.getLogger("anon.analysis")
Progress = Callable[[float, str], None]

# Gdy działa transmisja na żywo, analiza plików ustępuje jej GPU (rozdział 7.9).
live_active = threading.Event()


def _prefetch(reader: FrameReader, size: int = 6):
    q: queue.Queue = queue.Queue(maxsize=size)

    def run():
        try:
            for f in reader:
                q.put(f)
        finally:
            q.put(None)

    threading.Thread(target=run, daemon=True).start()
    while (item := q.get()) is not None:
        yield item


def _smooth(kfs: list[tuple[int, tuple, float]]) -> list[tuple[int, list[float], float]]:
    """Wygładzanie ruchu maski: średnia ruchoma (okno 3) z zachowaniem obwiedni."""
    boxes = np.array([k[1] for k in kfs], np.float64)
    if len(boxes) >= 3:
        sm = boxes.copy()
        sm[1:-1] = (boxes[:-2] + boxes[1:-1] + boxes[2:]) / 3
        # nie zmniejszamy maski względem detekcji: obwiednia obu prostokątów
        x1 = np.minimum(sm[:, 0], boxes[:, 0])
        y1 = np.minimum(sm[:, 1], boxes[:, 1])
        x2 = np.maximum(sm[:, 0] + sm[:, 2], boxes[:, 0] + boxes[:, 2])
        y2 = np.maximum(sm[:, 1] + sm[:, 3], boxes[:, 1] + boxes[:, 3])
        boxes = np.column_stack([x1, y1, x2 - x1, y2 - y1])
    return [(k[0], boxes[i].tolist(), k[2]) for i, k in enumerate(kfs)]


def _track_to_plan(t: Track, typ: str, fps: float, every: int, hold_frames: int, total_frames: int,
                   w: int, h: int, conf_mask: float) -> dict:
    kfs = _smooth(t.keyframes)
    out = []
    first = kfs[0]
    pre = max(first[0] - (every - 1), 0)
    if pre < first[0]:
        out.append({"t": round(pre / fps, 4), "box": [round(v, 1) for v in first[1]]})
    for f, box, _ in kfs:
        out.append({"t": round(f / fps, 4), "box": [round(v, 1) for v in box]})
    # podtrzymanie maski po zaniku detekcji (predykcja ruchu, do 1 s)
    last_f, last_box, _ = kfs[-1]
    vel = np.zeros(4)
    if len(kfs) >= 2:
        pf, pbox, _ = kfs[-2]
        vel = (np.array(last_box) - np.array(pbox)) / max(last_f - pf, 1)
        vel[2:] = 0
    end_f = min(last_f + hold_frames, total_frames - 1)
    if end_f > last_f:
        pred = np.array(last_box) + vel * (end_f - last_f)
        pred[0] = np.clip(pred[0], -pred[2], w)
        pred[1] = np.clip(pred[1], -pred[3], h)
        out.append({"t": round(end_f / fps, 4), "box": [round(v, 1) for v in pred.tolist()]})
    return {"id": f"T-{t.id:03d}-{typ[0]}", "pseudonym": "", "type": typ, "state": "masked", "source": "auto",
            "conf": round(t.max_score, 3), "review": t.max_score < conf_mask, "keyframes": out}


EMB_EVERY_FRAMES = 8
MIN_REPORTER_SAMPLES = 3


def split_by_identity(pt: dict, sims: list[tuple[int, float]], fps: float, tun: dict) -> list[dict]:
    """Dzieli ścieżkę twarzy na odcinki „reporter” / „maskowana” według podobieństwa kolejnych próbek.

    Odcinek reportera to ciąg próbek bez żadnej poniżej progu przeglądu, z medianą ≥ progu akceptacji
    i co najmniej 3 próbkami. Klatki między próbką reportera a próbką innej osoby należą do odcinka
    maskowanego (w razie wątpliwości maskujemy, WF-24).
    """
    accept, review = tun["reporter_sim_accept"], tun["reporter_sim_review"]
    sims = sorted(sims)
    runs, cur = [], []
    for f, s in sims:
        if s < review:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append((f, s))
    if cur:
        runs.append(cur)
    reporter = [r for r in runs if len(r) >= MIN_REPORTER_SAMPLES and float(np.median([s for _, s in r])) >= accept]

    def frame_of(k):
        return int(round(k["t"] * fps))

    kfs = pt["keyframes"]
    first_f, last_f = frame_of(kfs[0]), frame_of(kfs[-1])
    first_s, last_s = sims[0][0], sims[-1][0]
    spans = []
    for r in reporter:
        a, b = r[0][0], r[-1][0]
        # odcinek obejmujący pierwszą/ostatnią próbkę sięga początku/końca ścieżki
        spans.append((first_f if a == first_s else a, last_f if b == last_s else b))

    def segment(a: int, b: int, state: str, n: int) -> dict | None:
        inside = [k for k in kfs if a <= frame_of(k) <= b]
        if state == "masked":
            # sąsiednie klatki kluczowe – maska bez przerw na granicy z odcinkiem reportera
            before = [k for k in kfs if frame_of(k) < a]
            after = [k for k in kfs if frame_of(k) > b]
            inside = before[-1:] + inside + after[:1]
        if not inside:
            return None
        seg_sims = [s for f, s in sims if a <= f <= b]
        out = {**pt, "keyframes": inside, "id": pt["id"] if n == 0 else pt["id"].replace("-f", f"{chr(96 + n)}-f")}
        if seg_sims:
            out["reporter_sim"] = round(float(np.median(seg_sims)), 3)
        if state == "reporter":
            out["state"], out["review"] = "reporter", False
        elif seg_sims and max(seg_sims) >= review:
            out["review"], out["review_reason"] = True, "reporter_uncertain"
        return out

    if not spans:
        return [segment(first_f, last_f, "masked", 0)]
    parts, pos = [], first_f
    for a, b in spans:
        if a > pos:
            parts.append((pos, a - 1, "masked"))
        parts.append((a, b, "reporter"))
        pos = b + 1
    if pos <= last_f:
        parts.append((pos, last_f, "masked"))
    out = []
    for n, (a, b, state) in enumerate(parts):
        seg = segment(a, b, state, n)
        if seg:
            out.append(seg)
    return out


def analyze_video(path: Path, info: ProbeInfo, cfg: dict, tun: dict, reporter_embs: list[np.ndarray],
                  progress: Progress, settings) -> tuple[list[dict], dict]:
    w, h, fps = info.width, info.height, info.fps
    do_face = bool(cfg.get("face"))
    do_plate = bool(cfg.get("txt", {}).get("plates"))
    do_text = bool(cfg.get("txt", {}).get("other"))
    hold = int(round(tun["hold_s"] * fps))
    fd = face_detector() if do_face else None
    fe = face_embedder() if (do_face and reporter_embs) else None
    pd = plate_detector() if do_plate else None
    td = text_detector() if do_text else None
    ptd = text_detector() if do_plate else None
    plate_fb = max(tun["plate_conf_mask"], 0.3)

    def detect_plates(frame: np.ndarray):
        # model tablic słabo ocenia odległe tablice – napisy o proporcjach tablicy są maskowane awaryjnie
        extra = plate_like(ptd.detect(frame), w, h, plate_fb)
        return pd.detect(frame, extra=extra, text=ptd.detect, fb_score=plate_fb)
    trackers = {
        "face": ByteTracker(tun["face_conf_mask"], tun["face_conf_review"], hold),
        "plate": ByteTracker(tun["plate_conf_mask"], tun["plate_conf_review"], hold),
        "text": ByteTracker(tun["text_conf_mask"], tun["text_conf_review"], hold, iou_thr=0.3),
    }
    embs: dict[int, list[tuple[int, np.ndarray]]] = {}
    total = max(info.frames or int(info.duration_s * fps), 1)
    reader = FrameReader(path, w, h)
    t0 = time.time()
    idx = 0
    # detektory działają równolegle (osobne sesje ONNX Runtime na GPU), a kolejna klatka jest już
    # analizowana, gdy poprzednia trafia do śledzenia – kolejność aktualizacji trackerów zostaje zachowana
    pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="det")
    pending: collections.deque = collections.deque()

    def submit(i: int, frame: np.ndarray) -> None:
        futs = {}
        if fd and i % settings.face_every == 0:
            futs["face"] = pool.submit(fd.detect, frame)
        if pd and i % settings.plate_every == 0:
            futs["plate"] = pool.submit(detect_plates, frame)
        if td and i % settings.text_every == 0:
            futs["text"] = pool.submit(td.detect, frame)
        pending.append((i, frame, futs))

    def frames():
        for i, frame in enumerate(_prefetch(reader)):
            submit(i, frame)
            if len(pending) >= 3:
                yield pending.popleft()
        while pending:
            yield pending.popleft()

    try:
        for idx, frame, futs in frames():
            if live_active.is_set():
                time.sleep(0.01)
            if "face" in futs:
                dets = futs["face"].result()
                trackers["face"].update(idx, dets)
                if fe:
                    for tr in trackers["face"].tracks:
                        if tr.last_frame == idx and tr.samples and tr.samples[-1][0] == idx:
                            lst = embs.setdefault(tr.id, [])
                            box_h = tr.keyframes[-1][1][3]
                            # próbki przez całe życie ścieżki: po cięciu montażowym w tym samym miejscu
                            # może pojawić się inna osoba, która „dziedziczy” ścieżkę reportera
                            last = lst[-1][0] if lst else -10 ** 9
                            if box_h >= 40 and (len(lst) < 3 or idx - last >= EMB_EVERY_FRAMES):
                                try:
                                    lst.append((idx, fe.embed(frame, tr.samples[-1][1])))
                                except Exception:
                                    pass
                            tr.samples = tr.samples[-1:]
                elif trackers["face"].tracks:
                    for tr in trackers["face"].tracks:
                        tr.samples = []
            if "plate" in futs:
                trackers["plate"].update(idx, futs["plate"].result())
            if "text" in futs:
                trackers["text"].update(idx, futs["text"].result())
            if idx % 25 == 0:
                progress(min(idx / total, 0.999), "obraz")
    finally:
        reader.close()
        pool.shutdown(wait=True, cancel_futures=True)
    analyzed = idx + 1
    elapsed = time.time() - t0

    tracks: list[dict] = []
    for typ, every in (("face", settings.face_every), ("plate", settings.plate_every), ("text", settings.text_every)):
        conf_mask = tun[f"{typ}_conf_mask"]
        for t in trackers[typ].finish():
            if t.max_score < conf_mask and t.hits < 2:
                continue  # pojedyncza słaba detekcja – szum
            pt = _track_to_plan(t, typ, fps, every, hold, analyzed, w, h, conf_mask)
            if typ == "face" and reporter_embs and embs.get(t.id):
                sims = [(f, max(cosine(e, r) for r in reporter_embs)) for f, e in embs[t.id]]
                tracks.extend(split_by_identity(pt, sims, fps, tun))
            else:
                tracks.append(pt)
    assign_pseudonyms(tracks)
    stats = {"analyzed_frames": analyzed, "image_analysis_s": elapsed}
    return tracks, stats


def _reporter_presence(tracks: list[dict]) -> list[tuple[float, float]]:
    out = []
    for t in tracks:
        if t["type"] == "face" and t["state"] == "reporter" and t["keyframes"]:
            out.append((t["keyframes"][0]["t"], t["keyframes"][-1]["t"]))
    return out


def _cover_gaps(chunks: list, duration: float, min_gap: float = 0.4) -> list:
    from .diarization import Turn
    out, t = [], 0.0
    for ch in sorted(chunks, key=lambda c: c.start):
        if ch.start - t >= min_gap:
            out.append(Turn(t, ch.start, None))
        out.append(ch)
        t = max(t, ch.end)
    if duration - t >= min_gap:
        out.append(Turn(t, duration, None))
    return out


def _dedupe_words(words: list[dict]) -> list[dict]:
    """Usuwa słowa rozpoznane podwójnie na styku fragmentów (marginesy ±0,15 s)."""
    out: list[dict] = []
    for w in sorted(words, key=lambda x: x["start"]):
        if out and w["start"] < out[-1]["end"] - 0.05 and pii.norm(w["text"]) == pii.norm(out[-1]["text"]):
            if w["prob"] > out[-1]["prob"]:
                out[-1] = w
            continue
        out.append(w)
    return out


def analyze_audio(path: Path, info: ProbeInfo, cfg: dict, tun: dict, tracks: list[dict], work: Path,
                  progress: Progress) -> dict:
    """Diaryzacja → wykrywanie języka → ASR (znaczniki słów) → dane osobowe → parametry głosów."""
    wav = work / "a16.wav"
    extract_audio(path, wav, 16000, info.audio_streams)
    audio, sr = read_wav(wav)
    wav.unlink(missing_ok=True)
    duration = len(audio) / sr
    progress(0.05, "diaryzacja")
    try:
        turns = diarizer().run(audio)
    except Exception as e:
        log.exception("Diaryzacja nie powiodła się: %s", e)
        turns = []
    if not turns and duration > 0.5:
        from .diarization import Turn
        turns = [Turn(0.0, duration, "S0")]
    progress(0.25, "rozpoznawanie mowy")

    model = asr()
    # język globalny jako wartość domyślna dla krótkich wypowiedzi
    g_lang, _, g_probs = model.detect_language(audio[: sr * 30]) if duration > 1 else ("pl", 1.0, {"pl": 1.0})
    # ASR obejmuje całe nagranie, także fragmenty pominięte przez diaryzację – inaczej wypowiedziane
    # tam dane osobowe nie zostałyby wyciszone
    chunks = _cover_gaps(merge_turns(turns), duration)
    words: list[dict] = []
    flags: list[dict] = []
    # język wykrywany dla każdej wypowiedzi, ale rozpoznawanie w oknach do 28 s złożonych z sąsiednich
    # wypowiedzi w tym samym języku – krótkie, wyrwane z kontekstu fragmenty Whisper potrafi ucinać
    windows: list[list] = []
    prev_lang = g_lang
    for ch in chunks:
        a, b = max(int((ch.start - 0.15) * sr), 0), min(int((ch.end + 0.15) * sr), len(audio))
        if b - a < sr * 0.3:
            continue
        lang = prev_lang
        if b - a >= sr * 2.5:
            best, _, probs = model.detect_language(audio[a:b])
            top, top_p = top_language(probs)
            if top not in SUPPORTED and top_p >= 0.5:
                flags.append({"type": "foreign_language", "start": round(ch.start, 2), "end": round(ch.end, 2),
                              "lang": top})
            lang = best
        prev_lang = lang
        if windows and windows[-1][2] == lang and ch.end - windows[-1][0] <= 28.0 and ch.start - windows[-1][1] <= 1.0:
            windows[-1][1] = max(windows[-1][1], ch.end)
        else:
            windows.append([ch.start, ch.end, lang])
    for wi, (ws, we, lang) in enumerate(windows):
        a, b = max(int((ws - 0.15) * sr), 0), min(int((we + 0.15) * sr), len(audio))
        for wd in model.transcribe(audio[a:b], lang, offset=a / sr):
            words.append({"start": round(wd.start, 3), "end": round(wd.end, 3), "text": wd.text,
                          "prob": round(wd.prob, 3), "lang": wd.lang, "speaker": None})
        progress(0.25 + 0.6 * (wi + 1) / max(len(windows), 1), "rozpoznawanie mowy")
    words = _dedupe_words(words)
    for w in words:
        if w["speaker"] is None and turns:
            mid = (w["start"] + w["end"]) / 2
            w["speaker"] = min(turns, key=lambda t: 0 if t.start <= mid <= t.end else min(abs(t.start - mid), abs(t.end - mid))).speaker

    # słowa o niskiej pewności – grupowane w zakresy do przeglądu
    low = [i for i, w in enumerate(words) if w["prob"] < tun["asr_low_conf"]]
    if low:
        grp = [low[0]]
        for i in low[1:] + [None]:
            if i is not None and i == grp[-1] + 1:
                grp.append(i)
                continue
            flags.append({"type": "low_conf_asr", "start": words[grp[0]]["start"], "end": words[grp[-1]]["end"],
                          "text": " ".join(words[j]["text"] for j in grp)})
            if i is not None:
                grp = [i]

    mute: list[dict] = []
    if cfg.get("voice", {}).get("mute_pii"):
        mute = pii.mute_entries(words, pii.detect(words, tun["pii_categories"]))

    speakers = []
    for sid in sorted({t.speaker for t in turns}, key=lambda s: int(s[1:])):
        sp = {"id": sid, "role": "other", "talk_s": round(sum(t.end - t.start for t in turns if t.speaker == sid), 1)}
        sp.update(random_params(tun))
        longest = max((t for t in turns if t.speaker == sid), key=lambda t: t.end - t.start)
        sp["sample"] = [round(longest.start, 2), round(min(longest.end, longest.start + 4), 2)]
        speakers.append(sp)

    # propozycja głosu reportera: zbieżność wypowiedzi z obecnością twarzy reportera (WF-30)
    proposed = None
    presence = _reporter_presence(tracks() if callable(tracks) else tracks)
    if presence and speakers:
        best = 0.0
        for sp in speakers:
            talk = [(t.start, t.end) for t in turns if t.speaker == sp["id"]]
            total = sum(e - s for s, e in talk) or 1
            overlap = sum(max(0.0, min(e, pe) - max(s, ps)) for s, e in talk for ps, pe in presence)
            score = overlap / total
            if score > best and score >= 0.4:
                best, proposed = score, sp["id"]
    progress(1.0, "dźwięk")
    return {
        "turns": [{"start": round(t.start, 3), "end": round(t.end, 3), "speaker": t.speaker} for t in turns],
        "words": words,
        "mute": mute,
        "speakers": speakers,
        "flags": flags,
        "proposed_speaker": proposed,
        "default_voice": random_params(tun),
    }
