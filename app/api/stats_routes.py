"""Statystyki dla pliku i globalne, eksport CSV (WF-58..WF-61, rozdział 7.7)."""
from __future__ import annotations

import csv
import io
import statistics as st

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import Statistics, User, get_db, now
from ..security import auth

router = APIRouter(prefix="/api/stats", tags=["stats"])
FIELDS = ("words_muted", "faces", "plates", "text_regions", "voices_modified", "process_s", "rtf", "avg_fps",
          "bytes_in", "bytes_out", "duration_s", "frames")


def row_out(r: Statistics) -> dict:
    d = {f: getattr(r, f) for f in FIELDS}
    d.update({"id": r.id, "label": r.label, "kind": r.kind, "created_at": r.created_at})
    return d


@router.get("/files")
def file_stats(user: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    q = s.query(Statistics).filter(Statistics.owner_id == user.id).order_by(Statistics.created_at.desc())
    return [row_out(r) for r in q.limit(500)]


@router.get("/files/{sid}")
def one_file(sid: str, user: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    r = s.get(Statistics, sid)
    if not r or r.owner_id != user.id:
        raise HTTPException(404, "Nie znaleziono statystyk.")
    return row_out(r)


def _global(s: Session, days: int) -> dict:
    since = now() - days * 86400
    rows = s.query(Statistics).filter(Statistics.created_at >= since).all()
    sums = {f: sum(getattr(r, f) or 0 for r in rows) for f in FIELDS if f not in ("rtf", "avg_fps")}
    files = [r for r in rows if r.kind == "file"]
    live = [r for r in rows if r.kind == "live"]
    rtfs = [r.rtf for r in files if r.rtf]
    fps = [r.avg_fps for r in rows if r.avg_fps]
    n = max(len(rows), 1)
    return {
        "days": days, "files": len(files), "sessions": len(live), "sums": sums,
        "averages": {f: round(sums[f] / n, 2) for f in sums},
        "rtf_mean": round(st.mean(rtfs), 3) if rtfs else None,
        "rtf_median": round(st.median(rtfs), 3) if rtfs else None,
        "avg_fps": round(st.mean(fps), 1) if fps else None,
    }


@router.get("/global")
def global_stats(days: int = 30, _: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    return _global(s, max(1, min(days, 3650)))


@router.get("/export.csv")
def export_csv(scope: str = "files", days: int = 30, user: User = Depends(auth.current_user),
               s: Session = Depends(get_db, scope="function")):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    if scope == "global":
        g = _global(s, days)
        w.writerow(["okres_dni", "pliki", "sesje", "rtf_srednia", "rtf_mediana", "fps_sredni"] +
                   [f"suma_{f}" for f in g["sums"]])
        w.writerow([g["days"], g["files"], g["sessions"], g["rtf_mean"], g["rtf_median"], g["avg_fps"]] +
                   list(g["sums"].values()))
    else:
        w.writerow(["etykieta", "rodzaj", "data"] + list(FIELDS))
        for r in s.query(Statistics).filter(Statistics.owner_id == user.id).order_by(Statistics.created_at):
            w.writerow([r.label, r.kind, int(r.created_at)] + [getattr(r, f) for f in FIELDS])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=statystyki_{scope}.csv"})
