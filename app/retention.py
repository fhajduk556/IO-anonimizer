"""Retencja i crypto-shredding (WF-54, WF-55, NF-20).

Co sekundę: zadania po terminie tracą klucz (dane natychmiast nieczytelne), potem pliki są usuwane.
"""
from __future__ import annotations

import logging
import threading

from .db import Job, LiveSession, MediaItem, db_session, now
from .security import crypto
from .security.audit import audit
from .storage import purge_job_files

log = logging.getLogger("anon.retention")
STALE_UPLOAD_S = 24 * 3600


def expire_job(s, job: Job, user_id: str | None, reason: str) -> None:
    crypto.destroy_key(s, job.key_id)
    job.status = "wygasłe"
    for m in s.query(MediaItem).filter(MediaItem.job_id == job.id):
        m.status = "wygasłe"
        m.original_path = m.proxy_path = m.plan_path = m.result_path = m.samples_path = None
        m.progress, m.eta_s = 0.0, None
    for ls in s.query(LiveSession).filter(LiveSession.job_id == job.id):
        ls.record_path = None
    audit(s, user_id, f"job.{reason}", "job", job.id)


class RetentionService:
    def __init__(self):
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="retention", daemon=True)
        self._lock = threading.Lock()
        self.pending_purge: list[str] = []  # dopisywane z wątków żądań (ręczne usunięcie)

    def start(self) -> None:
        self.thread.start()

    def request_purge(self, job_id: str) -> None:
        with self._lock:
            self.pending_purge.append(job_id)

    @staticmethod
    def _assign_missing_deadlines(s, t: float) -> None:
        """Zadania zakończone bez analizy (błąd, przerwanie, nieudane zamknięcie transmisji) też podlegają
        retencji – liczonej od zakończenia, a gdy go brak, od utworzenia."""
        for job in s.query(Job).filter(Job.status.in_(("błąd", "przerwane")), Job.expires_at.is_(None)):
            job.expires_at = (job.finished_at or job.created_at) + job.retention_s
        live = (s.query(Job, LiveSession).join(LiveSession, LiveSession.job_id == Job.id)
                .filter(Job.kind == "live", Job.status == "analiza", Job.expires_at.is_(None),
                        LiveSession.ended_at.isnot(None)))
        for job, ls in live:
            job.status, job.finished_at = "przerwane", job.finished_at or ls.ended_at
            job.expires_at = ls.ended_at + job.retention_s

    def tick(self) -> None:
        t = now()
        purge: list[str] = []
        with db_session() as s:
            self._assign_missing_deadlines(s, t)
            s.flush()
            q = s.query(Job).filter(Job.status != "wygasłe", Job.expires_at.isnot(None), Job.expires_at <= t)
            for job in q:
                expire_job(s, job, None, "expired")
                purge.append(job.id)
            stale = s.query(Job).filter(Job.status == "przesłane", Job.expires_at.is_(None),
                                        Job.created_at < t - STALE_UPLOAD_S)
            for job in stale:
                expire_job(s, job, None, "abandoned")
                purge.append(job.id)
        with self._lock:
            purge += self.pending_purge
            self.pending_purge = []
        # klucz zniszczony – teraz pliki; nieudane usunięcie (np. plik zablokowany w Windows) ponawiamy
        failed = [jid for jid in dict.fromkeys(purge) if not purge_job_files(jid)]
        if failed:
            with self._lock:
                self.pending_purge += failed

    def loop(self) -> None:
        while not self.stop.wait(1.0):
            try:
                self.tick()
            except Exception:
                log.exception("Błąd retencji")


retention = RetentionService()
