"""Model danych (rozdział 7.3) i dostęp do bazy."""
from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import (JSON, Boolean, Float, ForeignKey, Integer, LargeBinary, String, Text,
                        create_engine, event, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .config import DEFAULT_TUNABLES, settings


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> float:
    return time.time()


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    login: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))  # redaktor | uprawniony | admin
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    totp_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    recovery_codes: Mapped[list] = mapped_column(JSON, default=list)  # skróty Argon2id
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0)  # ochrona przed ponownym użyciem kodu
    # administrator, który utworzył konto lub ostatnio nadał hasło/2FA – nie może zatwierdzać wniosków
    # tej osoby (inaczej jedna osoba obeszłaby zasadę dwóch osób)
    provisioned_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class SessionToken(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(16))  # password | full
    created_at: Mapped[float] = mapped_column(Float, default=now)
    last_seen: Mapped[float] = mapped_column(Float, default=now)


class Key(Base):
    __tablename__ = "keys"
    key_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    wrapped_dek: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=now)
    destroyed_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class ReporterProfile(Base):
    __tablename__ = "reporters"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(128))
    consent_at: Mapped[float] = mapped_column(Float)
    consent_by: Mapped[str] = mapped_column(String(36))
    key_id: Mapped[str] = mapped_column(String(36))
    photos: Mapped[list] = mapped_column(JSON, default=list)  # ścieżki plików zaszyfrowanych
    embeddings_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=now)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(8), default="file")  # file | live
    config: Mapped[dict] = mapped_column(JSON)
    reporter_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="przesłane")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    queued_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    render_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    retention_s: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    key_id: Mapped[str] = mapped_column(String(36))


class MediaItem(Base):
    __tablename__ = "media"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    original_name_enc: Mapped[bytes] = mapped_column(LargeBinary)
    container: Mapped[str | None] = mapped_column(String(8), nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(8), nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    frames: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    received_bytes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="przesyłanie")
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    eta_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    proxy_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    plan_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    result_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    samples_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    analysis_started: Mapped[float | None] = mapped_column(Float, nullable=True)
    analysis_finished: Mapped[float | None] = mapped_column(Float, nullable=True)
    image_analysis_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    analyzed_frames: Mapped[int | None] = mapped_column(Integer, nullable=True)
    render_finished: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    plan_version: Mapped[int] = mapped_column(Integer, default=0)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=True)
    audio_streams: Mapped[int] = mapped_column(Integer, default=1)


class Statistics(Base):
    __tablename__ = "statistics"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    media_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    live_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    owner_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # file | live
    label: Mapped[str] = mapped_column(String(64))  # neutralna etykieta, bez danych osobowych
    words_muted: Mapped[int] = mapped_column(Integer, default=0)
    faces: Mapped[int] = mapped_column(Integer, default=0)
    plates: Mapped[int] = mapped_column(Integer, default=0)
    text_regions: Mapped[int] = mapped_column(Integer, default=0)
    voices_modified: Mapped[int] = mapped_column(Integer, default=0)
    process_s: Mapped[float] = mapped_column(Float, default=0.0)
    rtf: Mapped[float] = mapped_column(Float, default=0.0)
    avg_fps: Mapped[float] = mapped_column(Float, default=0.0)
    bytes_in: Mapped[int] = mapped_column(Integer, default=0)
    bytes_out: Mapped[int] = mapped_column(Integer, default=0)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    frames: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float, default=now)


class LiveSession(Base):
    __tablename__ = "live_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(36))
    source_url_enc: Mapped[bytes] = mapped_column(LargeBinary)
    started_at: Mapped[float] = mapped_column(Float, default=now)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    blackout: Mapped[bool] = mapped_column(Boolean, default=False)
    fail_closed_events: Mapped[int] = mapped_column(Integer, default=0)
    latency_p50_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_p95_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    record_path: Mapped[str | None] = mapped_column(String(512), nullable=True)


class RecoveryRequest(Base):
    __tablename__ = "recovery_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(36), index=True)
    requested_by: Mapped[str] = mapped_column(String(36))
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    case_no: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="oczekuje")
    created_at: Mapped[float] = mapped_column(Float, default=now)
    approved_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[float] = mapped_column(Float, default=now)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


engine = create_engine(settings.db_url, connect_args={"check_same_thread": False, "timeout": 30}
                       if settings.db_url.startswith("sqlite") else {})


if settings.db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    settings.ensure_dirs()
    Base.metadata.create_all(engine)
    if settings.db_url.startswith("sqlite"):
        with engine.begin() as conn:
            # proste migracje kolumn dodanych po pierwszym wdrożeniu
            have = {r[1] for r in conn.execute(text("PRAGMA table_info(users)"))}
            for col, ddl in (("totp_last_step", "INTEGER DEFAULT 0"), ("provisioned_by", "VARCHAR(36)")):
                if col not in have:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl}"))
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log "
                "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;"))
            conn.execute(text(
                "CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log "
                "BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;"))


@contextmanager
def db_session() -> Iterator[Session]:
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_db() -> Iterator[Session]:
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_tunables(s: Session) -> dict:
    row = s.get(Setting, "tunables")
    data = json.loads(row.value) if row else {}
    merged = json.loads(json.dumps(DEFAULT_TUNABLES))
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    return merged


def set_tunables(s: Session, values: dict) -> dict:
    current = get_tunables(s)
    for k, v in values.items():
        if k not in DEFAULT_TUNABLES:
            continue
        if isinstance(DEFAULT_TUNABLES[k], dict):
            current[k].update({kk: bool(vv) for kk, vv in v.items() if kk in DEFAULT_TUNABLES[k]})
        else:
            current[k] = type(DEFAULT_TUNABLES[k])(v)
    row = s.get(Setting, "tunables")
    if row:
        row.value = json.dumps(current)
    else:
        s.add(Setting(key="tunables", value=json.dumps(current)))
    return current
