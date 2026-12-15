import os

import pytest

from app.db import db_session
from app.security import crypto


def test_bytes_roundtrip():
    key = os.urandom(32)
    blob = crypto.encrypt_bytes(key, b"tajne", b"aad")
    assert crypto.decrypt_bytes(key, blob, b"aad") == b"tajne"
    with pytest.raises(Exception):
        crypto.decrypt_bytes(key, blob, b"inne-aad")


def test_segmented_file_and_range(tmp_path):
    key = os.urandom(32)
    data = os.urandom(crypto.SEG * 2 + 12345)
    src, enc, out = tmp_path / "a.bin", tmp_path / "a.enc", tmp_path / "b.bin"
    src.write_bytes(data)
    crypto.encrypt_file(src, enc, key, b"job:media:orig")
    assert enc.stat().st_size == crypto.encrypted_size(len(data))
    assert crypto.plain_size(enc) == len(data)
    crypto.decrypt_to_file(enc, out, key, b"job:media:orig")
    assert out.read_bytes() == data
    start, end = crypto.SEG - 10, crypto.SEG * 2 + 5
    part = b"".join(crypto.iter_decrypt(enc, key, b"job:media:orig", start, end))
    assert part == data[start:end + 1] or part == data[start:end]


def test_segment_swap_detected(tmp_path):
    key = os.urandom(32)
    data = os.urandom(crypto.SEG * 2)
    src, enc = tmp_path / "a.bin", tmp_path / "a.enc"
    src.write_bytes(data)
    crypto.encrypt_file(src, enc, key, b"x")
    raw = bytearray(enc.read_bytes())
    raw[-1] ^= 1
    enc.write_bytes(bytes(raw))
    with pytest.raises(Exception):
        b"".join(crypto.iter_decrypt(enc, key, b"x"))


def test_crypto_shredding(db):
    with db_session() as s:
        k = crypto.create_key(s)
        kid = k.key_id
        s.flush()
        assert len(crypto.load_key(s, kid)) == 32
        crypto.destroy_key(s, kid)
        with pytest.raises(crypto.KeyDestroyed):
            crypto.load_key(s, kid)
