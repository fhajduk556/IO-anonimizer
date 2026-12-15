"""Sejf: ścieżki plików zaszyfrowanych i operacje na planie maskowania."""
from __future__ import annotations

import json
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy.orm import Session

from .config import settings
from .db import Job, MediaItem
from .engine.plan import strip_runtime
from .security import crypto


def job_dir(job_id: str) -> Path:
    return settings.vault_dir / job_id


def vault_path(m: MediaItem, kind: str) -> Path:
    return job_dir(m.job_id) / f"{m.id}.{kind}.enc"


def aad(m: MediaItem, kind: str) -> bytes:
    return f"{m.job_id}:{m.id}:{kind}".encode()


def job_key(s: Session, job: Job) -> bytes:
    return crypto.load_key(s, job.key_id)


def load_plan(s: Session, m: MediaItem, key: bytes | None = None) -> dict:
    job = s.get(Job, m.job_id)
    key = key or job_key(s, job)
    return json.loads(crypto.read_encrypted_bytes(Path(m.plan_path), key, aad(m, "plan")))


def save_plan(s: Session, m: MediaItem, plan: dict, key: bytes | None = None) -> None:
    job = s.get(Job, m.job_id)
    key = key or job_key(s, job)
    path = vault_path(m, "plan")
    data = json.dumps(strip_runtime(plan), ensure_ascii=False, separators=(",", ":")).encode()
    crypto.write_encrypted_bytes(path, key, aad(m, "plan"), data)
    m.plan_path = str(path)
    m.plan_version = (m.plan_version or 0) + 1


def original_name(s: Session, m: MediaItem, key: bytes | None = None) -> str:
    job = s.get(Job, m.job_id)
    key = key or job_key(s, job)
    return crypto.decrypt_bytes(key, m.original_name_enc, aad(m, "name")).decode()


@contextmanager
def workspace(tag: str) -> Iterator[Path]:
    """Katalog roboczy na odszyfrowane dane – usuwany po zakończeniu etapu (WF-57)."""
    d = settings.work_dir / f"{tag}-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def purge_job_files(job_id: str) -> bool:
    """Zwraca False, gdy katalogu nie udało się usunąć w całości (należy ponowić)."""
    d = job_dir(job_id)
    shutil.rmtree(d, ignore_errors=True)
    return not d.exists()


def clean_work_dir() -> None:
    if settings.work_dir.exists():
        for p in settings.work_dir.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
