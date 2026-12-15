"""Uwierzytelnianie: Argon2id, TOTP (RFC 6238), kody awaryjne, sesje i role (WF-01..WF-06)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import secrets
from datetime import datetime, timezone

import pyotp
import qrcode
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionToken, User, get_db, now
from .crypto import decrypt_bytes, encrypt_bytes, master_key

COOKIE = "anon_session"
ROLES = ("redaktor", "uprawniony", "admin")
_ph = PasswordHasher()  # Argon2id, parametry domyślne zgodne z OWASP


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(hash_: str, pw: str) -> bool:
    try:
        return _ph.verify(hash_, pw)
    except (VerificationError, InvalidHashError):
        return False


def validate_password(pw: str) -> str | None:
    if len(pw) < settings.min_password_len:
        return f"Hasło musi mieć co najmniej {settings.min_password_len} znaków."
    return None


def _totp_aad(user_id: str) -> bytes:
    return f"totp:{user_id}".encode()


def set_totp_secret(user: User, secret: str) -> None:
    user.totp_secret_enc = encrypt_bytes(master_key(), secret.encode(), _totp_aad(user.id))


def get_totp_secret(user: User) -> str | None:
    if not user.totp_secret_enc:
        return None
    return decrypt_bytes(master_key(), user.totp_secret_enc, _totp_aad(user.id)).decode()


def verify_totp(user: User, code: str) -> bool:
    """Kod z okna ±30 s; każdy krok czasowy można wykorzystać tylko raz (ochrona przed odtworzeniem)."""
    secret = get_totp_secret(user)
    if not secret or not code:
        return False
    code = code.strip().replace(" ", "")
    totp = pyotp.TOTP(secret)
    step = totp.timecode(datetime.now(timezone.utc))
    for s in (step - 1, step, step + 1):
        if s > (user.totp_last_step or 0) and hmac.compare_digest(totp.generate_otp(s), code):
            user.totp_last_step = s
            return True
    return False


def verify_recovery_code(user: User, code: str) -> bool:
    code = code.strip().replace("-", "").lower()
    for i, h in enumerate(list(user.recovery_codes or [])):
        if verify_password(h, code):
            codes = list(user.recovery_codes)
            codes.pop(i)
            user.recovery_codes = codes
            return True
    return False


def new_recovery_codes() -> tuple[list[str], list[str]]:
    plain = [secrets.token_hex(5) for _ in range(10)]
    return [f"{c[:5]}-{c[5:]}" for c in plain], [hash_password(c) for c in plain]


def totp_provisioning(user: User, secret: str) -> dict:
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.login, issuer_name="Anonimizator")
    img = qrcode.make(uri, box_size=6, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return {"secret": secret, "uri": uri,
            "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}


def _hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def create_session(s: Session, user: User, stage: str) -> str:
    token = secrets.token_urlsafe(32)
    s.add(SessionToken(token_hash=_hash_token(token), user_id=user.id, stage=stage))
    return token


def drop_session(s: Session, token: str | None) -> None:
    if token:
        row = s.get(SessionToken, _hash_token(token))
        if row:
            s.delete(row)


def session_user_or_none(s: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = s.get(SessionToken, _hash_token(token))
    return s.get(User, row.user_id) if row else None


def drop_user_sessions(s: Session, user_id: str) -> None:
    s.query(SessionToken).filter(SessionToken.user_id == user_id).delete()


def set_cookie(resp, token: str) -> None:
    resp.set_cookie(COOKIE, token, httponly=True, secure=settings.cookie_secure, samesite="strict",
                    max_age=settings.session_idle_s * 4, path="/")


def _session_user(request: Request, s: Session, stage: str) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Wymagane logowanie.")
    row = s.get(SessionToken, _hash_token(token))
    t = now()
    if not row or t - row.last_seen > settings.session_idle_s:
        if row:
            s.delete(row)
        raise HTTPException(401, "Sesja wygasła. Zaloguj się ponownie.")
    if stage == "full" and row.stage != "full":
        raise HTTPException(401, "Wymagany drugi składnik logowania.")
    user = s.get(User, row.user_id)
    if not user or not user.active:
        raise HTTPException(401, "Konto nieaktywne.")
    if request.headers.get("x-background") != "1":
        row.last_seen = t
    request.state.user = user
    return user


def pending_user(request: Request, s: Session = Depends(get_db, scope="function")) -> User:
    return _session_user(request, s, "password")


def current_user(request: Request, s: Session = Depends(get_db, scope="function")) -> User:
    user = _session_user(request, s, "full")
    if user.must_change_password and request.url.path not in ("/api/auth/change-password", "/api/auth/me",
                                                              "/api/auth/logout"):
        raise HTTPException(403, "Wymagana zmiana hasła tymczasowego.")
    return user


def require_role(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Brak uprawnień do tej operacji.")
        return user
    return dep
