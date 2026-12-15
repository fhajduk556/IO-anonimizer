"""Konfiguracja systemu. Wartości można nadpisać zmiennymi środowiskowymi ANON_*."""
from __future__ import annotations

import json
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(f"ANON_{name}", default)


def _env_int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _env_float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def _env_bool(name: str, default: bool) -> bool:
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes", "tak")


_SYNCED = ("onedrive", "dropbox", "google drive", "googledrive", "icloud")


def is_cloud_synced(p: Path) -> bool:
    """Katalog synchronizowany z chmurą – odszyfrowane kopie trafiłyby poza serwer (WF-57)."""
    s = str(p).lower()
    return any(k in s for k in _SYNCED)


def _default_work_dir() -> Path:
    # odszyfrowane kopie nie mogą trafić do folderu synchronizowanego z chmurą
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform == "win32" and local and is_cloud_synced(BASE_DIR):
        return Path(local) / "Anonimizator" / "work"
    return BASE_DIR / "work"


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(BASE_DIR / "data"))))
    models_dir: Path = field(default_factory=lambda: Path(_env("MODELS_DIR", str(BASE_DIR / "models"))))
    # Dane robocze (odszyfrowane kopie). W Dockerze: tmpfs (/dev/shm/anon).
    work_dir: Path = field(default_factory=lambda: Path(_env("WORK_DIR", str(_default_work_dir()))))
    web_dir: Path = BASE_DIR / "web"
    ffmpeg: str = field(default_factory=lambda: _env("FFMPEG", "ffmpeg"))
    ffprobe: str = field(default_factory=lambda: _env("FFPROBE", "ffprobe"))
    master_key_file: Path | None = field(default_factory=lambda: Path(p) if (p := os.environ.get("ANON_MASTER_KEY_FILE")) else None)

    host: str = field(default_factory=lambda: _env("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("PORT", 8443))
    https: bool = field(default_factory=lambda: _env_bool("HTTPS", True))
    # za odwrotnym proxy z TLS (Caddy) serwer działa po HTTP, ale ciasteczko nadal musi mieć flagę Secure (NF-17)
    cookie_secure: bool = field(default_factory=lambda: _env_bool("COOKIE_SECURE", _env_bool("HTTPS", True)))

    # Uwierzytelnianie
    min_password_len: int = 12
    max_failed_attempts: int = 5
    lockout_s: int = 15 * 60
    session_idle_s: int = 30 * 60
    recovery_link_s: int = 15 * 60

    # Pliki
    max_files_per_job: int = 10
    max_duration_s: float = 30 * 60 + 0.5
    max_size_bytes: int = 20 * 1024 ** 3
    min_w: int = 1280
    min_h: int = 720
    max_w: int = 3840
    max_h: int = 2160
    upload_chunk: int = 8 * 1024 * 1024

    # Retencja
    retention_min_s: int = 5
    retention_max_s: int = 7 * 24 * 3600
    retention_default_s: int = 24 * 3600

    # Modele i przetwarzanie
    asr_model: str = field(default_factory=lambda: _env("ASR_MODEL", "large-v3-turbo"))
    asr_compute_type: str = field(default_factory=lambda: _env("ASR_COMPUTE", "int8_float16"))
    use_gpu: bool = field(default_factory=lambda: _env_bool("USE_GPU", True))
    face_every: int = 2
    plate_every: int = 2
    text_every: int = 5
    tile_4k: bool = True

    # Transmisje
    live_window_s: float = 5.0
    live_overlap_s: float = 1.0
    live_intervention_s: float = 3.0
    live_fail_closed_s: float = 12.0
    live_max_s: int = 30 * 60
    rtsp_server: str = field(default_factory=lambda: _env("RTSP_SERVER", "rtsp://127.0.0.1:8554"))
    rtsp_publish_user: str = field(default_factory=lambda: _env("RTSP_PUBLISH_USER", "anon_publisher"))
    # puste = hasła losowane przy pierwszym uruchomieniu i zapisywane w data/rtsp.json (load_rtsp_secrets)
    rtsp_publish_pass: str = field(default_factory=lambda: _env("RTSP_PUBLISH_PASS", ""))
    rtsp_read_user: str = field(default_factory=lambda: _env("RTSP_READ_USER", "odbiorca"))
    rtsp_read_pass: str = field(default_factory=lambda: _env("RTSP_READ_PASS", ""))

    @property
    def db_url(self) -> str:
        return _env("DB_URL", f"sqlite:///{(self.data_dir / 'anonimizator.db').as_posix()}")

    @property
    def vault_dir(self) -> Path:
        return self.data_dir / "vault"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.vault_dir, self.models_dir, self.work_dir, self.data_dir / "certs"):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()


def load_rtsp_secrets() -> Path:
    """Hasła serwera RTSP niepodane w zmiennych ANON_RTSP_* są losowane raz i trzymane w data/rtsp.json."""
    path = settings.data_dir / "rtsp.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    changed = False
    for attr in ("rtsp_publish_pass", "rtsp_read_pass"):
        if getattr(settings, attr):
            continue
        if not saved.get(attr):
            saved[attr] = secrets.token_urlsafe(18)
            changed = True
        setattr(settings, attr, saved[attr])
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    return path

_local_ffmpeg = BASE_DIR / "tools" / "ffmpeg" / "bin"
if settings.ffmpeg == "ffmpeg" and (_local_ffmpeg / "ffmpeg.exe").exists():
    settings.ffmpeg = str(_local_ffmpeg / "ffmpeg.exe")
    settings.ffprobe = str(_local_ffmpeg / "ffprobe.exe")


# Parametry, które administrator może stroić (WF-63). Zapisywane w tabeli settings.
DEFAULT_TUNABLES: dict = {
    "face_conf_mask": 0.50,
    "face_conf_review": 0.25,
    "plate_conf_mask": 0.50,
    "plate_conf_review": 0.25,
    "text_conf_mask": 0.50,
    "text_conf_review": 0.25,
    "reporter_sim_accept": 0.50,
    "reporter_sim_review": 0.35,
    "margin_face": 0.20,
    "margin_plate": 0.10,
    "margin_text": 0.10,
    "hold_s": 1.0,
    "asr_low_conf": 0.5,
    "beep_hz": 1000.0,
    "beep_dbfs": -20.0,
    "beep_margin_s": 0.10,
    "pitch_min_st": 3.0,
    "pitch_max_st": 6.0,
    "formant_min": 0.85,
    "formant_max": 1.20,
    "retention_files_s": 24 * 3600,
    "retention_live_s": 24 * 3600,
    "pii_categories": {
        "imie_nazwisko": True,
        "adres": True,
        "telefon": True,
        "email": True,
        "pesel_dokument": True,
        "rejestracja": True,
        "rachunek": True,
        "data_urodzenia": True,
    },
}
