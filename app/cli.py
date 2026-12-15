"""Polecenia administracyjne: python -m app.cli <polecenie>."""
from __future__ import annotations

import argparse
import logging
import sys


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("models", help="pobierz modele ONNX, Whisper i spaCy")
    u = sub.add_parser("create-user", help="utwórz konto")
    u.add_argument("login")
    u.add_argument("role", choices=["redaktor", "uprawniony", "admin"])
    sub.add_parser("verify-audit", help="sprawdź łańcuch skrótów dziennika audytu")
    sub.add_parser("check", help="sprawdź GPU, FFmpeg i modele")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if a.cmd == "models":
        from .engine.models import ensure_all
        ensure_all()
        print("Modele ONNX: OK")
        from .engine.asr import asr
        asr()
        print("Model Whisper: OK")
        import subprocess
        for name in ("pl_core_news_sm", "en_core_web_sm"):
            subprocess.run([sys.executable, "-m", "spacy", "download", name], check=False)
    elif a.cmd == "create-user":
        from .api.admin_routes import temp_password
        from .db import User, db_session, init_db
        from .security.auth import hash_password
        init_db()
        pw = temp_password()
        with db_session() as s:
            s.add(User(login=a.login, role=a.role, password_hash=hash_password(pw), must_change_password=True))
        print(f"Utworzono {a.login} ({a.role}). Hasło tymczasowe: {pw}")
    elif a.cmd == "verify-audit":
        from .db import db_session, init_db
        from .security.audit import verify_chain
        init_db()
        with db_session() as s:
            ok, at = verify_chain(s)
        print("Dziennik audytu nienaruszony." if ok else f"Naruszenie łańcucha przy wpisie {at}!")
    elif a.cmd == "check":
        from .engine import gpu
        from .engine.media import cuda_hwaccel, nvenc_works
        from .config import settings
        print("FFmpeg:", settings.ffmpeg)
        print("NVENC:", nvenc_works(), " NVDEC:", cuda_hwaccel())
        print("GPU:", gpu.describe())


if __name__ == "__main__":
    main()
