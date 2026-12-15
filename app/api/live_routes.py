"""Konsola transmisji na żywo (WF-40..WF-48). Jednocześnie działa jedna sesja."""
from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..db import Job, LiveSession, MediaItem, ReporterProfile, Statistics, User, db_session, get_db, get_tunables, now
from ..engine.live import LiveSessionRunner
from ..security import auth, crypto
from ..security.audit import audit
from ..storage import aad, vault_path
from ..worker import _reporter_embeddings
from .job_routes import MIME, any_enabled, normalize_config, stream_encrypted

log = logging.getLogger("anon.live.api")
router = APIRouter(prefix="/api/live", tags=["live"])
editor = auth.require_role("redaktor")

_lock = threading.Lock()
_runner: LiveSessionRunner | None = None
_owner: str | None = None


class StartIn(BaseModel):
    url: str
    username: str = ""
    password: str = ""
    config: dict
    reporter_id: str | None = None
    record: bool = True


class MaskIn(BaseModel):
    x: float
    y: float
    w: float
    h: float


def _active() -> LiveSessionRunner | None:
    return _runner if _runner and not _runner.ended else None


def _mine(user: User) -> LiveSessionRunner:
    r = _active()
    if not r or _owner != user.id:
        raise HTTPException(404, "Brak aktywnej sesji transmisji.")
    return r


def _finalize(runner: LiveSessionRunner, owner_id: str) -> None:
    runner.wait()
    p50, p95 = runner.latency_percentiles()
    work = runner.work
    try:
        with db_session() as s:
            job = s.get(Job, runner.job_id)
            ls = s.query(LiveSession).filter(LiveSession.id == runner.id).first()
            key = crypto.load_key(s, job.key_id)
            ls.ended_at = now()
            ls.blackout = runner.blackout
            ls.fail_closed_events = runner.fail_closed_events
            ls.latency_p50_ms, ls.latency_p95_ms = p50, p95
            bytes_out = 0
            anon = work / "anon.mp4"
            if runner.record and anon.exists() and anon.stat().st_size > 0:
                m = MediaItem(job_id=job.id, container="mp4", status="gotowe", original_name_enc=b"",
                              size_bytes=anon.stat().st_size, width=runner.size[0], height=runner.size[1],
                              fps=runner.fps, duration_s=time.time() - runner.started, approved_at=now(),
                              approved_by=owner_id, stage="zapis")
                s.add(m)
                s.flush()
                m.original_name_enc = crypto.encrypt_bytes(key, b"transmisja.mp4", aad(m, "name"))
                bytes_out = anon.stat().st_size
                crypto.encrypt_file(anon, vault_path(m, "result"), key, aad(m, "result"))
                m.result_path = str(vault_path(m, "result"))
                segs = sorted((work / "orig").glob("seg_*.mp4")) if (work / "orig").exists() else []
                for i, seg in enumerate(segs):
                    o = MediaItem(job_id=job.id, container="mp4", status="oryginał", original_name_enc=b"",
                                  size_bytes=seg.stat().st_size, stage="segment")
                    s.add(o)
                    s.flush()
                    o.original_name_enc = crypto.encrypt_bytes(key, f"oryginal_{i:03d}.mp4".encode(), aad(o, "name"))
                    crypto.encrypt_file(seg, vault_path(o, "orig"), key, aad(o, "orig"))
                    o.original_path = str(vault_path(o, "orig"))
                ls.record_path = m.result_path
            el = max(time.time() - runner.started, 1e-6)
            idx = s.query(Statistics).filter(Statistics.owner_id == owner_id, Statistics.kind == "live").count() + 1
            s.add(Statistics(live_id=ls.id, owner_id=owner_id, kind="live", label=f"Sesja {idx:04d}",
                             words_muted=runner.words_muted, faces=len(runner.face_tracks),
                             plates=len(runner.plate_tracks), text_regions=len(runner.text_tracks),
                             voices_modified=1 if runner.cfg.get("voice", {}).get("modify") else 0,
                             process_s=round(el, 1), rtf=1.0, avg_fps=round(runner.analyzed / el, 1),
                             bytes_in=runner.bytes_in, bytes_out=bytes_out, duration_s=round(el, 1),
                             frames=runner.in_frames))
            job.status = "gotowe"
            job.finished_at = now()
            job.expires_at = now() + job.retention_s
            audit(s, owner_id, "live.ended", "live", ls.id, fail_closed=runner.fail_closed_events,
                  p95_ms=p95, error=runner.error)
    except Exception:
        log.exception("Zamykanie sesji")
        # bez tego zadanie zostałoby w stanie „analiza” bez terminu retencji
        try:
            with db_session() as s:
                job = s.get(Job, runner.job_id)
                for ls in s.query(LiveSession).filter(LiveSession.job_id == runner.job_id,
                                                      LiveSession.ended_at.is_(None)):
                    ls.ended_at = now()
                if job and job.status != "wygasłe":
                    job.status, job.finished_at = "przerwane", now()
                    job.expires_at = now() + job.retention_s
                    audit(s, owner_id, "live.finalize_failed", "job", job.id)
        except Exception:
            log.exception("Oznaczanie przerwanej sesji")
    finally:
        shutil.rmtree(work, ignore_errors=True)


@router.post("/start")
def start(body: StartIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    global _runner, _owner
    from ..engine.warmup import ready
    if not ready.is_set():
        raise HTTPException(503, "Modele są jeszcze wczytywane (do ok. minuty po uruchomieniu serwera). Spróbuj za chwilę.")
    url = body.url.strip()
    if not url.lower().startswith("rtsp://"):
        raise HTTPException(400, "Adres źródła musi zaczynać się od rtsp://")
    cfg = normalize_config(body.config)
    if not any_enabled(cfg, True):
        raise HTTPException(400, "Zaznacz co najmniej jedno pole: FACE, TXT lub VOICE.")
    if body.reporter_id and not s.get(ReporterProfile, body.reporter_id):
        raise HTTPException(400, "Wybrany profil reportera nie istnieje.")
    with _lock:
        if _active():
            raise HTTPException(409, "Trwa już inna sesja transmisji. Jednocześnie może działać jedna.")
        if body.username:
            from urllib.parse import quote
            url = url.replace("rtsp://", f"rtsp://{quote(body.username, safe='')}:{quote(body.password, safe='')}@", 1)
        tun = get_tunables(s)
        key = crypto.create_key(s)
        job = Job(owner_id=user.id, kind="live", config=cfg, reporter_id=body.reporter_id or None, status="analiza",
                  retention_s=int(tun["retention_live_s"]), key_id=key.key_id, queued_at=now())
        s.add(job)
        s.flush()
        dek = crypto.load_key(s, key.key_id)
        ls = LiveSession(job_id=job.id, source_url_enc=crypto.encrypt_bytes(dek, url.encode(), f"live:{job.id}".encode()))
        s.add(ls)
        s.flush()
        embs = _reporter_embeddings(s, job)
        work = settings.work_dir / f"live-{uuid.uuid4().hex[:8]}"
        work.mkdir(parents=True, exist_ok=True)
        runner = LiveSessionRunner(ls.id, job.id, url, cfg, tun, embs, body.record, work)
        audit(s, user.id, "live.started", "live", ls.id, config=cfg, record=body.record)
        s.commit()
        runner.start()
        _runner, _owner = runner, user.id

        def watch():
            runner.stop_ev.wait()
            _finalize(runner, user.id)
        threading.Thread(target=watch, daemon=True).start()
    return runner.status()


@router.get("/status")
def status(user: User = Depends(editor)):
    r = _runner
    if not r or _owner != user.id:
        return {"active": False, "busy": bool(_active())}
    return {"active": not r.ended and not r.stop_ev.is_set(), **r.status()}


@router.post("/stop")
def stop(user: User = Depends(editor)):
    r = _mine(user)
    r.stop()
    return {"ok": True}


class BlackoutIn(BaseModel):
    on: bool


@router.post("/blackout")
def blackout(body: BlackoutIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    r = _mine(user)
    r.set_blackout(body.on)
    audit(s, user.id, "live.blackout_on" if body.on else "live.blackout_off", "live", r.id)
    return {"blackout": r.blackout}


@router.post("/reporter-voice")
def reporter_voice(user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    r = _mine(user)
    if not r.cfg.get("voice", {}).get("modify"):
        raise HTTPException(400, "Modyfikacja głosu jest wyłączona w tej sesji.")
    if not r.mark_reporter_voice():
        raise HTTPException(400, "Za mało mowy w ostatnich sekundach. Spróbuj podczas wypowiedzi reportera.")
    audit(s, user.id, "live.reporter_voice", "live", r.id)
    return {"ok": True}


@router.post("/masks")
def add_mask(body: MaskIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    r = _mine(user)
    vals = [min(max(v, 0.0), 1.0) for v in (body.x, body.y, body.w, body.h)]
    mid = r.add_mask(*vals)
    audit(s, user.id, "live.manual_mask", "live", r.id)
    return {"id": mid}


@router.delete("/masks/{mid}")
def del_mask(mid: str, user: User = Depends(editor)):
    _mine(user).remove_mask(mid)
    return {"ok": True}


@router.get("/preview.jpg")
def preview(user: User = Depends(editor)):
    r = _mine(user)
    if not r.preview_jpeg:
        raise HTTPException(404, "Podgląd niedostępny.")
    return Response(r.preview_jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/history")
def history(user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    out = []
    for j in s.query(Job).filter(Job.owner_id == user.id, Job.kind == "live").order_by(Job.created_at.desc()).limit(50):
        ls = s.query(LiveSession).filter(LiveSession.job_id == j.id).first()
        rec = s.query(MediaItem).filter(MediaItem.job_id == j.id, MediaItem.result_path.isnot(None)).first()
        out.append({"job_id": j.id, "status": j.status, "started_at": ls.started_at if ls else j.created_at,
                    "ended_at": ls.ended_at if ls else None, "p95_ms": ls.latency_p95_ms if ls else None,
                    "fail_closed_events": ls.fail_closed_events if ls else 0, "expires_at": j.expires_at,
                    "recording": rec.id if rec and j.status != "wygasłe" else None})
    return out


@router.get("/recording/{mid}")
def recording(mid: str, request: Request, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m = s.get(MediaItem, mid)
    job = s.get(Job, m.job_id) if m else None
    if not m or not job or job.owner_id != user.id or job.kind != "live" or not m.result_path:
        raise HTTPException(404, "Nie znaleziono zapisu.")
    if job.status == "wygasłe":
        raise HTTPException(410, "Zapis wygasł.")
    key = crypto.load_key(s, job.key_id)
    audit(s, user.id, "live.recording_downloaded", "media", m.id)
    return stream_encrypted(request, Path(m.result_path), key, aad(m, "result"), MIME["mp4"], "transmisja_anonim.mp4")
