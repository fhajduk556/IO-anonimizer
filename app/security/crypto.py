"""Szyfrowanie AES-256-GCM (rozdział 7.5).

Klucz główny opakowuje klucze zadań (DEK). Pliki są szyfrowane segmentami po 1 MiB,
każdy z unikalnym nonce i danymi uwierzytelnianymi (kontekst + numer segmentu),
co uniemożliwia podmianę i przestawianie segmentów oraz pozwala na odczyt strumieniowy
i dostęp swobodny (HTTP Range) bez odszyfrowywania całości.
"""
from __future__ import annotations

import os
import secrets
import struct
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.orm import Session

from ..config import settings
from ..db import Key, now

MAGIC = b"ANV1"
SEG = 1024 * 1024
NONCE = 12
TAG = 16
HEADER = len(MAGIC) + 4
ENC_SEG = SEG + NONCE + TAG

_master: bytes | None = None


class KeyDestroyed(Exception):
    pass


def master_key() -> bytes:
    global _master
    if _master is not None:
        return _master
    path = settings.master_key_file or (settings.data_dir / "master.key")
    if not path.exists():
        if settings.master_key_file:
            raise RuntimeError(f"Brak pliku klucza głównego: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    data = path.read_bytes()
    if len(data) != 32:
        raise RuntimeError("Klucz główny musi mieć 32 bajty")
    _master = data
    return data


def encrypt_bytes(key: bytes, data: bytes, aad: bytes = b"") -> bytes:
    nonce = secrets.token_bytes(NONCE)
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def decrypt_bytes(key: bytes, blob: bytes, aad: bytes = b"") -> bytes:
    return AESGCM(key).decrypt(blob[:NONCE], blob[NONCE:], aad)


def create_key(s: Session) -> Key:
    dek = secrets.token_bytes(32)
    k = Key()
    k.key_id = os.urandom(16).hex()
    k.wrapped_dek = encrypt_bytes(master_key(), dek, k.key_id.encode())
    k.created_at = now()
    s.add(k)
    s.flush()
    return k


def load_key(s: Session, key_id: str) -> bytes:
    k = s.get(Key, key_id)
    if k is None or k.wrapped_dek is None:
        raise KeyDestroyed(key_id)
    return decrypt_bytes(master_key(), k.wrapped_dek, key_id.encode())


def destroy_key(s: Session, key_id: str) -> None:
    k = s.get(Key, key_id)
    if k and k.wrapped_dek is not None:
        k.wrapped_dek = None
        k.destroyed_at = now()


def _seg_aad(aad: bytes, index: int) -> bytes:
    return aad + b"|" + struct.pack(">Q", index)


def encrypted_size(plain_size: int) -> int:
    full, rest = divmod(plain_size, SEG)
    return HEADER + full * ENC_SEG + (rest + NONCE + TAG if rest else 0)


def plain_size(path: Path) -> int:
    enc = path.stat().st_size - HEADER
    if enc <= 0:
        return 0
    full, rest = divmod(enc, ENC_SEG)
    return full * SEG + (rest - NONCE - TAG if rest else 0)


class SegmentWriter:
    """Zapis strumieniowy. Dane są buforowane do pełnego segmentu."""

    def __init__(self, path: Path, key: bytes, aad: bytes, append: bool = False):
        self.path = path
        self.aes = AESGCM(key)
        self.aad = aad
        self.buf = bytearray()
        if append and path.exists() and path.stat().st_size >= HEADER:
            size = plain_size(path)
            if size % SEG:
                raise ValueError("Nie można dopisywać do pliku z niepełnym segmentem")
            self.index = size // SEG
            self.f: BinaryIO = open(path, "r+b")
            self.f.seek(encrypted_size(size))
            self.f.truncate()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.index = 0
            self.f = open(path, "wb")
            self.f.write(MAGIC + struct.pack(">I", SEG))

    def _flush_segment(self, data: bytes) -> None:
        nonce = secrets.token_bytes(NONCE)
        self.f.write(nonce + self.aes.encrypt(nonce, data, _seg_aad(self.aad, self.index)))
        self.index += 1

    def write(self, data: bytes) -> None:
        self.buf += data
        while len(self.buf) >= SEG:
            self._flush_segment(bytes(self.buf[:SEG]))
            del self.buf[:SEG]

    def close(self) -> None:
        if self.buf:
            self._flush_segment(bytes(self.buf))
            self.buf.clear()
        self.f.flush()
        os.fsync(self.f.fileno())
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.close()
        else:
            self.f.close()


def truncate_to(path: Path, plain_bytes: int) -> None:
    """Przycina plik do stanu odpowiadającego plain_bytes (wznawianie przesyłania)."""
    if not path.exists():
        return
    target = encrypted_size(plain_bytes) if plain_bytes else HEADER
    with open(path, "r+b") as f:
        f.truncate(target)


def iter_decrypt(path: Path, key: bytes, aad: bytes, start: int = 0, end: int | None = None) -> Iterator[bytes]:
    """Odszyfrowuje zakres [start, end) tekstu jawnego."""
    aes = AESGCM(key)
    total = plain_size(path)
    end = total if end is None else min(end, total)
    if start >= end:
        return
    with open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError("Nieprawidłowy format pliku zaszyfrowanego")
        seg = start // SEG
        while seg * SEG < end:
            f.seek(HEADER + seg * ENC_SEG)
            blob = f.read(ENC_SEG)
            plain = aes.decrypt(blob[:NONCE], blob[NONCE:], _seg_aad(aad, seg))
            seg_start = seg * SEG
            lo = max(start - seg_start, 0)
            hi = min(end - seg_start, len(plain))
            yield plain[lo:hi]
            seg += 1


def encrypt_file(src: Path, dst: Path, key: bytes, aad: bytes) -> int:
    size = 0
    with open(src, "rb") as f, SegmentWriter(dst, key, aad) as w:
        while chunk := f.read(SEG * 4):
            w.write(chunk)
            size += len(chunk)
    return size


def decrypt_to_file(src: Path, dst: Path, key: bytes, aad: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as f:
        for chunk in iter_decrypt(src, key, aad):
            f.write(chunk)


def write_encrypted_bytes(dst: Path, key: bytes, aad: bytes, data: bytes) -> None:
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    with SegmentWriter(tmp, key, aad) as w:
        w.write(data)
    os.replace(tmp, dst)


def read_encrypted_bytes(src: Path, key: bytes, aad: bytes) -> bytes:
    return b"".join(iter_decrypt(src, key, aad))


def write_chunks(dst: Path, key: bytes, aad: bytes, chunks: Iterable[bytes]) -> None:
    with SegmentWriter(dst, key, aad) as w:
        for c in chunks:
            w.write(c)


def secure_delete(path: Path | str | None) -> None:
    """Usuwa plik. Przy kluczu zniszczonym (crypto-shredding) treść jest i tak nieczytelna."""
    if not path:
        return
    p = Path(path)
    try:
        if p.is_dir():
            for child in p.iterdir():
                secure_delete(child)
            p.rmdir()
        elif p.exists():
            p.unlink()
    except OSError:
        pass
