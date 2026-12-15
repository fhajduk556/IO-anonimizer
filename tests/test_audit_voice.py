import numpy as np
import pytest
from sqlalchemy import text

from app.db import db_session
from app.engine import voice
from app.security.audit import audit, verify_chain


def test_audit_chain_and_append_only(db):
    with db_session() as s:
        audit(s, None, "test.a", "x", "1", k=1)
        audit(s, None, "test.b", "x", "2", k=2)
    with db_session() as s:
        ok, broken = verify_chain(s)
        assert ok and broken is None
    with pytest.raises(Exception):
        with db_session() as s:
            s.execute(text("UPDATE audit_log SET action='zmienione' WHERE action='test.a'"))
    with pytest.raises(Exception):
        with db_session() as s:
            s.execute(text("DELETE FROM audit_log"))


def test_audit_chain_concurrent_writers(db):
    import threading
    import time

    from app.db import User

    def writer(i: int) -> None:
        with db_session() as s:
            s.query(User).first()  # odczyt przed zapisem, jak w typowym żądaniu
            audit(s, None, "test.concurrent", "x", str(i))
            time.sleep(0.02)  # transakcja otwarta, gdy inne wątki próbują pisać
            audit(s, None, "test.concurrent.2", "x", str(i))

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with db_session() as s:
        assert verify_chain(s) == (True, None)


def test_beep_level_and_margins():
    sr = 16000
    audio = np.zeros(sr * 3, np.float32)
    out = voice.apply_beeps(audio, sr, [(1.0, 1.5)], hz=1000.0, dbfs=-20.0, margin=0.1)
    seg = out[int(1.0 * sr):int(1.5 * sr)]
    rms_db = 20 * np.log10(np.sqrt(np.mean(seg ** 2)) * np.sqrt(2) + 1e-12)
    assert -21.5 < rms_db < -18.5
    assert np.abs(out[int(0.95 * sr)]) > 0 or np.abs(out[int(0.92 * sr):int(0.98 * sr)]).max() > 0
    assert np.abs(out[: int(0.85 * sr)]).max() == 0


def test_random_params_in_range():
    t = {"pitch_min_st": 3.0, "pitch_max_st": 6.0, "formant_min": 0.85, "formant_max": 1.20}
    for _ in range(50):
        p = voice.random_params(t)
        assert 3.0 <= abs(p["pitch_semitones"]) <= 6.0
        assert 0.85 <= p["formant_ratio"] <= 1.20


def test_merge_ranges():
    assert voice.merge_ranges([(0, 1), (0.5, 2), (3, 4)]) == [(0, 2), (3, 4)]
