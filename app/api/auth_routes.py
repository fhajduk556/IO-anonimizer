"""Logowanie dwuetapowe: hasło → TOTP (lub konfiguracja TOTP przy pierwszym logowaniu)."""
from __future__ import annotations

import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..db import User, get_db, now
from ..security import auth
from ..security.audit import audit

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    login: str
    password: str


class CodeIn(BaseModel):
    code: str = ""
    recovery_code: str = ""


class ChangePwIn(BaseModel):
    old_password: str
    new_password: str


def _ip(req: Request) -> str:
    return req.client.host if req.client else "?"


def _fail(s: Session, user: User, req: Request, what: str) -> HTTPException:
    user.failed_attempts += 1
    msg = "Nieprawidłowe dane logowania." if what == "password" else "Nieprawidłowy kod."
    if user.failed_attempts >= settings.max_failed_attempts:
        user.locked_until = now() + settings.lockout_s
        user.failed_attempts = 0
        auth.drop_user_sessions(s, user.id)
        audit(s, user.id, "auth.locked", "user", user.id, ip=_ip(req))
        msg = "Konto zostało zablokowane na 15 minut po 5 nieudanych próbach."
    audit(s, user.id, f"auth.fail_{what}", "user", user.id, ip=_ip(req))
    s.commit()
    return HTTPException(401, msg)


def _check_lock(user: User) -> None:
    if user.locked_until and user.locked_until > now():
        mins = int((user.locked_until - now()) // 60) + 1
        raise HTTPException(423, f"Konto jest zablokowane. Spróbuj ponownie za {mins} min.")


@router.post("/login")
def login(body: LoginIn, req: Request, resp: Response, s: Session = Depends(get_db, scope="function")):
    user = s.query(User).filter(User.login == body.login.strip()).first()
    if not user or not user.active:
        auth.verify_password(auth.hash_password("x" * 12), body.password)  # wyrównanie czasu odpowiedzi
        raise HTTPException(401, "Nieprawidłowe dane logowania.")
    pw_ok = auth.verify_password(user.password_hash, body.password)
    if user.locked_until and user.locked_until > now():
        if not pw_ok:
            # bez poprawnego hasła nie zdradzamy, że konto istnieje i jest zablokowane
            raise HTTPException(401, "Nieprawidłowe dane logowania.")
        _check_lock(user)
    if not pw_ok:
        raise _fail(s, user, req, "password")
    auth.drop_session(s, req.cookies.get(auth.COOKIE))
    token = auth.create_session(s, user, "password")
    auth.set_cookie(resp, token)
    return {"next": "totp" if user.totp_confirmed else "setup"}


@router.get("/totp-setup")
def totp_setup(user: User = Depends(auth.pending_user), s: Session = Depends(get_db, scope="function")):
    if user.totp_confirmed:
        raise HTTPException(400, "Drugi składnik jest już skonfigurowany.")
    secret = auth.get_totp_secret(user) or pyotp.random_base32()
    auth.set_totp_secret(user, secret)
    return auth.totp_provisioning(user, secret)


def _upgrade(s: Session, req: Request, resp: Response, user: User) -> None:
    auth.drop_session(s, req.cookies.get(auth.COOKIE))
    user.failed_attempts = 0
    auth.set_cookie(resp, auth.create_session(s, user, "full"))
    audit(s, user.id, "auth.login", "user", user.id, ip=_ip(req))


@router.post("/totp-setup")
def totp_confirm(body: CodeIn, req: Request, resp: Response, user: User = Depends(auth.pending_user),
                 s: Session = Depends(get_db, scope="function")):
    _check_lock(user)
    if user.totp_confirmed:
        raise HTTPException(400, "Drugi składnik jest już skonfigurowany.")
    if not auth.verify_totp(user, body.code):
        raise _fail(s, user, req, "totp")
    plain, hashed = auth.new_recovery_codes()
    user.totp_confirmed = True
    user.recovery_codes = hashed
    _upgrade(s, req, resp, user)
    audit(s, user.id, "auth.totp_configured", "user", user.id)
    return {"recovery_codes": plain, "must_change_password": user.must_change_password}


@router.post("/totp")
def totp_login(body: CodeIn, req: Request, resp: Response, user: User = Depends(auth.pending_user),
               s: Session = Depends(get_db, scope="function")):
    _check_lock(user)
    if not user.totp_confirmed:
        raise HTTPException(400, "Najpierw skonfiguruj aplikację uwierzytelniającą.")
    ok = auth.verify_totp(user, body.code) if body.code else auth.verify_recovery_code(user, body.recovery_code)
    if not ok:
        raise _fail(s, user, req, "totp")
    if body.recovery_code:
        audit(s, user.id, "auth.recovery_code_used", "user", user.id, left=len(user.recovery_codes))
    _upgrade(s, req, resp, user)
    return {"ok": True, "must_change_password": user.must_change_password}


@router.post("/change-password")
def change_password(body: ChangePwIn, user: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    if not auth.verify_password(user.password_hash, body.old_password):
        raise HTTPException(400, "Obecne hasło jest nieprawidłowe.")
    if err := auth.validate_password(body.new_password):
        raise HTTPException(400, err)
    if body.new_password == body.old_password:
        raise HTTPException(400, "Nowe hasło musi różnić się od obecnego.")
    user.password_hash = auth.hash_password(body.new_password)
    user.must_change_password = False
    audit(s, user.id, "auth.password_changed", "user", user.id)
    if user.login == "admin":
        (settings.data_dir / "PIERWSZE_LOGOWANIE.txt").unlink(missing_ok=True)
    return {"ok": True}


@router.post("/logout")
def logout(req: Request, resp: Response, s: Session = Depends(get_db, scope="function")):
    token = req.cookies.get(auth.COOKIE)
    user = auth.session_user_or_none(s, token)
    if user:
        audit(s, user.id, "auth.logout", "user", user.id, ip=_ip(req))
    auth.drop_session(s, token)
    resp.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(auth.current_user)):
    return {"id": user.id, "login": user.login, "role": user.role,
            "must_change_password": user.must_change_password,
            "recovery_codes_left": len(user.recovery_codes or []),
            "session_idle_s": settings.session_idle_s}
