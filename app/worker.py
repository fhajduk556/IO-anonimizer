"""Kolejka zadań i worker GPU (WF-12, WF-13, rozdział 7.9).

Kolejka jest trwała (stan w bazie), więc po restarcie serwera lub awarii workera
zadania są wznawiane. Worker przetwarza jeden plik naraz na GPU.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from cryptography.exceptions import InvalidTag

from .config import settings
from .db import Job, LiveSession, MediaItem, ReporterProfile, Statistics, db_session, get_tunables, now
from .engine import analysis, renderer
from .engine.gpu import RESTART_EXIT_CODE, is_fatal_gpu_error
from .engine.media import MediaError, ProbeInfo, make_proxy
from .engine.plan import empty_plan, plan_stats
from .security import crypto
from .security.audit import audit
from .storage import aad, job_key, load_plan, save_plan, vault_path, workspace

log = logging.getLogger("anon.worker")

# Statusy pliku: przesyłanie, przesłane, odrzucony, w kolejce, analiza, do przeglądu,
# zatwierdzone (w kolejce renderowania), renderowanie, gotowe, błąd, wygasłe
FILE_ACTIVE = ("w kolejce", "analiza", "zatwierdzone", "renderowanie")
GPU_RETRIES = 2


def user_message(e: Exception, status: str) -> str:
    """Komunikat dla redaktora (WF-13); szczegóły techniczne trafiają tylko do logu serwera."""
    if isinstance(e, MediaError):
        return str(e)
    stage = "analizy" if status == "w kolejce" else "renderowania"
    if is_fatal_gpu_error(e):
        return (f"Karta graficzna wielokrotnie przestała odpowiadać podczas {stage} tego pliku. "
                "Spróbuj ponownie później lub zgłoś problem administratorowi.")
    msg = str(e).lower()
    if "out of memory" in msg or "cudaerrormemoryallocation" in msg or "failed to allocate" in msg:
        return f"Za mało pamięci karty graficznej do {stage} tego pliku. Spróbuj ponownie, gdy serwer będzie mniej obciążony."
    if isinstance(e, OSError) and getattr(e, "errno", None) == 28:
        return "Brak miejsca na dysku serwera. Zgłoś problem administratorowi."
    if isinstance(e, InvalidTag):
        return "Nie udało się odszyfrować danych zadania. Zgłoś problem administratorowi."
    return (f"Nieoczekiwany błąd podczas {stage} pliku. Szczegóły zapisano w dzienniku serwera; "
            "spróbuj ponownie lub zgłoś problem administratorowi.")


def info_from_media(m: MediaItem) -> ProbeInfo:
    return ProbeInfo(m.container, m.video_codec, m.width, m.height, m.fps, m.frames, m.duration_s or 0.0,
                     m.has_audio, m.audio_streams or 1)


def refresh_job_status(s, job: Job) -> None:
    if job.status in ("wygasłe",):
        return
    items = [m for m in s.query(MediaItem).filter(MediaItem.job_id == job.id) if m.status != "odrzucony"]
    st = {m.status for m in items}
    if not items:
        return
    if "przesyłanie" in st or "przesłane" in st and job.queued_at is None:
        job.status = "przesłane"
    elif "analiza" in st:
        job.status = "analiza"
    elif "w kolejce" in st:
        job.status = "w kolejce"
    elif "renderowanie" in st or "zatwierdzone" in st:
        job.status = "renderowanie"
    elif "do przeglądu" in st:
        job.status = "do przeglądu"
    elif st <= {"gotowe", "błąd"}:
        job.status = "gotowe" if "gotowe" in st else "błąd"
        if "gotowe" in st and all(m.approved_at for m in items if m.status == "gotowe"):
            job.approved_at = job.approved_at or now()
    elif st == {"błąd"}:
        job.status = "błąd"


def _reporter_embeddings(s, job: Job) -> list[np.ndarray]:
    if not job.reporter_id:
        return []
    rp = s.get(ReporterProfile, job.reporter_id)
    if not rp or not rp.embeddings_path:
        return []
    key = crypto.load_key(s, rp.key_id)
    raw = crypto.read_encrypted_bytes(Path(rp.embeddings_path), key, f"reporter:{rp.id}:emb".encode())
    arr = np.frombuffer(raw, np.float32).reshape(-1, 128)
    return [a for a in arr]


class Worker:
    def __init__(self):
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="gpu-worker", daemon=True)
        self.current: str | None = None

    def start(self) -> None:
        self.recover()
        self.thread.start()

    def recover(self) -> None:
        """Wznowienie zadań przerwanych restartem lub awarią (WF-13, NF-22)."""
        with db_session() as s:
            # walidacja przesłanego pliku działa w wątku żądania – po restarcie trzeba ją powtórzyć
            unvalidated = [m.id for m in s.query(MediaItem).filter(MediaItem.status == "walidacja")]
            for m in s.query(MediaItem).filter(MediaItem.status.in_(("analiza", "renderowanie"))):
                m.status = "w kolejce" if m.status == "analiza" else "zatwierdzone"
                m.progress = 0.0
                audit(s, None, "job.resumed", "media", m.id, stage=m.status)
            # transmisji nie da się wznowić – sesja przerwana restartem zostaje zamknięta
            for job in s.query(Job).filter(Job.kind == "live", Job.status == "analiza"):
                job.status, job.finished_at = "przerwane", now()
                job.expires_at = now() + job.retention_s
                for ls in s.query(LiveSession).filter(LiveSession.job_id == job.id, LiveSession.ended_at.is_(None)):
                    ls.ended_at = now()
                audit(s, None, "live.interrupted", "job", job.id)
        if unvalidated:
            from .api.job_routes import _validate_upload
            for mid in unvalidated:
                threading.Thread(target=_validate_upload, args=(mid,), daemon=True).start()

    def _next(self):
        with db_session() as s:
            q = (s.query(MediaItem, Job).join(Job, Job.id == MediaItem.job_id)
                 .filter(MediaItem.status.in_(("w kolejce", "zatwierdzone")))
                 .order_by(Job.queued_at.asc(), MediaItem.id.asc()))
            row = q.first()
            if not row:
                return None
            m, _ = row
            return m.id, m.status

    def loop(self) -> None:
        while not self.stop.is_set():
            try:
                nxt = self._next()
            except Exception:
                log.exception("Błąd kolejki")
                nxt = None
            if not nxt:
                self.stop.wait(1.0)
                continue
            mid, status = nxt
            self.current = mid
            try:
                if status == "w kolejce":
                    self.analyze(mid)
                else:
                    self.render(mid)
            except crypto.KeyDestroyed:
                log.info("Zadanie wygasło w trakcie przetwarzania: %s", mid)
            except Exception as e:
                log.error("Błąd przetwarzania %s: %s\n%s", mid, e, traceback.format_exc())
                if is_fatal_gpu_error(e) and self._gpu_retry(mid, status):
                    self._restart_process()
                    return
                with db_session() as s:
                    m = s.get(MediaItem, mid)
                    if m and m.status != "wygasłe":
                        m.status, m.error = "błąd", user_message(e, status)[:1000]
                        job = s.get(Job, m.job_id)
                        refresh_job_status(s, job)
                        if job.status == "błąd":
                            job.finished_at = job.finished_at or now()  # od tej chwili liczy się retencja
            finally:
                self.current = None

    # ------------------------------------------------------------ awarie GPU (NF-22)

    def _gpu_retry(self, mid: str, status: str) -> bool:
        """Zwraca True, jeśli plik wrócił do kolejki i należy zrestartować proces."""
        path = settings.data_dir / "gpu_crashes.json"
        try:
            crashes = json.loads(path.read_text())
        except (OSError, ValueError):
            crashes = {}
        crashes[mid] = crashes.get(mid, 0) + 1
        path.write_text(json.dumps(crashes))
        if crashes[mid] > GPU_RETRIES:
            return False
        with db_session() as s:
            m = s.get(MediaItem, mid)
            if not m or m.status == "wygasłe":
                return True
            m.status, m.progress, m.stage, m.error = status, 0.0, None, None
            refresh_job_status(s, s.get(Job, m.job_id))
            audit(s, None, "job.gpu_failure", "media", mid, attempt=crashes[mid])
        return True

    def _restart_process(self) -> None:
        log.critical("Krytyczny błąd karty graficznej – restart procesu serwera (zadania zostaną wznowione).")
        self.stop.set()
        try:
            from .api import live_routes
            runner = live_routes._active()
            if runner is not None:
                runner.alarm("Awaria karty graficznej – sesja zakończona.")
                runner.stop()
                time.sleep(1.0)
        except Exception:
            log.exception("Nie udało się zamknąć sesji transmisji")
        logging.shutdown()
        os._exit(RESTART_EXIT_CODE)

    # ------------------------------------------------------------ etapy

    def _progress(self, mid: str, base: float, span: float, t_start: float):
        last = [0.0]

        def cb(frac: float, stage: str | None = None) -> None:
            t = time.time()
            if t - last[0] < 1.0 and frac < 1.0:
                return
            last[0] = t
            p = base + span * max(0.0, min(frac, 1.0))
            with db_session() as s:
                m = s.get(MediaItem, mid)
                if not m or m.status == "wygasłe":
                    raise crypto.KeyDestroyed(mid)
                m.progress = round(p * 100, 1)
                if stage:
                    m.stage = stage
                el = t - t_start
                m.eta_s = round(el / p - el, 0) if p > 0.02 else None
        return cb

    def analyze(self, mid: str) -> None:
        t_start = time.time()
        with db_session() as s:
            m = s.get(MediaItem, mid)
            job = s.get(Job, m.job_id)
            m.status, m.stage, m.progress, m.error = "analiza", "przygotowanie", 0.0, None
            m.analysis_started = t_start
            refresh_job_status(s, job)
            key = job_key(s, job)
            cfg = dict(job.config)
            tun = get_tunables(s)
            embs = _reporter_embeddings(s, job)
            info = info_from_media(m)
            orig = Path(m.original_path)
            proxy_dst = vault_path(m, "proxy")
            a_orig, a_proxy = aad(m, "orig"), aad(m, "proxy")
            reporter_id = job.reporter_id
        is_video = info.container != "mp3"
        with workspace(f"a-{mid[:8]}") as work:
            src = work / f"src.{info.container}"
            crypto.decrypt_to_file(orig, src, key, a_orig)
            prog = self._progress(mid, 0.0, 1.0, t_start)
            prog(0.01, "podgląd")
            proxy = work / "proxy.mp4"
            make_proxy(src, proxy, is_video)
            crypto.encrypt_file(proxy, proxy_dst, key, a_proxy)
            proxy.unlink(missing_ok=True)

            plan = empty_plan(info, cfg)
            plan["reporter"]["profile_id"] = reporter_id
            vstats = {"analyzed_frames": 0, "image_analysis_s": 0.0}
            voice = cfg.get("voice", {})
            do_audio = info.has_audio and bool(voice.get("mute_pii") or voice.get("modify"))
            do_video = is_video and bool(cfg.get("face") or cfg.get("txt", {}).get("plates")
                                         or cfg.get("txt", {}).get("other"))
            # obraz i dźwięk analizowane równolegle; dźwięk czeka na ścieżki twarzy tylko przy
            # proponowaniu głosu reportera
            wv = (0.55 if do_audio else 0.95) if do_video else 0.0
            wa = 0.95 - wv if do_audio else 0.0
            overall = self._progress(mid, 0.03, 1.0, t_start)
            parts, plock = {"v": 0.0, "a": 0.0}, threading.Lock()

            def part(name: str):
                def cb(frac: float, stage: str | None = None) -> None:
                    with plock:
                        parts[name] = max(0.0, min(frac, 1.0))
                        total = parts["v"] * wv + parts["a"] * wa
                    overall(total, stage)
                return cb

            tracks_ready = threading.Event()
            audio_future = None
            pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audio")
            try:
                if do_audio:
                    def tracks_when_ready() -> list[dict]:
                        tracks_ready.wait()
                        return plan["tracks"]
                    audio_future = pool.submit(analysis.analyze_audio, src, info, cfg, tun, tracks_when_ready,
                                               work, part("a"))
                try:
                    if do_video:
                        tracks, vstats = analysis.analyze_video(src, info, cfg, tun, embs, part("v"), settings)
                        plan["tracks"] = tracks
                        if embs and not any(t["state"] == "reporter" for t in tracks):
                            plan["flags"].append({"type": "reporter_not_found", "t": 0})
                finally:
                    tracks_ready.set()
                res = audio_future.result() if audio_future else None
            finally:
                pool.shutdown(wait=True)
            if res is not None:
                plan["turns"] = res["turns"]
                plan["words"] = res["words"]
                plan["mute"] = res["mute"]
                plan["speakers"] = res["speakers"]
                plan["flags"] += res["flags"]
                plan["default_voice"] = res["default_voice"]
                # WF-30: głos reportera pozostaje zmodyfikowany, dopóki redaktor nie potwierdzi propozycji
                plan["reporter"]["proposed_speaker"] = res["proposed_speaker"]
        t_end = time.time()
        with db_session() as s:
            m = s.get(MediaItem, mid)
            if m is None or m.status == "wygasłe":
                # zadanie wygasło w trakcie analizy – katalog sejfu mógł już zostać usunięty
                crypto.secure_delete(proxy_dst)
                return
            job = s.get(Job, m.job_id)
            save_plan(s, m, plan, key)
            m.proxy_path = str(proxy_dst)
            m.analysis_finished = t_end
            m.analyzed_frames = vstats["analyzed_frames"]
            m.image_analysis_s = vstats["image_analysis_s"]
            m.status, m.stage, m.progress, m.eta_s = "do przeglądu", None, 100.0, None
            refresh_job_status(s, job)
            # retencja liczona od zakończenia analizy (rozdział 7.9)
            job.expires_at = max(job.expires_at or 0, t_end + job.retention_s)
            audit(s, None, "job.analyzed", "media", m.id, seconds=round(t_end - t_start, 1))

    def render(self, mid: str) -> None:
        t_start = time.time()
        with db_session() as s:
            m = s.get(MediaItem, mid)
            job = s.get(Job, m.job_id)
            m.status, m.stage, m.progress, m.error = "renderowanie", "dźwięk", 0.0, None
            refresh_job_status(s, job)
            key = job_key(s, job)
            plan = load_plan(s, m, key)
            tun = get_tunables(s)
            info = info_from_media(m)
            orig = Path(m.original_path)
            a_orig, a_res = aad(m, "orig"), aad(m, "result")
            res_dst = vault_path(m, "result")
            size_in = m.size_bytes
        prog = self._progress(mid, 0.0, 1.0, t_start)
        is_video = info.container != "mp3"
        with workspace(f"r-{mid[:8]}") as work:
            src = work / f"src.{info.container}"
            crypto.decrypt_to_file(orig, src, key, a_orig)
            wav, failed = (renderer.render_audio(src, plan, info, tun, work) if info.has_audio else (None, []))
            prog(0.1, "obraz" if is_video else "kodowanie")
            out = work / f"out.{info.container}"
            if is_video:
                rp = self._progress(mid, 0.1, 0.75, t_start)
                renderer.render_video(src, out, plan, info, tun, wav, lambda f: rp(f, "obraz"))
            else:
                renderer.render_mp3(wav, out)
            prog(0.86, "weryfikacja")
            try:
                residual = renderer.verify_output(out, plan, info, tun, work)
            except Exception as e:
                log.warning("Weryfikacja zwrotna nie powiodła się: %s", e)
                residual = []
            prog(0.95, "szyfrowanie")
            size_out = out.stat().st_size
            crypto.encrypt_file(out, res_dst, key, a_res)
        t_end = time.time()
        with db_session() as s:
            m = s.get(MediaItem, mid)
            if m is None or m.status == "wygasłe":
                crypto.secure_delete(res_dst)
                return
            job = s.get(Job, m.job_id)
            plan["flags"] = [f for f in plan["flags"] if not f.get("type", "").startswith("residual")]
            plan["flags"] += residual
            for a, b in failed:
                plan["flags"].append({"type": "voice_failed", "start": a, "end": b})
            save_plan(s, m, plan, key)
            m.result_path = str(res_dst)
            m.render_finished = t_end
            m.status, m.stage, m.progress, m.eta_s = "gotowe", None, 100.0, None
            refresh_job_status(s, job)
            self._stats(s, job, m, plan, size_in, size_out, t_end, t_end - t_start)
            audit(s, None, "job.rendered", "media", m.id, residual=len(residual))

    @staticmethod
    def _stats(s, job: Job, m: MediaItem, plan: dict, size_in: int, size_out: int, t_end: float,
               render_s: float) -> None:
        """Czas przetwarzania = analiza + renderowanie, bez oczekiwania w kolejce i przeglądu (7.7)."""
        st = plan_stats(plan)
        analysis_s = (m.analysis_finished - m.analysis_started) if m.analysis_started and m.analysis_finished else 0.0
        process_s = analysis_s + render_s
        row = s.query(Statistics).filter(Statistics.media_id == m.id).first()
        if row is None:
            idx = s.query(Statistics).filter(Statistics.owner_id == job.owner_id).count() + 1
            row = Statistics(media_id=m.id, owner_id=job.owner_id, kind="file",
                             label=f"Plik {idx:04d} ({m.container.upper()})")
            s.add(row)
        row.words_muted = st["words_muted"]
        row.faces, row.plates, row.text_regions = st["faces"], st["plates"], st["text_regions"]
        row.voices_modified = st["voices_modified"]
        row.process_s = round(process_s, 2)
        row.rtf = round(process_s / m.duration_s, 3) if m.duration_s else 0.0
        row.avg_fps = round(m.analyzed_frames / m.image_analysis_s, 2) if m.image_analysis_s else 0.0
        row.bytes_in, row.bytes_out = size_in, size_out
        row.duration_s = m.duration_s or 0.0
        row.frames = m.frames or 0
        row.created_at = t_end


worker = Worker()


def plan_json_size(plan: dict) -> int:
    return len(json.dumps(plan))
