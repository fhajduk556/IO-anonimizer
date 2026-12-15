"""Zadania plikowe: przesyłanie wznawialne, walidacja, kolejka, przegląd, zatwierdzenie, pobranie (WF-09..WF-17, WF-33..WF-39)."""
from __future__ import annotations

import copy
import logging
import re
import threading
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..config import settings
from ..db import Job, MediaItem, ReporterProfile, User, db_session, get_db, get_tunables, now
from ..engine.media import MediaError, probe
from ..engine.plan import assign_pseudonyms, review_items, TRACK_STATES
from ..retention import expire_job, retention
from ..security import auth, crypto
from ..security.audit import audit
from ..storage import aad, job_key, load_plan, original_name, save_plan, vault_path, workspace
from ..worker import refresh_job_status

log = logging.getLogger("anon.jobs")
router = APIRouter(tags=["jobs"])
editor = auth.require_role("redaktor")
ALLOWED_EXT = ("mp4", "mov", "mp3")
MIME = {"mp4": "video/mp4", "mov": "video/quicktime", "mp3": "audio/mpeg"}


# ------------------------------------------------------------------ pomocnicze

def own_job(s: Session, jid: str, user: User) -> Job:
    job = s.get(Job, jid)
    if not job or job.owner_id != user.id or job.kind != "file":
        raise HTTPException(404, "Nie znaleziono zadania.")
    return job


def own_media(s: Session, mid: str, user: User) -> tuple[MediaItem, Job]:
    m = s.get(MediaItem, mid)
    if not m:
        raise HTTPException(404, "Nie znaleziono pliku.")
    job = s.get(Job, m.job_id)
    if not job or job.owner_id != user.id:
        raise HTTPException(404, "Nie znaleziono pliku.")
    if job.status == "wygasłe" or m.status == "wygasłe":
        raise HTTPException(410, "Zadanie wygasło – dane zostały usunięte.")
    return m, job


def media_out(s: Session, m: MediaItem, key: bytes | None) -> dict:
    name = None
    if key is not None:
        try:
            name = original_name(s, m, key)
        except Exception:
            name = None
    return {"id": m.id, "name": name, "container": m.container, "video_codec": m.video_codec,
            "width": m.width, "height": m.height, "fps": m.fps, "duration_s": m.duration_s, "frames": m.frames,
            "size_bytes": m.size_bytes, "received_bytes": m.received_bytes, "status": m.status, "stage": m.stage,
            "progress": m.progress, "eta_s": m.eta_s, "error": m.error, "approved_at": m.approved_at,
            "has_result": bool(m.result_path), "has_audio": m.has_audio}


def job_out(s: Session, job: Job) -> dict:
    try:
        key = job_key(s, job) if job.status != "wygasłe" else None
    except crypto.KeyDestroyed:
        key = None
    items = s.query(MediaItem).filter(MediaItem.job_id == job.id).order_by(MediaItem.id).all()
    rp = s.get(ReporterProfile, job.reporter_id) if job.reporter_id else None
    return {"id": job.id, "status": job.status, "config": job.config, "reporter": rp.name if rp else None,
            "reporter_id": job.reporter_id, "created_at": job.created_at, "expires_at": job.expires_at,
            "retention_s": job.retention_s, "files": [media_out(s, m, key) for m in items]}


def normalize_config(cfg) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    txt = cfg.get("txt") if isinstance(cfg.get("txt"), dict) else {}
    voice = cfg.get("voice") if isinstance(cfg.get("voice"), dict) else {}
    return {"face": bool(cfg.get("face")),
            "txt": {"plates": bool(txt.get("plates")), "other": bool(txt.get("other"))},
            "voice": {"mute_pii": bool(voice.get("mute_pii")), "modify": bool(voice.get("modify"))},
            "show_pseudonyms": bool(cfg.get("show_pseudonyms"))}


def any_enabled(cfg: dict, video: bool) -> bool:
    v = cfg["voice"]["mute_pii"] or cfg["voice"]["modify"]
    i = cfg["face"] or cfg["txt"]["plates"] or cfg["txt"]["other"]
    return v or (video and i)


# ------------------------------------------------------------------ zadania

class FileIn(BaseModel):
    name: str
    size: int


class StartIn(BaseModel):
    config: dict
    reporter_id: str | None = None


@router.post("/api/jobs")
def create_job(user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    tun = get_tunables(s)
    key = crypto.create_key(s)
    job = Job(owner_id=user.id, kind="file", config={}, status="przesłane",
              retention_s=int(tun["retention_files_s"]), key_id=key.key_id)
    s.add(job)
    s.flush()
    audit(s, user.id, "job.created", "job", job.id)
    return job_out(s, job)


@router.get("/api/jobs/defaults")
def job_defaults(user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    """Wartości pokazywane przed utworzeniem zadania (np. czas retencji ustawiony przez administratora)."""
    return {"retention_s": int(get_tunables(s)["retention_files_s"])}


@router.get("/api/jobs")
def list_jobs(user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    jobs = s.query(Job).filter(Job.owner_id == user.id, Job.kind == "file").order_by(Job.created_at.desc()).limit(200)
    return [job_out(s, j) for j in jobs]


@router.get("/api/jobs/{jid}")
def get_job(jid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    return job_out(s, own_job(s, jid, user))


@router.delete("/api/jobs/{jid}")
def delete_job(jid: str, user: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    job = s.get(Job, jid)
    if not job or (job.owner_id != user.id and user.role != "admin"):
        raise HTTPException(404, "Nie znaleziono zadania.")
    if job.status != "wygasłe":
        expire_job(s, job, user.id, "deleted")
        retention.request_purge(job.id)
    return {"ok": True}


@router.post("/api/jobs/{jid}/files")
def add_file(jid: str, body: FileIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    job = own_job(s, jid, user)
    if job.queued_at:
        raise HTTPException(400, "Przetwarzanie zostało już rozpoczęte.")
    count = s.query(MediaItem).filter(MediaItem.job_id == jid, MediaItem.status != "odrzucony").count()
    if count >= settings.max_files_per_job:
        raise HTTPException(400, "Zadanie może zawierać najwyżej 10 plików.")
    ext = Path(body.name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, "Nieobsługiwany format pliku. Dozwolone: MP4, MOV, MP3.")
    if body.size <= 0 or body.size >= settings.max_size_bytes:  # rozdział 7.3: rozmiar < 20 GiB
        raise HTTPException(400, "Plik jest pusty albo ma 20 GB lub więcej.")
    key = job_key(s, job)
    m = MediaItem(job_id=jid, size_bytes=body.size, container=ext, status="przesyłanie", original_name_enc=b"")
    s.add(m)
    s.flush()
    m.original_name_enc = crypto.encrypt_bytes(key, body.name[:255].encode(), aad(m, "name"))
    m.original_path = str(vault_path(m, "orig"))
    return {"id": m.id, "chunk_size": settings.upload_chunk, "received_bytes": 0}


@router.delete("/api/media/{mid}")
def delete_media(mid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    """Usunięcie pliku z zadania przed rozpoczęciem przetwarzania (WF-09)."""
    m, job = own_media(s, mid, user)
    if job.queued_at:
        raise HTTPException(409, "Przetwarzanie zostało już rozpoczęte – usuń całe zadanie.")
    crypto.secure_delete(m.original_path)
    s.delete(m)
    s.flush()
    audit(s, user.id, "job.file_removed", "media", mid)
    refresh_job_status(s, job)
    return {"ok": True}


@router.get("/api/media/{mid}/upload")
def upload_status(mid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, _ = own_media(s, mid, user)
    return {"received_bytes": m.received_bytes, "size_bytes": m.size_bytes, "status": m.status,
            "chunk_size": settings.upload_chunk}


def _validate_upload(mid: str) -> None:
    """Walidacja po stronie serwera: sygnatura + ffprobe (WF-10). Wykonywana w tle."""
    with db_session() as s:
        m = s.get(MediaItem, mid)
        job = s.get(Job, m.job_id)
        key = job_key(s, job)
        path, a, ext = Path(m.original_path), aad(m, "orig"), m.container
    error, info = None, None
    try:
        with workspace(f"v-{mid[:8]}") as work:
            plain = work / f"check.{ext}"
            crypto.decrypt_to_file(path, plain, key, a)
            info = probe(plain, ext)
    except MediaError as e:
        error = str(e)
    except crypto.KeyDestroyed:
        return
    except Exception as e:
        log.exception("Walidacja %s: %s", mid, e)
        error = "Nie udało się zweryfikować pliku – może być uszkodzony. Szczegóły zapisano w dzienniku serwera."
    with db_session() as s:
        m = s.get(MediaItem, mid)
        if m is None or m.status == "wygasłe":
            return
        if error:
            m.status, m.error = "odrzucony", error
            crypto.secure_delete(m.original_path)
            m.original_path = None
        else:
            m.status = "przesłane"
            m.container, m.video_codec = info.container, info.video_codec
            m.width, m.height, m.fps, m.frames = info.width, info.height, info.fps, info.frames
            m.duration_s, m.has_audio, m.audio_streams = info.duration_s, info.has_audio, info.audio_streams
            if info.vfr:
                m.error = None
        refresh_job_status(s, s.get(Job, m.job_id))


@router.put("/api/media/{mid}/upload")
async def upload_chunk(mid: str, offset: int, request: Request, user: User = Depends(editor),
                       s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if m.status != "przesyłanie":
        raise HTTPException(409, "Plik został już przesłany.")
    if offset != m.received_bytes:
        raise HTTPException(409, {"message": "Nieprawidłowe przesunięcie.", "received_bytes": m.received_bytes})
    data = await request.body()
    if not data or len(data) > settings.upload_chunk:
        raise HTTPException(400, "Nieprawidłowy rozmiar fragmentu.")
    final = offset + len(data) == m.size_bytes
    if offset + len(data) > m.size_bytes or (not final and len(data) % crypto.SEG):
        raise HTTPException(400, "Fragmenty (poza ostatnim) muszą mieć rozmiar będący wielokrotnością 1 MiB.")
    key = job_key(s, job)
    path = Path(m.original_path)
    if offset == 0:
        w = crypto.SegmentWriter(path, key, aad(m, "orig"))
    else:
        crypto.truncate_to(path, offset)
        w = crypto.SegmentWriter(path, key, aad(m, "orig"), append=True)
    with w:
        w.write(data)
    m.received_bytes = offset + len(data)
    if final:
        m.status = "walidacja"
        audit(s, user.id, "job.file_uploaded", "media", m.id, size=m.size_bytes)
        s.commit()
        threading.Thread(target=_validate_upload, args=(mid,), daemon=True).start()
    return {"received_bytes": m.received_bytes, "status": m.status}


@router.post("/api/jobs/{jid}/start")
def start_job(jid: str, body: StartIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    job = own_job(s, jid, user)
    if job.queued_at:
        raise HTTPException(400, "Przetwarzanie zostało już rozpoczęte.")
    items = s.query(MediaItem).filter(MediaItem.job_id == jid).all()
    pending = [m for m in items if m.status in ("przesyłanie", "walidacja")]
    if pending:
        raise HTTPException(400, "Poczekaj na zakończenie przesyłania i weryfikacji wszystkich plików.")
    valid = [m for m in items if m.status == "przesłane"]
    if not valid:
        raise HTTPException(400, "Brak poprawnych plików do przetworzenia.")
    cfg = normalize_config(body.config)
    has_video = any(m.container != "mp3" for m in valid)
    if not any_enabled(cfg, has_video):
        raise HTTPException(400, "Zaznacz co najmniej jedno pole: FACE, TXT lub VOICE.")
    if body.reporter_id and not s.get(ReporterProfile, body.reporter_id):
        raise HTTPException(400, "Wybrany profil reportera nie istnieje.")
    job.config = cfg
    job.reporter_id = body.reporter_id or None
    job.queued_at = now()
    job.status = "w kolejce"
    for m in valid:
        m.status, m.progress = "w kolejce", 0.0
    audit(s, user.id, "job.started", "job", job.id, config=cfg, reporter=bool(job.reporter_id), files=len(valid))
    return job_out(s, job)


# ------------------------------------------------------------------ przegląd

@router.get("/api/media/{mid}/plan")
def get_plan(mid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if not m.plan_path:
        raise HTTPException(409, "Analiza nie została jeszcze zakończona.")
    key = job_key(s, job)
    plan = load_plan(s, m, key)
    return {"plan": plan, "review": review_items(plan), "media": media_out(s, m, key),
            "job": {"id": job.id, "expires_at": job.expires_at, "reporter_id": job.reporter_id},
            "plan_version": m.plan_version}


def _sanitize(plan: dict, old: dict) -> dict:
    """Edytor może zmieniać tylko plan; pola techniczne pochodzą z wersji serwera."""
    new = copy.deepcopy(old)
    tracks = []
    for t in plan.get("tracks", []):
        if t.get("state") not in TRACK_STATES or t.get("type") not in ("face", "plate", "text"):
            raise HTTPException(400, "Nieprawidłowy stan lub typ ścieżki.")
        kfs = []
        for k in t.get("keyframes", []):
            box = [float(v) for v in k["box"]][:4]
            if len(box) != 4 or box[2] <= 0 or box[3] <= 0:
                raise HTTPException(400, "Nieprawidłowy prostokąt maski.")
            kfs.append({"t": float(k["t"]), "box": box})
        kfs.sort(key=lambda k: k["t"])
        item = {"id": str(t["id"])[:40], "pseudonym": str(t.get("pseudonym", ""))[:40], "type": t["type"],
                "state": t["state"], "source": "manual" if t.get("source") == "manual" else "auto",
                "conf": float(t.get("conf", 1.0)), "review": bool(t.get("review")),
                "resolved": bool(t.get("resolved")), "keyframes": kfs}
        for f in ("reporter_sim", "review_reason"):
            if f in t:
                item[f] = t[f]
        if item["source"] == "manual":
            item["start"], item["end"] = float(t.get("start", kfs[0]["t"] if kfs else 0)), float(t.get("end", 0))
            item["track_auto"] = bool(t.get("track_auto"))
        if not kfs:
            continue
        tracks.append(item)
    new["tracks"] = tracks
    mute = []
    for e in plan.get("mute", []):
        s_, e_ = float(e["start"]), float(e["end"])
        if e_ <= s_:
            continue
        mute.append({"w": e.get("w"), "start": s_, "end": e_, "text": str(e.get("text", ""))[:200],
                     "category": str(e.get("category", "ręczne"))[:40], "speaker": e.get("speaker"),
                     "state": "muted" if e.get("state") == "muted" else "unmuted",
                     "source": "manual" if e.get("source") == "manual" else "auto",
                     "review": bool(e.get("review")), "resolved": bool(e.get("resolved"))})
    new["mute"] = sorted(mute, key=lambda x: x["start"])
    roles = {sp["id"]: sp for sp in new["speakers"]}
    for sp in plan.get("speakers", []):
        if sp.get("id") in roles and sp.get("role") in ("reporter", "other"):
            roles[sp["id"]]["role"] = sp["role"]
    rep = [sid for sid, sp in roles.items() if sp["role"] == "reporter"]
    new["reporter"]["speaker"] = rep[0] if rep else None
    new["reporter"]["speaker_confirmed"] = bool(plan.get("reporter", {}).get("speaker_confirmed"))
    for i, f in enumerate(plan.get("flags", [])):
        if i < len(new["flags"]):
            new["flags"][i]["resolved"] = bool(f.get("resolved"))
    new["config"]["show_pseudonyms"] = bool(plan.get("config", {}).get("show_pseudonyms"))
    assign_pseudonyms(new["tracks"])
    return new


@router.put("/api/media/{mid}/plan")
def put_plan(mid: str, body: dict, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if m.status not in ("do przeglądu", "gotowe", "błąd") or not m.plan_path:
        raise HTTPException(409, "Plan nie może być teraz edytowany.")
    if int(body.get("plan_version", -1)) != m.plan_version:
        raise HTTPException(409, "Plan został zmieniony w innym oknie. Odśwież edytor.")
    key = job_key(s, job)
    old = load_plan(s, m, key)
    if not isinstance(body.get("plan"), dict):
        raise HTTPException(400, "Brak planu w żądaniu.")
    try:
        new = _sanitize(body["plan"], old)
    except HTTPException:
        raise
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        raise HTTPException(400, "Nieprawidłowa struktura planu.")
    old_tracks = {t["id"]: t for t in old["tracks"]}
    # ścieżek automatycznych nie można usunąć – tylko jawnie odmaskować (WF-34, zapis w dzienniku)
    kept = {t["id"] for t in new["tracks"]}
    for tid, o in old_tracks.items():
        if tid not in kept and o.get("source") != "manual":
            new["tracks"].append(o)
    for t in new["tracks"]:
        o = old_tracks.get(t["id"])
        if o is None:
            audit(s, user.id, "review.manual_mask_added", "media", m.id, track=t["id"])
        elif o["state"] != t["state"]:
            action = "review.unmasked" if t["state"] == "unmasked" else "review.masked" if t["state"] == "masked" \
                else "review.marked_reporter"
            audit(s, user.id, action, "media", m.id, track=t["id"], pseudonym=t["pseudonym"])
    removed = set(old_tracks) - {t["id"] for t in new["tracks"]}
    for tid in removed:
        audit(s, user.id, "review.track_removed", "media", m.id, track=tid)
    old_mutes = {(x.get("w"), round(x["start"], 2)): x["state"] for x in old["mute"]}
    for x in new["mute"]:
        prev = old_mutes.get((x.get("w"), round(x["start"], 2)))
        if prev == "muted" and x["state"] == "unmuted":
            audit(s, user.id, "review.word_unmuted", "media", m.id, at=round(x["start"], 2))
    if old["reporter"].get("speaker") != new["reporter"].get("speaker"):
        audit(s, user.id, "review.reporter_voice", "media", m.id, speaker=new["reporter"].get("speaker"))
    save_plan(s, m, new, key)
    if m.status in ("gotowe", "błąd"):
        # po nieudanym renderowaniu poprawiony plan można zatwierdzić ponownie
        m.status, m.approved_at, m.error = "do przeglądu", None, None
        refresh_job_status(s, job)
    return {"plan_version": m.plan_version, "review": review_items(new), "plan": new, "status": m.status}


@router.post("/api/media/{mid}/retry")
def retry_media(mid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    """Ponowienie pliku po błędzie: analiza od nowa albo powrót do przeglądu, jeśli plan już istnieje."""
    m, job = own_media(s, mid, user)
    if m.status != "błąd":
        raise HTTPException(409, "Ponowić można tylko plik ze statusem „błąd”.")
    if not m.original_path or not Path(m.original_path).exists():
        raise HTTPException(409, "Oryginał pliku nie jest już dostępny.")
    job_failed = job.status == "błąd"
    m.status = "do przeglądu" if m.plan_path else "w kolejce"
    m.error, m.progress, m.stage, m.approved_at = None, 0.0, None, None
    refresh_job_status(s, job)
    if job_failed:
        # termin retencji zadania z błędem liczono od awarii; zostanie wyznaczony ponownie po przetworzeniu
        job.expires_at, job.finished_at = None, None
    audit(s, user.id, "job.retried", "media", m.id, stage=m.status)
    return media_out(s, m, job_key(s, job))


class ApproveIn(BaseModel):
    confirm_unresolved: bool = False


@router.post("/api/media/{mid}/approve")
def approve(mid: str, body: ApproveIn, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if m.status != "do przeglądu":
        raise HTTPException(409, "Plik nie oczekuje na zatwierdzenie.")
    plan = load_plan(s, m, job_key(s, job))
    unresolved = review_items(plan)
    if unresolved and not body.confirm_unresolved:
        raise HTTPException(409, {"message": f"Nierozwiązane pozycje do przeglądu: {len(unresolved)}.",
                                  "unresolved": len(unresolved)})
    m.status, m.approved_at, m.approved_by, m.progress = "zatwierdzone", now(), user.id, 0.0
    job.approved_by = user.id
    refresh_job_status(s, job)
    audit(s, user.id, "review.approved", "media", m.id, unresolved=len(unresolved))
    return media_out(s, m, job_key(s, job))


def _range(request: Request, size: int) -> tuple[int, int, bool]:
    h = request.headers.get("range")
    if not h:
        return 0, size, False
    mt = re.match(r"bytes=(\d*)-(\d*)", h)
    if not mt:
        return 0, size, False
    a, b = mt.group(1), mt.group(2)
    if a == "":
        start, end = max(size - int(b), 0), size
    else:
        start = int(a)
        end = min(int(b) + 1, size) if b else size
    if start >= size:
        raise HTTPException(416, "Zakres poza plikiem.")
    return start, end, True


def stream_encrypted(request: Request, path: Path, key: bytes, a: bytes, mime: str, filename: str | None = None):
    size = crypto.plain_size(path)
    start, end, partial = _range(request, size)
    if partial and end - start > 16 * 1024 * 1024:
        end = start + 16 * 1024 * 1024
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start), "Cache-Control": "no-store"}
    if filename:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
    return StreamingResponse(crypto.iter_decrypt(path, key, a, start, end), status_code=206 if partial else 200,
                             media_type=mime, headers=headers)


@router.get("/api/media/{mid}/proxy")
def proxy(mid: str, request: Request, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if not m.proxy_path:
        raise HTTPException(409, "Podgląd nie jest jeszcze gotowy.")
    return stream_encrypted(request, Path(m.proxy_path), job_key(s, job), aad(m, "proxy"), "video/mp4")


def _result_name(name: str | None, container: str) -> str:
    stem = Path(name or "wynik").stem
    return f"{stem}_anonim.{container}"


@router.get("/api/media/{mid}/download")
def download(mid: str, request: Request, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    m, job = own_media(s, mid, user)
    if m.status != "gotowe" or not m.approved_at or not m.result_path:
        raise HTTPException(403, "Plik wynikowy można pobrać dopiero po zatwierdzeniu i wyrenderowaniu.")
    key = job_key(s, job)
    # każde żądanie (także częściowe) trafia do dziennika – inaczej pobranie fragmentami omijałoby audyt
    audit(s, user.id, "job.downloaded", "media", m.id, range=(request.headers.get("range") or "")[:64] or None)
    return stream_encrypted(request, Path(m.result_path), key, aad(m, "result"), MIME[m.container],
                            _result_name(original_name(s, m, key), m.container))


@router.get("/api/jobs/{jid}/download.zip")
def download_zip(jid: str, user: User = Depends(editor), s: Session = Depends(get_db, scope="function")):
    job = own_job(s, jid, user)
    if job.status == "wygasłe":
        raise HTTPException(410, "Zadanie wygasło.")
    key = job_key(s, job)
    ready = [m for m in s.query(MediaItem).filter(MediaItem.job_id == jid)
             if m.status == "gotowe" and m.approved_at and m.result_path]
    if not ready:
        raise HTTPException(403, "Brak zatwierdzonych plików wynikowych.")
    ctx = workspace(f"z-{jid[:8]}")
    work = ctx.__enter__()
    zpath = work / "wyniki.zip"
    used = set()
    try:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for m in ready:
                name = _result_name(original_name(s, m, key), m.container)
                while name in used:
                    name = "_" + name
                used.add(name)
                with z.open(name, "w", force_zip64=True) as f:
                    for chunk in crypto.iter_decrypt(Path(m.result_path), key, aad(m, "result")):
                        f.write(chunk)
    except BaseException:
        ctx.__exit__(None, None, None)
        raise
    audit(s, user.id, "job.downloaded_zip", "job", jid, files=len(ready))
    return FileResponse(zpath, media_type="application/zip", filename="wyniki_anonimizacji.zip",
                        background=BackgroundTask(ctx.__exit__, None, None, None))
