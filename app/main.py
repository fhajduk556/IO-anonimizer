"""Aplikacja FastAPI: API + interfejs WWW (on-premise, wyłącznie HTTPS)."""
from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import secrets
import shutil
import socket
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import BASE_DIR, is_cloud_synced, load_rtsp_secrets, settings
from .db import User, db_session, init_db
from .security import auth
from .security.audit import audit

log = logging.getLogger("anon")


def bootstrap_admin() -> None:
    with db_session() as s:
        if s.query(User).count():
            return
        pw = secrets.token_urlsafe(12)
        s.add(User(login="admin", role="admin", password_hash=auth.hash_password(pw), must_change_password=True))
        audit(s, None, "system.bootstrap_admin", "user", "admin")
        note = settings.data_dir / "PIERWSZE_LOGOWANIE.txt"
        note.write_text(f"Login: admin\nHasło tymczasowe: {pw}\n"
                        "Przy pierwszym logowaniu skonfigurujesz aplikację uwierzytelniającą (TOTP) "
                        "i ustawisz nowe hasło. Usuń ten plik po zalogowaniu.\n", encoding="utf-8")
        log.warning("Utworzono konto administratora. Hasło tymczasowe zapisano w %s", note)


def ensure_cert() -> tuple[Path, Path]:
    """Certyfikat samopodpisany dla wdrożenia lokalnego (w Dockerze TLS terminuje Caddy)."""
    cert, key = settings.data_dir / "certs" / "server.crt", settings.data_dir / "certs" / "server.key"
    if cert.exists() and key.exists():
        return cert, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "anonimizator.local"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ReportersWatch")])
    sans = [x509.DNSName("localhost"), x509.DNSName("anonimizator.local"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    try:
        sans.append(x509.IPAddress(ipaddress.ip_address(socket.gethostbyname(socket.gethostname()))))
        sans.append(x509.DNSName(socket.gethostname()))
    except Exception:
        pass
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
         .not_valid_after(now + dt.timedelta(days=825)).add_extension(x509.SubjectAlternativeName(sans), False)
         .sign(k, hashes.SHA256()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    return cert, key


_mediamtx: subprocess.Popen | None = None


def start_mediamtx() -> None:
    """W trybie lokalnym uruchamia serwer RTSP (MediaMTX), jeśli jest w katalogu tools/."""
    global _mediamtx
    exe = BASE_DIR / "tools" / "mediamtx" / ("mediamtx.exe" if sys.platform == "win32" else "mediamtx")
    if not exe.exists():
        return
    try:
        with socket.create_connection(("127.0.0.1", 8554), timeout=0.5):
            return  # już działa
    except OSError:
        pass
    tpl = (BASE_DIR / "deploy" / "mediamtx.yml").read_text(encoding="utf-8")
    tpl = tpl.replace("user: anon_publisher", f"user: {settings.rtsp_publish_user}")
    tpl = tpl.replace("user: odbiorca", f"user: {settings.rtsp_read_user}")
    tpl = tpl.replace("pass: zmien-to-haslo-publikacji", f"pass: {settings.rtsp_publish_pass}")
    tpl = tpl.replace("pass: zmien-to-haslo-odbioru", f"pass: {settings.rtsp_read_pass}")
    cfg = settings.data_dir / "mediamtx.yml"
    cfg.write_text(tpl, encoding="utf-8")
    _mediamtx = subprocess.Popen([str(exe), str(cfg)], cwd=exe.parent, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=0x08000000 if sys.platform == "win32" else 0)
    log.info("Uruchomiono MediaMTX (RTSP :8554)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    from .engine import gpu
    from .engine.models import ensure_all
    from .retention import retention
    from .storage import clean_work_dir
    from .worker import worker
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    clean_work_dir()
    bootstrap_admin()
    secrets_file = load_rtsp_secrets()
    log.info("Hasła serwera RTSP (publikacja/odbiór): %s", secrets_file)
    for name, p in (("roboczy (odszyfrowane kopie)", settings.work_dir), ("danych", settings.data_dir)):
        if is_cloud_synced(p):
            log.warning("Katalog %s leży w folderze synchronizowanym z chmurą: %s – przenieś go "
                        "(ANON_WORK_DIR / ANON_DATA_DIR) poza OneDrive/Dropbox.", name, p)
    if not settings.master_key_file:
        log.warning("Klucz główny sejfu leży obok bazy (%s). W produkcji wskaż osobny nośnik lub "
                    "sekret: ANON_MASTER_KEY_FILE.", settings.data_dir / "master.key")
    gpu.setup_cuda_dlls()
    try:
        ensure_all()
    except Exception as e:
        log.error("Brak modeli: %s (uruchom: python -m app.cli models)", e)
    start_mediamtx()
    from .engine.warmup import warm_up

    def _warm_then_work():
        warm_up()
        worker.start()
    threading.Thread(target=_warm_then_work, daemon=True, name="warmup").start()
    retention.start()
    log.info("GPU: %s", gpu.describe())
    yield
    worker.stop.set()
    retention.stop.set()
    if _mediamtx:
        _mediamtx.terminate()


app = FastAPI(title="Anonimizator multimediów", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

from .api import admin_routes, auth_routes, job_routes, live_routes, recovery_routes, reporter_routes, stats_routes  # noqa: E402

for r in (auth_routes, admin_routes, reporter_routes, job_routes, live_routes, recovery_routes, stats_routes):
    app.include_router(r.router)


CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self'; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def security(request: Request, call_next):
    # ochrona CSRF: żądania zmieniające stan muszą mieć nagłówek ustawiany tylko przez nasz skrypt
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
        if request.headers.get("x-requested-with") != "anonimizator":
            return JSONResponse({"detail": "Brak nagłówka żądania aplikacji."}, status_code=403)
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = CSP
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if settings.https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif request.url.path.startswith("/static/"):
        # bez tego przeglądarka po aktualizacji serwera potrafi użyć starych modułów JS
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": "Nieprawidłowe dane żądania.", "errors": [e.get("loc") for e in exc.errors()]},
                        status_code=422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    from .security.crypto import KeyDestroyed
    if isinstance(exc, KeyDestroyed):
        return JSONResponse({"detail": "Zadanie wygasło – dane zostały usunięte."}, status_code=410)
    log.exception("Nieobsłużony błąd")
    return JSONResponse({"detail": "Wewnętrzny błąd serwera."}, status_code=500)


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=settings.web_dir), name="static")


@app.get("/")
@app.get("/{path:path}")
def spa(path: str = ""):
    if path.startswith("api/"):
        raise HTTPException(404, "Nie znaleziono.")
    return FileResponse(settings.web_dir / "index.html", headers={"Cache-Control": "no-store"})


def run() -> None:
    import uvicorn
    settings.ensure_dirs()
    kw = {}
    if settings.https:
        cert, key = ensure_cert()
        kw = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", proxy_headers=True,
                timeout_keep_alive=30, **kw)


if __name__ == "__main__":
    run()
