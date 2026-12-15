"""Audit scratch (CPU only): drive LiveSessionRunner threads with a fake RTSP input, fake face detector and a
fake encoder, and count output frames in which the (green) 'face' is visible = unmasked leak.

python tools/audit_eng_live.py [scenario ...]   scenarios: base crash slow blackout race embcrash
"""
import collections
import queue
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.config import DEFAULT_TUNABLES, settings  # noqa: E402
from app.engine import live as live_mod, vision  # noqa: E402
from app.engine.live import SR, FrameSlot, LiveSessionRunner  # noqa: E402
from app.engine.tracking import Detection  # noqa: E402

W, H, FPS = 1280, 720, 25.0
WORK = ROOT / "testdata" / "audit_eng" / "live_work"
WORK.mkdir(parents=True, exist_ok=True)


def green(img):
    return (img[:, :, 1] == 255) & (img[:, :, 0] == 0) & (img[:, :, 2] == 0)


class FakeDet:
    def __init__(self, mode, t0):
        self.mode, self.t0 = mode, t0
        self.calls = 0

    def detect(self, frame):
        self.calls += 1
        el = time.monotonic() - self.t0
        if self.mode == "crash" and 6.0 <= el < 6.3:
            raise RuntimeError("CUDA failure (simulated transient)")
        if self.mode == "slow":
            time.sleep(0.12)
        m = green(frame)
        ys, xs = np.nonzero(m)
        if len(xs) == 0:
            return []
        x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        return [Detection((float(x1), float(y1), float(x2 - x1), float(y2 - y1)), 0.9,
                          raw=np.zeros(15, np.float32))]


class FakeProc:
    def __init__(self):
        self.stdin = self

    def poll(self):
        return None

    def write(self, b):
        pass

    def close(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def run(scenario, duration=16.0, speed=5, appear=75):
    t0 = time.monotonic()
    det = FakeDet(scenario, t0)
    vision.face_detector = lambda: det
    if scenario == "embcrash":
        class BadEmb:
            def embed(self, f, raw):
                raise ValueError("alignCrop failed (simulated)")
        vision.face_embedder = lambda: BadEmb()
    if scenario == "swap":
        # reporter do t=8 s, potem obca osoba w tym samym miejscu (cięcie montażowe)
        class SwapEmb:
            def embed(self, f, raw):
                v = np.ones(128, np.float32) / np.sqrt(128)
                return v if time.monotonic() - t0 < 8.0 else -v
        vision.face_embedder = lambda: SwapEmb()
    tun = dict(DEFAULT_TUNABLES)
    cfg = {"face": True, "txt": {"plates": False, "other": False}, "voice": {"mute_pii": False, "modify": False}}
    embs = [np.ones(128, np.float32) / np.sqrt(128)] if scenario in ("embcrash", "swap") else []
    r = LiveSessionRunner("audit", "audit", "rtsp://fake", cfg, tun, embs, False, WORK)
    r.delay = 2.0
    stats = collections.Counter()
    out_log = []  # (t, is_black, leak)

    def fake_input():
        r.fps, r.size = FPS, (W, H)
        r.state = "działa"
        seq = 0
        start = time.monotonic()
        while not r.stop_ev.is_set() and time.monotonic() - start < duration:
            target = start + seq / FPS
            now = time.monotonic()
            if target > now:
                time.sleep(target - now)
            now = time.monotonic()
            img = np.full((H, W, 3), 120, np.uint8)
            if seq >= appear:
                x = 100 + (speed * (seq - appear)) % 1000
                img[300:380, x:x + 70] = (0, 255, 0)
            slot = FrameSlot(seq, now, img)
            seq += 1
            r.in_frames += 1
            pcm = np.zeros(int(SR / FPS), np.float32)
            with r.lock:
                r.frames.append(slot)
                r.analysis_q.append(slot)
                while r.frames and now - r.frames[0].arrival > r.delay + 5:
                    r.frames.popleft()
                while len(r.analysis_q) > int(r.fps * 10):
                    r.analysis_q.popleft()
                if r.audio_t0 is None:
                    r.audio_t0 = now
                r._raw_write(pcm)
        r.stop_ev.set()
    fake_input.__name__ = "_input"

    def fake_start_encoder():
        r.ffmpeg = FakeProc()
        r.enc_log = open(WORK / "encoder.log", "wb")
        r.vq = queue.Queue(maxsize=int(r.fps * 3))
        r.aq = queue.Queue(maxsize=int(r.fps * 3))
        r.enc_error = None

        def vw():
            while (d := r.vq.get()) is not None:
                img = np.frombuffer(d, np.uint8).reshape(H, W, 3)
                leak = int(green(img).sum())
                black = not img.any()
                out_log.append((time.monotonic() - t0, black, leak))

        def aw():
            while r.aq.get() is not None:
                pass
        r.enc_threads = [threading.Thread(target=vw, daemon=True), threading.Thread(target=aw, daemon=True)]
        for t in r.enc_threads:
            t.start()
        return 0

    r._input = fake_input
    r._start_encoder = fake_start_encoder
    r.start()
    blackout_at = None
    fc_trace = []
    while not r.stop_ev.is_set():
        el = time.monotonic() - t0
        if scenario == "blackout" and blackout_at is None and el >= 8.0:
            blackout_at = time.monotonic() - t0
            r.set_blackout(True)
        fc_trace.append((round(el, 1), r.fail_closed))
        time.sleep(0.1)
    r.wait(10)
    alive = {t.name: t.is_alive() for t in r.threads}
    leaks = [(round(t, 2), n) for t, b, n in out_log if n > 0]
    nonblack_after = lambda ts: sum(1 for t, b, n in out_log if t > ts and not b)
    print(f"\n=== {scenario}: out frames={len(out_log)} analysed={r.analyzed} det calls={det.calls} "
          f"fail_closed_events={r.fail_closed_events}")
    print("  leaked frames (green visible):", len(leaks), leaks[:8])
    print("  alarms:", [a["msg"][:90] for a in r.alarms])
    if scenario in ("crash", "embcrash"):
        print("  non-black output frames after t=7.5 s:", nonblack_after(7.5),
              "| fail_closed at end:", fc_trace[-1] if fc_trace else None)
    if scenario == "blackout":
        first_black = next((t for t, b, n in out_log if t >= blackout_at and b), None)
        print(f"  blackout requested at {blackout_at:.2f} s, first black frame queued at "
              f"{first_black:.2f} s (+{(first_black - blackout_at) * 1000:.0f} ms, encoder queue cap "
              f"{int(FPS * 3)} frames = 3 s not flushed)")
    if scenario == "slow":
        print("  (detector 120 ms/call, object moves", speed, "px/frame)")
    if scenario == "swap":
        after = [x for x in leaks if x[0] > 8.0 + r.delay + 0.05]
        before = [x for x in leaks if x[0] <= 8.0 + r.delay - 0.5]
        print(f"  reporter visible before swap: {len(before)} frames (expected), stranger leaked after swap: {len(after)}",
              after[:8])


def race(iters=3_000_000):
    """Same unlocked expression as live.py:535 vs a popping thread."""
    q = collections.deque()
    errors = 0
    stop = False

    class S:
        arrival = 1.0

    def churn():
        while not stop:
            q.append(S())
            try:
                q.popleft()
            except IndexError:
                pass
    th = threading.Thread(target=churn, daemon=True)
    th.start()
    for _ in range(iters):
        try:
            _ = q[0].arrival if q else None
        except IndexError:
            errors += 1
    stop = True
    print(f"\n=== race: IndexError from `analysis_q[0].arrival if analysis_q else None` in {iters} checks: {errors}")


if __name__ == "__main__":
    sc = sys.argv[1:] or ["base", "crash", "slow", "blackout", "embcrash", "race"]
    for s in sc:
        name, _, spd = s.partition(":")
        if name == "race":
            race()
        elif name == "slow":
            run(name, speed=int(spd or 20))
        else:
            run(name, speed=int(spd or 5))
