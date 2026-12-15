"""Dziennik audytu tylko do dopisywania, z łańcuchem skrótów (WF-62, NF-21)."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import AuditLog, now

GENESIS = "0" * 64


def _digest(prev: str, ts: float, user_id: str | None, action: str, object_type: str | None,
            object_id: str | None, details: dict) -> str:
    payload = json.dumps([prev, round(ts, 6), user_id, action, object_type, object_id, details],
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _acquire_write_lock(s: Session) -> None:
    """Ostatni wpis wolno odczytać dopiero z blokadą zapisu bazy – inaczej dwie równoległe transakcje
    widzą ten sam poprzedni skrót i łańcuch się rozgałęzia. SQLite szereguje zapisujących, więc po tej
    instrukcji kolejność wpisów jest zgodna z kolejnością zatwierdzeń. Instrukcja nie zmienia żadnego wiersza."""
    if s.get_bind().dialect.name == "sqlite":
        s.execute(text("UPDATE audit_log SET id = id WHERE 0"))
    else:
        s.execute(text("LOCK TABLE audit_log IN EXCLUSIVE MODE"))


def audit(s: Session, user_id: str | None, action: str, object_type: str | None = None,
          object_id: str | None = None, **details) -> None:
    # bez blokady wątków: transakcja z kilkoma wpisami czekałaby na nią, trzymając blokadę bazy (zakleszczenie)
    _acquire_write_lock(s)
    last = s.query(AuditLog).order_by(AuditLog.id.desc()).first()
    prev = last.hash if last else GENESIS
    ts = now()
    h = _digest(prev, ts, user_id, action, object_type, object_id, details)
    s.add(AuditLog(ts=ts, user_id=user_id, action=action, object_type=object_type,
                   object_id=object_id, details=details, prev_hash=prev, hash=h))
    s.flush()


def verify_chain(s: Session) -> tuple[bool, int | None]:
    prev = GENESIS
    for row in s.query(AuditLog).order_by(AuditLog.id.asc()).yield_per(500):
        if row.prev_hash != prev or row.hash != _digest(prev, row.ts, row.user_id, row.action,
                                                        row.object_type, row.object_id, row.details or {}):
            return False, row.id
        prev = row.hash
    return True, None
