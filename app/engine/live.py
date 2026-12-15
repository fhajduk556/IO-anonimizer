"""Transmisje na żywo (Komponent 4, WF-40..WF-48).

Wejście RTSP → dekodowanie (PyAV) → analiza obrazu (te same modele co dla plików) i okna audio 5 s
(modyfikacja głosu, ASR, wyciszanie) → bufor opóźnienia → FFmpeg (NVENC) → serwer RTSP (MediaMTX).

Zasada fail-closed: klatka lub próbka, której analiza nie zakończyła się przed jej terminem wydania,
jest zastępowana czernią/ciszą. Watchdog zaciemnia wyjście przy awarii modułu lub zbyt dużym opóźnieniu.
"""
from __future__ import annotations

import collections
import logging
import queue
import re
import socket
import subprocess
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ..config import settings
from . import pii
from .analysis import live_active
from .media import NO_WINDOW, nvenc_works
from .plan import expand
from .tracking import ByteTracker
from .voice import apply_beeps, modify, random_params

log = logging.getLogger("anon.live")
SR = 48000
_URL_CREDS = re.compile(r"([a-z][a-z0-9+.-]*://)[^/@\s'\"]+@", re.I)


def redact(text: str) -> str:
    """Usuwa login i hasło z adresów (rtsp://user:pass@host) – komunikaty trafiają do logu i dziennika audytu."""
    return _URL_CREDS.sub(r"\1***@", text or "")


EMB_EVERY_FRAMES = 8
LOOKAHEAD_S = 1.5
VIDEO_STALL_S = 1.0  # NF-22: zaciemnienie najpóźniej 1 s po awarii modułu obrazu


def extrapolate(track, frames_ahead: int) -> tuple[float, float, float, float]:
    """Pozycja maski między detekcjami: ruch z prędkości filtru Kalmana, powiększenie o niepewność ruchu."""
    cx, cy, w, h, vx, vy, _, _ = track.kf.x
    d = max(frames_ahead, 0)
    cx, cy = cx + vx * d, cy + vy * d
    pad_x, pad_y = abs(vx) * d, abs(vy) * d
    w, h = w + 2 * pad_x, h + 2 * pad_y
    return (cx - w / 2, cy - h / 2, w, h)


def to16k(x: np.ndarray) -> np.ndarray:
    from scipy.signal import resample_poly
    return resample_poly(x, 1, 3).astype(np.float32)


@dataclass
class FrameSlot:
    seq: int
    arrival: float
    frame: np.ndarray
    boxes: list = field(default_factory=list)  # (x, y, w, h, typ)
    done: bool = False


class LiveSessionRunner:
    def __init__(self, session_id: str, job_id: str, url: str, cfg: dict, tun: dict,
                 reporter_embs: list[np.ndarray], record: bool, work: Path, output_path: str = "anon"):
        self.id = session_id
        self.job_id = job_id
        self.url = url
        self.cfg = cfg
        self.tun = tun
        self.reporter_embs = reporter_embs
        self.record = record
        self.work = work
        self.output_url = f"{settings.rtsp_server.replace('rtsp://', f'rtsp://{settings.rtsp_publish_user}:{settings.rtsp_publish_pass}@')}/{output_path}"
        self.public_url = f"{settings.rtsp_server}/{output_path}"
        self.delay = settings.live_window_s + settings.live_intervention_s + 2.0
        self.stop_ev = threading.Event()
        self.lock = threading.Lock()
        self.blackout = False
        self.fail_closed = False
        self.fail_closed_events = 0
        self.alarms: collections.deque = collections.deque(maxlen=50)
        self.started = time.time()
        self.ended: float | None = None
        self.error: str | None = None
        self.state = "uruchamianie"
        # bufory
        self.frames: collections.deque[FrameSlot] = collections.deque()
        self.analysis_q: collections.deque[FrameSlot] = collections.deque()
        self.audio_raw = np.zeros(SR * 60, np.float32)  # bufor cykliczny ostatnich 60 s wejścia
        self.audio_raw_start = 0  # najstarsza próbka (indeks bezwzględny) dostępna w buforze
        self.audio_total = 0
        self.audio_t0: float | None = None
        self.audio_out: dict[int, np.ndarray] = {}
        self.window_n = int(settings.live_window_s * SR)
        self.next_window = 0
        self.manual_masks: dict[str, tuple[float, float, float, float]] = {}
        self.reporter_voice: list[np.ndarray] = []
        self.voice_params = random_params(tun)
        # metryki
        self.fps = 25.0
        self.size = (1280, 720)
        self.in_frames = 0
        self.analyzed = 0
        self.out_frames = 0
        self.latencies: collections.deque = collections.deque(maxlen=20000)
        self.analysis_heartbeat = time.monotonic()
        self.audio_heartbeat = time.monotonic()
        self.active_masks = 0
        self.face_tracks: set[int] = set()
        self.plate_tracks: set[int] = set()
        self.text_tracks: set[int] = set()
        self.words_muted = 0
        self.bytes_in = 0
        self.preview_jpeg: bytes | None = None
        self.threads: list[threading.Thread] = []
        self.ffmpeg: subprocess.Popen | None = None
        self.orig_rec: subprocess.Popen | None = None
        self.audio_sock: socket.socket | None = None

    # ------------------------------------------------------------ sterowanie

    def start(self) -> None:
        live_active.set()
        for target, name in ((self._input, "live-in"), (self._video, "live-video"), (self._audio, "live-audio"),
                             (self._output, "live-out")):
            t = threading.Thread(target=self._guard(target), name=name, daemon=True)
            self.threads.append(t)
            t.start()

    def _guard(self, fn):
        restartable = fn.__name__ in ("_video", "_audio")

        def run():
            backoff = 0.5
            while True:
                try:
                    fn()
                    return
                except Exception as e:
                    log.error("Wątek %s: %s\n%s", fn.__name__, redact(str(e)), redact(traceback.format_exc()))
                    self.alarm(f"Awaria modułu {fn.__name__.strip('_')}: {e}")
                    if not restartable:
                        self.error = redact(str(e))
                        self.stop_ev.set()
                        return
                # do czasu restartu watchdog trzyma wyjście zaciemnione (brak sygnału życia modułu)
                if self.stop_ev.wait(backoff):
                    return
                backoff = min(backoff * 2, 8.0)
                self.alarm(f"Ponowne uruchomienie modułu {fn.__name__.strip('_')}.")
        return run

    def stop(self) -> None:
        self.stop_ev.set()

    def alarm(self, msg: str) -> None:
        msg = redact(msg)
        log.warning("ALARM: %s", msg)
        self.alarms.append({"t": time.time(), "msg": msg})

    def set_blackout(self, on: bool) -> None:
        self.blackout = on
        self.alarm("Włączono zaciemnienie i wyciszenie." if on else "Wyłączono zaciemnienie.")

    def add_mask(self, x: float, y: float, w: float, h: float) -> str:
        mid = uuid.uuid4().hex[:8]
        self.manual_masks[mid] = (x, y, w, h)
        return mid

    def remove_mask(self, mid: str) -> None:
        self.manual_masks.pop(mid, None)

    def _raw_write(self, pcm: np.ndarray) -> None:
        """Wywoływane pod self.lock."""
        total, cap = len(pcm), len(self.audio_raw)
        self.audio_total += total - min(total, cap)
        pcm = pcm[-cap:]
        n = len(pcm)
        pos = self.audio_total % cap
        first = min(n, cap - pos)
        self.audio_raw[pos:pos + first] = pcm[:first]
        self.audio_raw[:n - first] = pcm[first:]
        self.audio_total += n
        self.audio_raw_start = max(0, self.audio_total - cap)

    def _raw_slice(self, lo: int, hi: int) -> np.ndarray:
        """Próbki [lo, hi) w indeksach bezwzględnych; wywoływane pod self.lock."""
        cap = len(self.audio_raw)
        lo = max(lo, self.audio_raw_start)
        hi = min(hi, self.audio_total)
        if hi <= lo:
            return np.zeros(0, np.float32)
        a, b = lo % cap, hi % cap
        if a < b:
            return self.audio_raw[a:b].copy()
        return np.concatenate([self.audio_raw[a:], self.audio_raw[:b]])

    def mark_reporter_voice(self) -> bool:
        from .diarization import speaker_embedder
        with self.lock:
            raw = self._raw_slice(self.audio_total - SR * 4, self.audio_total)
        if len(raw) < SR * 1.5:
            return False
        emb = speaker_embedder().embed(to16k(raw))
        if emb is None:
            return False
        self.reporter_voice.append(emb)
        self.alarm("Zapisano profil głosu reportera na czas sesji.")
        return True

    # ------------------------------------------------------------ wejście

    def _input(self) -> None:
        import av
        opts = {"rtsp_transport": "tcp", "timeout": "5000000", "fflags": "nobuffer"}
        container = av.open(self.url, options=opts, timeout=10)
        vstream = next((s for s in container.streams if s.type == "video"), None)
        astream = next((s for s in container.streams if s.type == "audio"), None)
        if vstream is None:
            raise RuntimeError("Strumień nie zawiera obrazu.")
        # wątki ramkowe (AUTO/FRAME) opóźniają obraz o kilkanaście klatek względem dźwięku
        vstream.thread_type = "SLICE"
        rate = vstream.average_rate or vstream.guessed_rate or 25
        self.fps = float(rate) if 5 <= float(rate) <= 60 else 25.0
        self.size = (vstream.codec_context.width, vstream.codec_context.height)
        if self.record:
            self._start_original_recorder()
        resampler = None
        if astream is not None:
            import av.audio.resampler
            resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=SR)
        self.state = "działa"
        streams = [vstream] + ([astream] if astream else [])
        seq = 0
        for packet in container.demux(*streams):
            if self.stop_ev.is_set():
                break
            self.bytes_in += packet.size or 0
            for frame in packet.decode():
                now = time.monotonic()
                if packet.stream.type == "video":
                    img = frame.to_ndarray(format="bgr24")
                    slot = FrameSlot(seq, now, img)
                    seq += 1
                    self.in_frames += 1
                    with self.lock:
                        self.frames.append(slot)
                        self.analysis_q.append(slot)
                        while self.frames and now - self.frames[0].arrival > self.delay + 5:
                            self.frames.popleft()
                        # przeciążenie: analiza nie nadąża – nadmiarowe klatki zostaną wydane jako czarne
                        while len(self.analysis_q) > int(self.fps * 10):
                            self.analysis_q.popleft()
                elif resampler is not None:
                    for rf in resampler.resample(frame):
                        pcm = rf.to_ndarray().reshape(-1).astype(np.float32)
                        with self.lock:
                            if self.audio_t0 is None:
                                self.audio_t0 = now - len(pcm) / SR
                            self._raw_write(pcm)
        container.close()
        if not self.stop_ev.is_set():
            self.alarm("Źródło transmisji zakończyło nadawanie.")
            self.stop_ev.set()

    def _start_original_recorder(self) -> None:
        """Oryginał zapisywany segmentami (do sejfu po zakończeniu sesji, WF-47)."""
        (self.work / "orig").mkdir(exist_ok=True)
        cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", self.url,
               "-map", "0", "-c", "copy", "-f", "segment", "-segment_time", "60", "-reset_timestamps", "1",
               "-segment_format", "mp4", str(self.work / "orig" / "seg_%03d.mp4")]
        self.orig_rec = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)

    # ------------------------------------------------------------ obraz

    def _video(self) -> None:
        from .vision import cosine, face_detector, face_embedder, plate_detector, text_detector
        do_face = self.cfg.get("face")
        do_plate = self.cfg.get("txt", {}).get("plates")
        do_text = self.cfg.get("txt", {}).get("other")
        fd = face_detector() if do_face else None
        fe = face_embedder() if (do_face and self.reporter_embs) else None
        pd = plate_detector() if do_plate else None
        td = text_detector() if do_text else None
        t = self.tun
        hold = int(self.fps * t["hold_s"])
        trackers = {"face": ByteTracker(t["face_conf_mask"], t["face_conf_review"], hold),
                    "plate": ByteTracker(t["plate_conf_mask"], t["plate_conf_review"], hold),
                    "text": ByteTracker(t["text_conf_mask"], t["text_conf_review"], hold, iou_thr=0.3)}
        embs: dict[int, list[tuple[int, float]]] = {}
        reporter_ids: set[int] = set()
        every = {"face": settings.face_every, "plate": settings.plate_every, "text": settings.text_every}
        recent: collections.deque[FrameSlot] = collections.deque(maxlen=max(hold, 8, EMB_EVERY_FRAMES * 2))
        pool = ThreadPoolExecutor(3, thread_name_prefix="live-det")
        mult, last_adapt, last_overload_alarm, last_err_alarm = 1, 0.0, -1e9, -1e9
        while not self.stop_ev.is_set():
            self.analysis_heartbeat = time.monotonic()
            skipped: list[FrameSlot] = []
            with self.lock:
                slot = self.analysis_q.popleft() if self.analysis_q else None
                # ostatni stopień przeciążenia: klatki pośrednie dostają sumę masek sąsiednich klatek
                while slot is not None and mult >= 8 and len(skipped) < 2 and len(self.analysis_q) > self.fps * 0.5:
                    skipped.append(slot)
                    slot = self.analysis_q.popleft()
                backlog = len(self.analysis_q)
            if slot is None:
                time.sleep(0.003)
                continue
            # adaptacja do obciążenia: przy zaległościach detekcja rzadziej (tracker prowadzi maski między nimi)
            now = time.monotonic()
            if now - last_adapt > 1.0:
                if backlog > self.fps * 0.5 and mult < 8:
                    mult *= 2
                    last_adapt = now
                    if mult == 8 and now - last_overload_alarm > 60:
                        last_overload_alarm = now
                        self.alarm("Sprzęt nie nadąża z analizą – detekcja obiektów rzadziej (co ok. 1 s).")
                elif backlog < self.fps * 0.1 and mult > 1:
                    mult //= 2
                    last_adapt = now
            frame, i = slot.frame, slot.seq
            boxes = []
            # twarze co najwyżej co 3 klatki (WF-18), pozostałe obiekty rzadziej przy przeciążeniu
            step = {typ: max(1, min(every[typ] * mult, hold - 1, 3 if typ == "face" else 10 ** 6)) for typ in every}
            try:
                futs = {typ: pool.submit(det.detect, frame)
                        for typ, det in (("face", fd), ("plate", pd), ("text", td))
                        if det is not None and i % step[typ] == 0}
                for typ, det, tr in (("face", fd, trackers["face"]), ("plate", pd, trackers["plate"]),
                                     ("text", td, trackers["text"])):
                    if det is None:
                        continue
                    prev_det = tr.last_frame if tr.last_frame is not None else -1
                    if typ in futs:
                        tr.update(i, futs[typ].result())
                        if typ == "face" and fe:
                            self._check_reporters(tr, i, frame, fe, embs, reporter_ids, recent)
                    for track in tr.tracks:
                        if typ == "face" and track.id in reporter_ids:
                            continue
                        if i - track.last_frame > hold:
                            continue
                        box = track.keyframes[-1][1] if track.last_frame == i else extrapolate(track, i - tr.last_frame)
                        boxes.append((*box, typ))
                        getattr(self, f"{typ}_tracks").add(track.id)
                        if track.start_frame == i:
                            # maska od pierwszej klatki z obiektem: dopisujemy ją do klatek od poprzedniej
                            # detekcji (są jeszcze w buforze opóźnienia)
                            for prev in recent:
                                if prev.seq > prev_det:
                                    prev.boxes.append((*box, typ))
            except Exception as e:
                # klatka bez wyniku analizy nie może wyjść odsłonięta (fail-closed); poprzednie klatki
                # mogły czekać na uzupełnienie maski z tej detekcji
                full = (0.0, 0.0, float(frame.shape[1]), float(frame.shape[0]), "face")
                boxes = [full]
                for prev in recent:
                    if i - prev.seq < max(step.values()):
                        prev.boxes.append(full)
                log.error("Analiza klatki %d: %s", i, e)
                if time.monotonic() - last_err_alarm > 10:
                    last_err_alarm = time.monotonic()
                    self.alarm(f"Błąd analizy obrazu – klatki zaciemnione ({e}).")
            slot.boxes = boxes
            prev_boxes = recent[-1].boxes if recent else []
            for s in skipped:
                s.boxes = list(prev_boxes) + list(boxes)
                s.done = True
                recent.append(s)
            slot.done = True
            recent.append(slot)
            self.analyzed += 1 + len(skipped)
            self.active_masks = len(boxes) + len(self.manual_masks)
            if i % 5 == 0:
                self._preview(slot)
        pool.shutdown(wait=False)

    def _check_reporters(self, tr: ByteTracker, i: int, frame: np.ndarray, fe, embs: dict,
                         reporter_ids: set[int], recent) -> None:
        """Ciągła weryfikacja tożsamości reportera przez całe życie ścieżki (WF-24).

        Po cięciu montażowym obca osoba może przejąć ścieżkę reportera – wtedy ścieżka natychmiast
        traci status, a maska jest dopisywana wstecz do klatek od ostatniej zgodnej próbki (są jeszcze
        w buforze opóźnienia).
        """
        t = self.tun
        for track in tr.tracks:
            if track.last_frame != i or not track.samples:
                continue
            box = track.keyframes[-1][1]
            lst = embs.setdefault(track.id, [])
            last = lst[-1][0] if lst else -10 ** 9
            if box[3] >= 40 and (len(lst) < 3 or i - last >= EMB_EVERY_FRAMES):
                try:
                    e = fe.embed(frame, track.samples[-1][1])
                    sim = max(cosine(e, r) for r in self.reporter_embs)
                except Exception as ex:
                    log.debug("Embedding twarzy: %s", ex)
                    sim = -1.0  # tożsamości nie da się potwierdzić – ścieżka jest maskowana
                lst.append((i, sim))
                del lst[:-6]
            track.samples = track.samples[-1:]
            if not lst:
                continue
            sims = [s for _, s in lst]
            ok = (len(sims) >= 3 and sims[-1] >= t["reporter_sim_review"]
                  and float(np.median(sims[-5:])) >= t["reporter_sim_accept"])
            if ok:
                reporter_ids.add(track.id)
            elif track.id in reporter_ids:
                reporter_ids.discard(track.id)
                good = [f for f, s in lst if s >= t["reporter_sim_review"]]
                since = good[-2] if len(good) >= 2 else (good[-1] if good else i - EMB_EVERY_FRAMES * 2)
                for prev in recent:
                    if prev.seq >= since:
                        prev.boxes.append((*box, "face"))
                lst.clear()  # nowa osoba musi od zera zebrać próbki

    def _render(self, slot: FrameSlot) -> np.ndarray:
        frame = slot.frame.copy()
        h, w = frame.shape[:2]
        for x, y, bw, bh, typ in slot.boxes:
            m = self.tun["margin_face"] if typ == "face" else self.tun["margin_plate"] if typ == "plate" \
                else self.tun["margin_text"]
            m += 0.1  # zapas na ruch między detekcjami
            x1, y1, x2, y2 = expand((x, y, bw, bh), m, w, h)
            frame[y1:y2, x1:x2] = 0
        for (x, y, bw, bh) in list(self.manual_masks.values()):
            x1, y1, x2, y2 = int(x * w), int(y * h), int((x + bw) * w), int((y + bh) * h)
            frame[max(y1, 0):min(y2, h), max(x1, 0):min(x2, w)] = 0
        return frame

    def _preview(self, slot: FrameSlot) -> None:
        img = self._render(slot)
        if self.blackout or self.fail_closed:
            img = np.zeros_like(img)
        scale = 640 / img.shape[1]
        small = cv2.resize(img, (640, int(img.shape[0] * scale)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            self.preview_jpeg = buf.tobytes()

    # ------------------------------------------------------------ dźwięk

    def _audio(self) -> None:
        do_mod = self.cfg.get("voice", {}).get("modify")
        do_mute = self.cfg.get("voice", {}).get("mute_pii")
        model = None
        if do_mute:
            from .asr import asr
            model = asr()
        emb = None
        if do_mod:
            from .diarization import speaker_embedder
            emb = speaker_embedder()
        ctx = int(settings.live_overlap_s * SR)
        # wyprzedzenie: dane osobowe wypowiedziane na granicy okien (np. numer telefonu) są rozpoznawane
        # w całości, zanim okno zostanie wydane (NF-05)
        look = int(LOOKAHEAD_S * SR) if do_mute else 0
        last_skip_alarm = -1e9
        while not self.stop_ev.is_set():
            self.audio_heartbeat = time.monotonic()
            with self.lock:
                have = self.audio_total
                ws, we = self.next_window, self.next_window + self.window_n
                if have - we > self.window_n * 2:
                    # przetwarzanie nie nadąża: zaległe okna i tak nie zdążą przed terminem wydania (cisza),
                    # przeskakujemy do najnowszego, żeby dźwięk wrócił
                    skip_to = ((have - self.window_n - look) // self.window_n) * self.window_n
                    if skip_to > ws:
                        self.next_window = skip_to
                        ws, we = skip_to, skip_to + self.window_n
                        if time.monotonic() - last_skip_alarm > 60:
                            last_skip_alarm = time.monotonic()
                            self.alarm("Analiza dźwięku nie nadąża – pominięto zaległe okna (wyjście wyciszone).")
                if have < we + look:
                    raw = None
                else:
                    lo = max(ws - ctx, self.audio_raw_start)
                    raw = self._raw_slice(lo, we + look)
                    pre = ws - lo
            if raw is None:
                time.sleep(0.05)
                continue
            self.next_window = we
            t_win = time.monotonic()
            out = raw.copy()
            if do_mod:
                regions = self._voice_regions(raw, emb)
                for a, b, rep in regions:
                    if rep:
                        continue
                    lo_i, hi_i = max(a - int(0.25 * SR), 0), b
                    try:
                        seg = modify(raw[lo_i:hi_i], SR, self.voice_params["pitch_semitones"],
                                     self.voice_params["formant_ratio"])
                        out[a:b] = seg[a - lo_i:]
                    except Exception as e:
                        out[a:b] = 0.0
                        self.alarm(f"Modyfikacja głosu nie powiodła się – fragment wyciszony ({e}).")
            if do_mute and model is not None:
                try:
                    a16 = to16k(raw)
                    lang, _, _ = model.detect_language(a16)
                    words = model.transcribe(a16, lang, max_new_tokens=128)
                    wl = [{"start": w.start, "end": w.end, "text": w.text, "lang": w.lang} for w in words]
                    hits = pii.detect(wl, self.tun["pii_categories"])
                    ranges = []
                    for h in hits:
                        for wi in h.words:
                            ranges.append((wl[wi]["start"], wl[wi]["end"]))
                    self.words_muted += len({wi for h in hits for wi in h.words
                                             if wl[wi]["end"] > pre / SR and wl[wi]["start"] < (pre + self.window_n) / SR})
                    if ranges:
                        out = apply_beeps(out, SR, ranges, self.tun["beep_hz"], self.tun["beep_dbfs"],
                                          self.tun["beep_margin_s"])
                except Exception as e:
                    self.alarm(f"Rozpoznawanie mowy nie powiodło się – okno wyciszone ({e}).")
                    out[:] = 0.0
            took = time.monotonic() - t_win
            (log.warning if took > settings.live_window_s else log.debug)(
                "Okno dźwięku %.1f s przetworzone w %.2f s", ws / SR, took)
            with self.lock:
                self.audio_out[ws] = out[pre:pre + self.window_n].astype(np.float32)
                for k in [k for k in self.audio_out if k < ws - SR * 30]:
                    del self.audio_out[k]

    def _voice_regions(self, raw: np.ndarray, emb) -> list[tuple[int, int, bool]]:
        """Podział okna na fragmenty ~1,5 s; fragment zgodny z profilem głosu reportera nie jest modyfikowany."""
        n = len(raw)
        if not self.reporter_voice or emb is None:
            return [(0, n, False)]
        step = int(1.5 * SR)
        regions = []
        for a in range(0, n, step):
            b = min(a + step, n)
            e = emb.embed(to16k(raw[a:b]))
            is_rep = e is not None and max(float(np.dot(e, r)) for r in self.reporter_voice) >= 0.5
            regions.append((a, b, is_rep))
        return regions

    # ------------------------------------------------------------ wyjście

    def _start_encoder(self) -> int:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.close()
        w, h = self.size
        venc = (["-c:v", "h264_nvenc", "-preset", "p3", "-tune", "ll", "-rc", "cbr", "-b:v", "6M"] if nvenc_works()
                else ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-b:v", "6M"])
        outs = [f"[f=rtsp:rtsp_transport=tcp:onfail=ignore]{self.output_url}"]
        if self.record:
            outs.append(f"[f=mp4:movflags=+frag_keyframe+empty_moov]{(self.work / 'anon.mp4').as_posix()}")
        cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{self.fps:.3f}", "-i", "-",
               "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", f"tcp://127.0.0.1:{port}?listen=1",
               "-map", "0:v", "-map", "1:a", *venc, "-g", str(int(self.fps * 2)), "-bf", "0", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1", "-f", "tee", "|".join(outs)]
        self.enc_log = open(self.work / "encoder.log", "wb")
        self.ffmpeg = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=self.enc_log, creationflags=NO_WINDOW)
        # FFmpeg otwiera wejścia po kolei (najpierw czyta obraz ze stdin, potem nasłuchuje dźwięku na TCP),
        # dlatego obraz i dźwięk są zapisywane w osobnych wątkach – żaden nie blokuje drugiego
        self.vq: queue.Queue = queue.Queue(maxsize=int(self.fps * 3))
        self.aq: queue.Queue = queue.Queue(maxsize=int(self.fps * 3))
        self.enc_error: str | None = None

        def video_writer():
            try:
                while (data := self.vq.get()) is not None:
                    self.ffmpeg.stdin.write(data)
            except Exception as e:
                self.enc_error = f"zapis obrazu: {e}"

        def audio_writer():
            try:
                deadline = time.monotonic() + 30
                while self.audio_sock is None:
                    try:
                        self.audio_sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                    except OSError:
                        if time.monotonic() > deadline or self.ffmpeg.poll() is not None:
                            raise RuntimeError("koder nie przyjął połączenia dźwięku")
                        time.sleep(0.1)
                while (data := self.aq.get()) is not None:
                    self.audio_sock.sendall(data)
            except Exception as e:
                self.enc_error = f"zapis dźwięku: {e}"

        self.enc_threads = [threading.Thread(target=video_writer, daemon=True, name="live-enc-v"),
                            threading.Thread(target=audio_writer, daemon=True, name="live-enc-a")]
        for t in self.enc_threads:
            t.start()
        return port

    @staticmethod
    def _put(q: queue.Queue, data: bytes) -> bool:
        """Kolejka do kodera; gdy koder nie nadąża, najstarszy element jest odrzucany."""
        try:
            q.put_nowait(data)
            return True
        except queue.Full:
            try:
                q.get_nowait()
            except queue.Empty:
                pass
            q.put_nowait(data)
            return False

    def _output(self) -> None:
        while self.state == "uruchamianie" and not self.stop_ev.is_set():
            time.sleep(0.05)
        if self.stop_ev.is_set():
            return
        self._start_encoder()
        self.out_started = time.time()
        w, h = self.size
        black = np.zeros((h, w, 3), np.uint8)
        period = 1.0 / self.fps
        spf = SR / self.fps
        t0 = time.monotonic()
        k = 0
        audio_pos = None
        acc = 0.0
        last_frame = black
        try:
            while not self.stop_ev.is_set():
                target = t0 + k * period
                now = time.monotonic()
                if target > now:
                    time.sleep(target - now)
                now = time.monotonic()
                # ---- watchdog fail-closed
                lag_video = now - self.analysis_heartbeat
                lag_audio = now - self.audio_heartbeat
                with self.lock:
                    pending = self.analysis_q[0].arrival if self.analysis_q else None
                analysis_lag = (now - pending) if pending else 0.0
                # okno dźwięku (ASR + modyfikacja) liczy się kilka sekund; brak gotowego okna i tak daje ciszę
                broken = (lag_video > VIDEO_STALL_S or lag_audio > settings.live_fail_closed_s
                          or analysis_lag > settings.live_fail_closed_s - 3)
                if broken and not self.fail_closed:
                    self.fail_closed = True
                    self.fail_closed_events += 1
                    why = (f"obraz nie odpowiada od {lag_video:.1f} s" if lag_video > VIDEO_STALL_S
                           else f"dźwięk nie odpowiada od {lag_audio:.1f} s" if lag_audio > settings.live_fail_closed_s
                           else f"zaległość analizy {analysis_lag:.1f} s")
                    self.alarm(f"Fail-closed ({why}) – wyjście zaciemnione.")
                elif not broken and self.fail_closed:
                    self.fail_closed = False
                    self.alarm("Przetwarzanie odzyskało sprawność – wznowiono wydawanie.")
                # ---- obraz: najnowsza klatka, której termin wydania minął
                slot = None
                with self.lock:
                    while self.frames and self.frames[0].arrival + self.delay <= now:
                        slot = self.frames.popleft()
                if slot is not None:
                    if slot.done and not (self.blackout or self.fail_closed):
                        last_frame = self._render(slot)
                    else:
                        last_frame = black
                    self.latencies.append(now - slot.arrival)
                elif self.blackout or self.fail_closed:
                    last_frame = black
                img = last_frame
                if img.shape[1] != w or img.shape[0] != h:
                    img = cv2.resize(img, (w, h))
                if not self._put(self.vq, img.tobytes()) and k % int(self.fps * 5) == 0:
                    self.alarm("Koder transmisji nie nadąża – pominięto klatki.")
                # ---- dźwięk
                acc += spf
                n = int(acc)
                acc -= n
                chunk = np.zeros(n, np.float32)
                if self.audio_t0 is not None and not (self.blackout or self.fail_closed):
                    desired = int((now - self.delay - self.audio_t0) * SR)
                    if audio_pos is None or abs(desired - audio_pos) > SR * 0.3:
                        audio_pos = desired
                    if audio_pos >= 0:
                        chunk = self._audio_slice(audio_pos, n)
                    audio_pos += n
                elif audio_pos is not None:
                    audio_pos += n
                self._put(self.aq, chunk.tobytes())
                self.out_frames += 1
                k += 1
                if time.time() - self.started > settings.live_max_s:
                    self.alarm("Osiągnięto maksymalny czas sesji (30 min).")
                    break
                if self.ffmpeg.poll() is not None or self.enc_error:
                    self.enc_log.flush()
                    tail = (self.work / "encoder.log").read_bytes().decode(errors="ignore")[-300:]
                    raise RuntimeError(f"Koder transmisji zakończył działanie: {self.enc_error or ''} {tail}")
        finally:
            self.stop_ev.set()
            self._close_encoder()

    def _audio_slice(self, pos: int, n: int) -> np.ndarray:
        out = np.zeros(n, np.float32)
        with self.lock:
            ws = (pos // self.window_n) * self.window_n
            filled = 0
            while filled < n:
                block = self.audio_out.get(ws)
                if block is None:
                    break  # okno nie przetworzone – cisza (fail-closed)
                off = pos + filled - ws
                take = min(n - filled, len(block) - off)
                if take <= 0:
                    ws += self.window_n
                    continue
                out[filled:filled + take] = block[off:off + take]
                filled += take
                ws += self.window_n
        return out

    def _close_encoder(self) -> None:
        for q in (getattr(self, "vq", None), getattr(self, "aq", None)):
            if q is not None:
                try:
                    q.put(None, timeout=2)
                except queue.Full:
                    pass
        for t in getattr(self, "enc_threads", []):
            t.join(timeout=5)
        try:
            if self.audio_sock:
                self.audio_sock.close()
        except Exception:
            pass
        if self.ffmpeg:
            try:
                self.ffmpeg.stdin.close()
            except Exception:
                pass
            try:
                self.ffmpeg.wait(timeout=10)
            except Exception:
                self.ffmpeg.kill()
            try:
                self.enc_log.close()
            except Exception:
                pass
        if self.orig_rec:
            try:
                self.orig_rec.stdin.write(b"q")
                self.orig_rec.stdin.flush()
                self.orig_rec.wait(timeout=10)
            except Exception:
                self.orig_rec.kill()

    # ------------------------------------------------------------ status

    def wait(self, timeout: float = 15.0) -> None:
        for t in self.threads:
            t.join(timeout=timeout)
        self.ended = time.time()
        live_active.clear()

    def latency_percentiles(self) -> tuple[int | None, int | None]:
        if not self.latencies:
            return None, None
        arr = np.array(self.latencies) * 1000
        return int(np.percentile(arr, 50)), int(np.percentile(arr, 95))

    def status(self) -> dict:
        from .gpu import gpu_status
        p50, p95 = self.latency_percentiles()
        el = max(time.time() - self.started, 1e-6)
        return {"id": self.id, "state": "zakończona" if self.ended else self.state,
                "error": self.error, "blackout": self.blackout, "fail_closed": self.fail_closed,
                "fail_closed_events": self.fail_closed_events, "elapsed_s": round(el, 1),
                "remaining_s": round(max(settings.live_max_s - el, 0), 0),
                "delay_s": self.delay, "latency_p50_ms": p50, "latency_p95_ms": p95,
                "latency_ms": int(self.latencies[-1] * 1000) if self.latencies else None,
                "fps_in": round(self.in_frames / el, 1), "fps_out": round(self.out_frames / max(time.time() - getattr(self, "out_started", self.started), 1e-6), 1),
                "fps_analysis": round(self.analyzed / el, 1), "active_masks": self.active_masks,
                "manual_masks": [{"id": k, "box": v} for k, v in list(self.manual_masks.items())],
                "reporter_voice": bool(self.reporter_voice), "words_muted": self.words_muted,
                "faces": len(self.face_tracks), "plates": len(self.plate_tracks), "texts": len(self.text_tracks),
                "gpu": gpu_status(), "alarms": list(self.alarms)[-10:], "output_url": self.public_url,
                "size": list(self.size), "fps": self.fps}
