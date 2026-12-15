"""Profile reporterów: 3–10 zdjęć, walidacja twarzy, zgoda na dane biometryczne (WF-07, WF-08)."""
from __future__ import annotations

import io
import shutil
from pathlib import Path

import cv2
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..config import settings
from ..db import ReporterProfile, User, get_db, now
from ..security import auth, crypto
from ..security.audit import audit

router = APIRouter(tags=["reporters"])
admin_only = auth.require_role("admin")
SAME_PERSON = 0.363  # próg SFace (cosine) z OpenCV Zoo
MAX_PHOTO = 15 * 1024 * 1024


def _dir(rid: str) -> Path:
    return settings.vault_dir / "reporters" / rid


def _aad(rid: str, what: str) -> bytes:
    return f"reporter:{rid}:{what}".encode()


def _analyze_photo(data: bytes, name: str) -> tuple[np.ndarray, np.ndarray]:
    from ..engine.vision import face_detector, face_embedder
    if len(data) > MAX_PHOTO:
        raise ValueError(f"{name}: plik jest za duży (maks. 15 MB).")
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"{name}: dozwolone są tylko zdjęcia JPG lub PNG.")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"{name}: nie można odczytać zdjęcia.")
    scale = 1.0
    if max(img.shape[:2]) > 2000:
        scale = 2000 / max(img.shape[:2])
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    faces = [d for d in face_detector().detect(img) if d.score >= 0.6]
    if not faces:
        raise ValueError(f"{name}: na zdjęciu nie wykryto twarzy.")
    if len(faces) > 1:
        raise ValueError(f"{name}: na zdjęciu musi być dokładnie jedna twarz (wykryto {len(faces)}).")
    if faces[0].box[3] / scale < 112:
        raise ValueError(f"{name}: twarz ma wysokość {int(faces[0].box[3] / scale)} px, wymagane co najmniej 112 px.")
    return face_embedder().embed(img, faces[0].raw), img


def _save(s: Session, rp: ReporterProfile, photos: list[bytes], embs: list[np.ndarray]) -> None:
    key = crypto.load_key(s, rp.key_id)
    d = _dir(rp.id)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, data in enumerate(photos):
        p = d / f"photo{i}.enc"
        crypto.write_encrypted_bytes(p, key, _aad(rp.id, f"photo{i}"), data)
        paths.append(str(p))
    ep = d / "embeddings.enc"
    crypto.write_encrypted_bytes(ep, key, _aad(rp.id, "emb"), np.stack(embs).astype(np.float32).tobytes())
    rp.photos = paths
    rp.embeddings_path = str(ep)


def _load_photos(s: Session, rp: ReporterProfile) -> list[bytes]:
    key = crypto.load_key(s, rp.key_id)
    return [crypto.read_encrypted_bytes(Path(p), key, _aad(rp.id, f"photo{i}")) for i, p in enumerate(rp.photos)]


def _validate_set(items: list[tuple[str, bytes]]) -> tuple[list[bytes], list[np.ndarray], list[str]]:
    errors, photos, embs, names = [], [], [], []
    for name, data in items:
        try:
            e, _ = _analyze_photo(data, name)
            photos.append(data)
            embs.append(e)
            names.append(name)
        except ValueError as ex:
            errors.append(str(ex))
    # czy wszystkie zdjęcia przedstawiają tę samą osobę
    if len(embs) >= 2:
        M = np.stack(embs)
        sims = M @ M.T
        keep = []
        for i in range(len(embs)):
            others = [sims[i, j] for j in range(len(embs)) if j != i]
            if np.median(others) < SAME_PERSON:
                errors.append(f"{names[i]}: zdjęcie przedstawia prawdopodobnie inną osobę niż pozostałe.")
            else:
                keep.append(i)
        photos = [photos[i] for i in keep]
        embs = [embs[i] for i in keep]
    return photos, embs, errors


def out(rp: ReporterProfile, users: dict | None = None) -> dict:
    return {"id": rp.id, "name": rp.name, "photos": len(rp.photos or []), "consent_at": rp.consent_at,
            "consent_by": (users or {}).get(rp.consent_by, rp.consent_by), "created_at": rp.created_at}


@router.get("/api/reporters")
def list_reporters(_: User = Depends(auth.current_user), s: Session = Depends(get_db, scope="function")):
    users = {u.id: u.login for u in s.query(User)}
    return [out(r, users) for r in s.query(ReporterProfile).order_by(ReporterProfile.name)]


@router.post("/api/admin/reporters")
async def create_reporter(name: str = Form(...), consent: bool = Form(False), photos: list[UploadFile] = File(...),
                          admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    if not consent:
        raise HTTPException(400, "Wymagane potwierdzenie zgody reportera na przetwarzanie danych biometrycznych "
                                 "(art. 9 ust. 2 lit. a RODO).")
    name = name.strip()
    if not (2 <= len(name) <= 128):
        raise HTTPException(400, "Podaj nazwę profilu (2–128 znaków).")
    if not (3 <= len(photos) <= 10):
        raise HTTPException(400, "Profil wymaga od 3 do 10 zdjęć.")
    items = [(p.filename or f"zdjęcie {i + 1}", await p.read()) for i, p in enumerate(photos)]
    good, embs, errors = _validate_set(items)
    if len(good) < 3:
        raise HTTPException(400, {"message": "Za mało poprawnych zdjęć (wymagane co najmniej 3).", "errors": errors})
    key = crypto.create_key(s)
    rp = ReporterProfile(name=name, consent_at=now(), consent_by=admin.id, key_id=key.key_id)
    s.add(rp)
    s.flush()
    _save(s, rp, good, embs)
    audit(s, admin.id, "reporter.created", "reporter", rp.id, photos=len(good), consent=True)
    return {"reporter": out(rp), "rejected": errors}


@router.post("/api/admin/reporters/{rid}/photos")
async def add_photos(rid: str, photos: list[UploadFile] = File(...), admin: User = Depends(admin_only),
                     s: Session = Depends(get_db, scope="function")):
    rp = s.get(ReporterProfile, rid)
    if not rp:
        raise HTTPException(404, "Nie znaleziono profilu.")
    existing = _load_photos(s, rp)
    if len(existing) + len(photos) > 10:
        raise HTTPException(400, "Profil może mieć najwyżej 10 zdjęć.")
    items = [(f"zdjęcie {i + 1}", d) for i, d in enumerate(existing)]
    items += [(p.filename or "nowe zdjęcie", await p.read()) for p in photos]
    good, embs, errors = _validate_set(items)
    if len(good) < 3:
        raise HTTPException(400, {"message": "Za mało poprawnych zdjęć.", "errors": errors})
    _save(s, rp, good, embs)
    audit(s, admin.id, "reporter.photos_changed", "reporter", rp.id, photos=len(good))
    return {"reporter": out(rp), "rejected": errors}


@router.delete("/api/admin/reporters/{rid}/photos/{idx}")
def delete_photo(rid: str, idx: int, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    rp = s.get(ReporterProfile, rid)
    if not rp:
        raise HTTPException(404, "Nie znaleziono profilu.")
    photos = _load_photos(s, rp)
    if not (0 <= idx < len(photos)):
        raise HTTPException(404, "Nie ma takiego zdjęcia.")
    if len(photos) <= 3:
        raise HTTPException(400, "Profil musi mieć co najmniej 3 zdjęcia.")
    photos.pop(idx)
    good, embs, errors = _validate_set([(str(i), p) for i, p in enumerate(photos)])
    if len(good) < 3:
        raise HTTPException(400, "Po usunięciu tego zdjęcia profil miałby mniej niż 3 poprawne zdjęcia. "
                                 "Najpierw dodaj nowe zdjęcia." + (" " + " ".join(errors) if errors else ""))
    _save(s, rp, good, embs)
    audit(s, admin.id, "reporter.photo_deleted", "reporter", rp.id)
    return {"reporter": out(rp)}


@router.get("/api/admin/reporters/{rid}/photos/{idx}")
def get_photo(rid: str, idx: int, _: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    rp = s.get(ReporterProfile, rid)
    if not rp or not (0 <= idx < len(rp.photos)):
        raise HTTPException(404, "Nie znaleziono zdjęcia.")
    data = _load_photos(s, rp)[idx]
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    img = cv2.resize(img, None, fx=240 / img.shape[0], fy=240 / img.shape[0])
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return Response(buf.tobytes(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.patch("/api/admin/reporters/{rid}")
def rename(rid: str, body: dict, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    rp = s.get(ReporterProfile, rid)
    if not rp:
        raise HTTPException(404, "Nie znaleziono profilu.")
    name = str(body.get("name", "")).strip()
    if not (2 <= len(name) <= 128):
        raise HTTPException(400, "Podaj nazwę profilu (2–128 znaków).")
    rp.name = name
    audit(s, admin.id, "reporter.renamed", "reporter", rp.id)
    return out(rp)


@router.delete("/api/admin/reporters/{rid}")
def delete_reporter(rid: str, admin: User = Depends(admin_only), s: Session = Depends(get_db, scope="function")):
    rp = s.get(ReporterProfile, rid)
    if not rp:
        raise HTTPException(404, "Nie znaleziono profilu.")
    crypto.destroy_key(s, rp.key_id)
    shutil.rmtree(_dir(rp.id), ignore_errors=True)
    s.delete(rp)
    audit(s, admin.id, "reporter.deleted", "reporter", rid)
    return {"ok": True}
