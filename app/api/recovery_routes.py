"""Kontrolowane odzyskanie oryginału: wniosek + TOTP, zasada dwóch osób, jednorazowy link 15 min (WF-49..WF-52)."""
from __future__ import annotations

import hashlib
import secrets
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..config import settings
from ..db import Job, MediaItem, RecoveryRequest, User, get_db, now
from ..security import auth, crypto
from ..security.audit import audit
from ..storage import aad, job_key, original_name, workspace
from .auth_routes import _check_lock, _fail
from .job_routes import MIME, stream_encrypted

router = APIRouter(prefix="/api/recovery", tags=["recovery"])
authorized = auth.require_role("uprawniony")
admin_only = auth.require_role("admin")


class RequestIn(BaseModel):
    job_id: str
    reason: str
    case_no: str
    totp: str


def _h(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def _expire_tokens(s: Session) -> None:
    t = now()
    for r in s.query(RecoveryRequest).filter(RecoveryRequest.status == "zatwierdzony",
                                             RecoveryRequest.token_expires_at.isnot(None),
                                             RecoveryRequest.token_expires_at < t):
        r.status, r.token_hash = "wygasły", None
        audit(s, None, "recovery.link_expired", "recovery", r.id)


def req_out(s: Session, r: RecoveryRequest) -> dict:
    users = {u.id: u.login for u in s.query(User)}
    job = s.get(Job, r.job_id)
    return {"id": r.id, "job_id": r.job_id, "job_status": job.status if job else "usunięte",
            "requested_by": users.get(r.requested_by), "approved_by": users.get(r.approved_by),
            "reason": r.reason, "case_no": r.case_no, "status": r.status, "created_at": r.created_at,
            "approved_at": r.approved_at, "token_expires_at": r.token_expires_at}


@router.get("/jobs")
def recoverable_jobs(_: User = Depends(authorized), s: Session = Depends(get_db, scope="function")):
    """Metadane zadań w okresie retencji (bez treści)."""
    users = {u.id: u.login for u in s.query(User)}
    out = []
    for j in s.query(Job).filter(Job.status != "wygasłe").order_by(Job.created_at.desc()).limit(300):
        items = s.query(MediaItem).filter(MediaItem.job_id == j.id, MediaItem.original_path.isnot(None)).count()
        if items:
            out.append({"id": j.id, "kind": j.kind, "owner": users.get(j.owner_id), "created_at": j.created_at,
                        "expires_at": j.expires_at, "status": j.status, "files": items})
    return out


@router.post("")
def create_request(body: RequestIn, req: Request, user: User = Depends(authorized),
                   s: Session = Depends(get_db, scope="function")):
    _check_lock(user)
    if not auth.verify_totp(user, body.totp):
        audit(s, user.id, "recovery.bad_totp", "job", body.job_id)
        raise _fail(s, user, req, "totp")  # liczy się do blokady konta i zatwierdza wpis audytu
    if len(body.reason.strip()) < 20:
        raise HTTPException(400, "Uzasadnienie musi mieć co najmniej 20 znaków.")
    if not body.case_no.strip():
        raise HTTPException(400, "Podaj numer sprawy.")
    job = s.get(Job, body.job_id)
    if not job:
        raise HTTPException(404, "Nie znaleziono zadania.")
    if job.status == "wygasłe":
        raise HTTPException(410, "Okres przechowywania minął – odzyskanie oryginału jest niemożliwe.")
    r = RecoveryRequest(job_id=job.id, requested_by=user.id, reason=body.reason.strip(),
                        case_no=body.case_no.strip()[:64])
    s.add(r)
    s.flush()
    audit(s, user.id, "recovery.requested", "recovery", r.id, job=job.id, case_no=r.case_no, reason=r.reason)
    return req_out(s, r)


@router.get("")
def list_requests(user: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    if user.role not in ("uprawniony", "admin"):
        raise HTTPException(403, "Brak uprawnień.")
    _expire_tokens(s)
    q = s.query(RecoveryRequest).order_by(RecoveryRequest.created_at.desc())
    if user.role == "uprawniony":
        q = q.filter(RecoveryRequest.requested_by == user.id)
    return [req_out(s, r) for r in q.limit(300)]


class DecisionIn(BaseModel):
    approve: bool
    totp: str


@router.post("/{rid}/decision")
def decide(rid: str, body: DecisionIn, req: Request, admin: User = Depends(admin_only),
           s: Session = Depends(get_db, scope="function")):
    r = s.get(RecoveryRequest, rid)
    if not r:
        raise HTTPException(404, "Nie znaleziono wniosku.")
    if r.requested_by == admin.id:
        raise HTTPException(403, "Wniosek musi zatwierdzić inna osoba niż wnioskodawca (zasada dwóch osób).")
    requester = s.get(User, r.requested_by)
    if body.approve and requester and requester.provisioned_by == admin.id:
        raise HTTPException(403, "Nie możesz zatwierdzić wniosku osoby, której konto, hasło lub drugi składnik "
                                 "ostatnio nadałeś – wniosek musi zatwierdzić inny administrator (zasada dwóch osób).")
    if r.status != "oczekuje":
        raise HTTPException(409, "Wniosek został już rozpatrzony.")
    _check_lock(admin)
    if not auth.verify_totp(admin, body.totp):
        audit(s, admin.id, "recovery.bad_totp", "recovery", r.id)
        raise _fail(s, admin, req, "totp")
    job = s.get(Job, r.job_id)
    if not job or job.status == "wygasłe":
        r.status = "wygasły"
        audit(s, admin.id, "recovery.expired", "recovery", r.id, job=r.job_id)
        s.commit()
        raise HTTPException(410, "Okres przechowywania minął – odzyskanie oryginału jest niemożliwe.")
    r.approved_by, r.approved_at = admin.id, now()
    r.status = "zatwierdzony" if body.approve else "odrzucony"
    audit(s, admin.id, "recovery.approved" if body.approve else "recovery.rejected", "recovery", r.id, job=r.job_id)
    return req_out(s, r)


@router.post("/{rid}/link")
def issue_link(rid: str, user: User = Depends(authorized), s: Session = Depends(get_db, scope="function")):
    _expire_tokens(s)
    r = s.get(RecoveryRequest, rid)
    if not r or r.requested_by != user.id:
        raise HTTPException(404, "Nie znaleziono wniosku.")
    if r.status != "zatwierdzony":
        raise HTTPException(409, "Wniosek nie jest zatwierdzony lub link został już wykorzystany.")
    if r.token_hash:
        raise HTTPException(409, "Link został już wydany. Jest jednorazowy.")
    token = secrets.token_urlsafe(32)
    r.token_hash = _h(token)
    r.token_expires_at = now() + settings.recovery_link_s
    audit(s, user.id, "recovery.link_issued", "recovery", r.id)
    return {"url": f"/api/recovery/download/{token}", "expires_at": r.token_expires_at}


@router.get("/download/{token}")
def download_original(token: str, request: Request, user: User = Depends(authorized), s: Session = Depends(get_db, scope="function")):
    _expire_tokens(s)
    r = s.query(RecoveryRequest).filter(RecoveryRequest.token_hash == _h(token)).first()
    if not r or r.requested_by != user.id or r.status != "zatwierdzony":
        raise HTTPException(403, "Link jest nieważny, wygasł lub został już użyty.")
    job = s.get(Job, r.job_id)
    if not job or job.status == "wygasłe":
        r.status, r.token_hash = "wygasły", None
        audit(s, user.id, "recovery.expired", "recovery", r.id, job=r.job_id)
        s.commit()
        raise HTTPException(410, "Okres przechowywania minął – odzyskanie oryginału jest niemożliwe.")
    key = job_key(s, job)
    items = [m for m in s.query(MediaItem).filter(MediaItem.job_id == job.id) if m.original_path]
    r.status, r.token_hash = "pobrany", None
    audit(s, user.id, "recovery.downloaded", "recovery", r.id, job=job.id, reason=r.reason, case_no=r.case_no,
          files=len(items))
    s.commit()
    if len(items) == 1:
        m = items[0]
        name = original_name(s, m, key) if m.original_name_enc else f"oryginal.{m.container}"
        return stream_encrypted(request, Path(m.original_path), key, aad(m, "orig"),
                                MIME.get(m.container, "application/octet-stream"), name)
    ctx = workspace(f"o-{job.id[:8]}")
    work = ctx.__enter__()
    zpath = work / "oryginaly.zip"
    try:
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for i, m in enumerate(items):
                name = original_name(s, m, key) if m.original_name_enc else f"segment_{i:03d}.{m.container}"
                with z.open(f"{i + 1:02d}_{name}", "w", force_zip64=True) as f:
                    for chunk in crypto.iter_decrypt(Path(m.original_path), key, aad(m, "orig")):
                        f.write(chunk)
    except BaseException:
        ctx.__exit__(None, None, None)
        raise
    return FileResponse(zpath, media_type="application/zip", filename="oryginaly.zip",
                        background=BackgroundTask(ctx.__exit__, None, None, None))
