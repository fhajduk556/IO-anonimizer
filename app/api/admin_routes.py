"""Administracja: konta, ustawienia (retencja, progi, kategorie danych), dziennik audytu (WF-05, WF-54, WF-62, WF-63)."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import DEFAULT_TUNABLES, settings
from ..db import AuditLog, Job, MediaItem, User, get_db, get_tunables, now, set_tunables
from ..engine import gpu
from ..security import auth
from ..security.audit import audit, verify_chain

router = APIRouter(prefix="/api/admin", tags=["admin"])
admin_only = auth.require_role("admin")


def temp_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(16))


def user_out(u: User) -> dict:
    return {"id": u.id, "login": u.login, "role": u.role, "active": u.active,
            "totp_configured": u.totp_confirmed, "locked": bool(u.locked_until and u.locked_until > now()),
            "must_change_password": u.must_change_password, "created_at": u.created_at}


class UserIn(BaseModel):
    login: str
    role: str


class UserPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    reset_password: bool = False
    reset_2fa: bool = False
    unlock: bool = False


@router.get("/users")
def list_users(_: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    return [user_out(u) for u in s.query(User).order_by(User.login)]


@router.post("/users")
def create_user(body: UserIn, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    login = body.login.strip()
    if body.role not in auth.ROLES:
        raise HTTPException(400, "Nieznana rola.")
    if not (3 <= len(login) <= 64) or not login.replace(".", "").replace("_", "").replace("-", "").isalnum():
        raise HTTPException(400, "Login: 3–64 znaki, litery, cyfry, kropka, podkreślnik, myślnik.")
    if s.query(User).filter(User.login == login).first():
        raise HTTPException(409, "Użytkownik o tym loginie już istnieje.")
    if s.query(User).count() >= 20:
        raise HTTPException(400, "Osiągnięto limit 20 kont.")
    pw = temp_password()
    u = User(login=login, role=body.role, password_hash=auth.hash_password(pw), must_change_password=True,
             provisioned_by=admin.id)
    s.add(u)
    s.flush()
    audit(s, admin.id, "user.created", "user", u.id, role=body.role)
    return {"user": user_out(u), "temp_password": pw}


@router.patch("/users/{uid}")
def patch_user(uid: str, body: UserPatch, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    u = s.get(User, uid)
    if not u:
        raise HTTPException(404, "Nie znaleziono użytkownika.")
    out: dict = {}
    if body.role is not None:
        if body.role not in auth.ROLES:
            raise HTTPException(400, "Nieznana rola.")
        if u.id == admin.id and body.role != "admin":
            raise HTTPException(400, "Nie możesz odebrać sobie roli administratora.")
        u.role = body.role
        audit(s, admin.id, "user.role_changed", "user", u.id, role=body.role)
    if body.active is not None:
        if u.id == admin.id and not body.active:
            raise HTTPException(400, "Nie możesz dezaktywować własnego konta.")
        u.active = body.active
        if not body.active:
            auth.drop_user_sessions(s, u.id)
        audit(s, admin.id, "user.activated" if body.active else "user.deactivated", "user", u.id)
    if body.reset_password:
        pw = temp_password()
        u.password_hash = auth.hash_password(pw)
        u.must_change_password = True
        u.provisioned_by = admin.id
        auth.drop_user_sessions(s, u.id)
        out["temp_password"] = pw
        audit(s, admin.id, "user.password_reset", "user", u.id)
    if body.reset_2fa:
        u.totp_secret_enc = None
        u.totp_confirmed = False
        u.recovery_codes = []
        u.provisioned_by = admin.id
        auth.drop_user_sessions(s, u.id)
        audit(s, admin.id, "user.2fa_reset", "user", u.id)
    if body.unlock:
        u.locked_until = 0
        u.failed_attempts = 0
        audit(s, admin.id, "user.unlocked", "user", u.id)
    out["user"] = user_out(u)
    return out


@router.get("/settings")
def get_settings(_: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    return {"values": get_tunables(s), "defaults": DEFAULT_TUNABLES,
            "retention_min_s": settings.retention_min_s, "retention_max_s": settings.retention_max_s}


@router.put("/settings")
def put_settings(body: dict, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    def num(k: str, cast):
        try:
            v = cast(body[k])
        except (TypeError, ValueError):
            raise HTTPException(400, f"Wartość {k} musi być liczbą.") from None
        if v != v or v in (float("inf"), float("-inf")):
            raise HTTPException(400, f"Wartość {k} musi być liczbą.")
        return v

    for k in ("retention_files_s", "retention_live_s"):
        if k in body:
            v = num(k, int)
            if not (settings.retention_min_s <= v <= settings.retention_max_s):
                raise HTTPException(400, "Czas przechowywania musi mieścić się w zakresie od 5 sekund do 7 dni.")
    for k in ("face_conf_mask", "face_conf_review", "plate_conf_mask", "plate_conf_review", "text_conf_mask",
              "text_conf_review", "reporter_sim_accept", "reporter_sim_review", "asr_low_conf",
              "margin_face", "margin_plate", "margin_text"):
        if k in body and not (0.0 <= num(k, float) <= 1.0):
            raise HTTPException(400, f"Wartość {k} musi być z zakresu 0–1.")
    if "hold_s" in body and not (0.0 <= num("hold_s", float) <= 5.0):
        raise HTTPException(400, "Wartość hold_s musi być z zakresu 0–5 s.")
    if "pii_categories" in body and not isinstance(body["pii_categories"], dict):
        raise HTTPException(400, "Nieprawidłowe kategorie danych osobowych.")
    before = get_tunables(s)
    for mask_k, review_k in (("face_conf_mask", "face_conf_review"), ("plate_conf_mask", "plate_conf_review"),
                             ("text_conf_mask", "text_conf_review"), ("reporter_sim_accept", "reporter_sim_review")):
        mv = float(body[mask_k]) if mask_k in body else float(before[mask_k])
        rv = float(body[review_k]) if review_k in body else float(before[review_k])
        if rv > mv:
            raise HTTPException(400, f"Próg {review_k} nie może być wyższy niż {mask_k}.")
    try:
        after = set_tunables(s, body)
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Nieprawidłowe wartości ustawień.") from None
    changed = {k: after[k] for k in after if before.get(k) != after[k]}
    audit(s, admin.id, "settings.changed", "settings", None, changed=changed)
    return {"values": after}


@router.get("/audit")
def audit_log(offset: int = 0, limit: int = 100, _: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    q = s.query(AuditLog).order_by(AuditLog.id.desc())
    total = q.count()
    users = {u.id: u.login for u in s.query(User)}
    rows = [{"id": a.id, "ts": a.ts, "user": users.get(a.user_id, "system" if not a.user_id else a.user_id),
             "action": a.action, "object_type": a.object_type, "object_id": a.object_id, "details": a.details,
             "hash": a.hash[:12]} for a in q.offset(offset).limit(min(limit, 500))]
    ok, broken = verify_chain(s)
    return {"total": total, "rows": rows, "chain_ok": ok, "chain_broken_at": broken}


@router.get("/jobs")
def jobs_metadata(_: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    """Administrator widzi wyłącznie metadane zadań, bez treści (rozdział 7.6)."""
    users = {u.id: u.login for u in s.query(User)}
    out = []
    for j in s.query(Job).order_by(Job.created_at.desc()).limit(500):
        items = s.query(MediaItem).filter(MediaItem.job_id == j.id).all()
        out.append({"id": j.id, "owner": users.get(j.owner_id), "kind": j.kind, "status": j.status,
                    "created_at": j.created_at, "expires_at": j.expires_at, "files": len(items),
                    "size_bytes": sum(m.size_bytes for m in items),
                    "duration_s": round(sum(m.duration_s or 0 for m in items), 1)})
    return out


@router.get("/system")
def system(_: User = Depends(admin_only)):
    from ..engine.media import cuda_hwaccel, nvenc_works
    from ..worker import worker
    return {"gpu": gpu.describe(), "nvenc": nvenc_works(), "nvdec": cuda_hwaccel(),
            "asr_model": settings.asr_model, "worker_busy": worker.current is not None}
