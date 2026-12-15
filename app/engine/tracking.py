"""Śledzenie obiektów między klatkami (ByteTrack w wersji uproszczonej) z filtrem Kalmana."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment


@dataclass
class Detection:
    box: tuple[float, float, float, float]  # x, y, w, h
    score: float
    landmarks: np.ndarray | None = None
    raw: np.ndarray | None = None  # wiersz YuNet (15 wartości) do wyrównania twarzy


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a, b: [N,4] w formacie x,y,w,h."""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), dtype=np.float32)
    ax1, ay1 = a[:, 0:1], a[:, 1:2]
    ax2, ay2 = ax1 + a[:, 2:3], ay1 + a[:, 3:4]
    bx1, by1 = b[:, 0], b[:, 1]
    bx2, by2 = bx1 + b[:, 2], by1 + b[:, 3]
    iw = np.clip(np.minimum(ax2, bx2) - np.maximum(ax1, bx1), 0, None)
    ih = np.clip(np.minimum(ay2, by2) - np.maximum(ay1, by1), 0, None)
    inter = iw * ih
    union = a[:, 2:3] * a[:, 3:4] + b[:, 2] * b[:, 3] - inter
    return inter / np.maximum(union, 1e-6)


class KalmanBox:
    """Stan: cx, cy, w, h i prędkości (na klatkę)."""

    def __init__(self, box):
        x, y, w, h = box
        self.x = np.array([x + w / 2, y + h / 2, w, h, 0, 0, 0, 0], dtype=np.float64)
        self.P = np.diag([10, 10, 10, 10, 100, 100, 100, 100]).astype(np.float64)
        self.Q = np.diag([1, 1, 1, 1, 0.5, 0.5, 0.2, 0.2])
        self.R = np.diag([4, 4, 8, 8]).astype(np.float64)
        self.H = np.zeros((4, 8))
        self.H[:4, :4] = np.eye(4)

    def predict(self, dt: float = 1.0) -> None:
        F = np.eye(8)
        F[:4, 4:] = np.eye(4) * dt
        self.x = F @ self.x
        self.x[2:4] = np.maximum(self.x[2:4], 2)
        self.P = F @ self.P @ F.T + self.Q * dt

    def update(self, box) -> None:
        x, y, w, h = box
        z = np.array([x + w / 2, y + h / 2, w, h])
        scale = max(w, h) / 50.0
        R = self.R * max(scale, 0.2) ** 2
        S = self.H @ self.P @ self.H.T + R
        K = self.P @ self.H.T @ np.linalg.inv(S)
        self.x = self.x + K @ (z - self.H @ self.x)
        self.P = (np.eye(8) - K @ self.H) @ self.P

    @property
    def box(self) -> tuple[float, float, float, float]:
        cx, cy, w, h = self.x[:4]
        return (cx - w / 2, cy - h / 2, w, h)


@dataclass
class Track:
    id: int
    kf: KalmanBox
    start_frame: int
    last_frame: int
    hits: int = 1
    max_score: float = 0.0
    keyframes: list = field(default_factory=list)  # (frame, box, score)
    samples: list = field(default_factory=list)  # (frame, raw yunet row) do rozpoznawania reportera
    sims: list = field(default_factory=list)  # (frame, podobieństwo do profilu reportera) przez cały czas ścieżki
    alive: bool = True


def want_embedding(t: Track, frame: int, fps: float, review: float) -> bool:
    """Próbkowanie osadzeń przez całe życie ścieżki: gęsto, dopóki twarz może być reporterem."""
    if len(t.sims) < 3:
        return True
    last_f, last_s = t.sims[-1]
    if last_s >= review:
        return True
    return frame - last_f >= fps


def reporter_blocks(sims: list[tuple[int, float]], accept: float, review: float) -> list[dict]:
    """Dzieli próbki podobieństwa ścieżki na odcinki z decyzją: reporter / uncertain / masked.

    Reporter tylko w odcinku bez próbek poniżej progu przeglądu, z co najmniej 3 próbkami powyżej progu
    akceptacji i medianą powyżej niego. Krótkie (<3) serie niepewnych próbek należą do odcinka reportera
    tylko wtedy, gdy z obu stron otaczają je pewne próbki – seria na początku lub końcu jest maskowana.
    """
    if not sims:
        return []
    lab = ["A" if s >= accept else "R" if s >= review else "S" for _, s in sims]
    runs: list[list] = []  # [etykieta, i0, i1]
    for i, lb in enumerate(lab):
        if runs and runs[-1][0] == lb:
            runs[-1][2] = i
        else:
            runs.append([lb, i, i])
    keys = []
    for k, (lb, i0, i1) in enumerate(runs):
        if lb == "A":
            keys.append("P")
        elif lb == "S":
            keys.append("S")
        else:
            inner = 0 < k < len(runs) - 1 and runs[k - 1][0] == "A" and runs[k + 1][0] == "A" and i1 - i0 < 2
            keys.append("P" if inner else "U")
    blocks: list[list] = []
    for key, (_, i0, i1) in zip(keys, runs):
        if blocks and blocks[-1][0] == key:
            blocks[-1][2] = i1
        else:
            blocks.append([key, i0, i1])
    out = []
    for key, i0, i1 in blocks:
        vals = [s for _, s in sims[i0:i1 + 1]]
        med = float(np.median(vals))
        if key == "P":
            ok = sum(v >= accept for v in vals) >= 3 and med >= accept
            decision = "reporter" if ok else "uncertain"
        else:
            decision = "uncertain" if key == "U" else "masked"
        out.append({"f0": sims[i0][0], "f1": sims[i1][0], "decision": decision, "sim": med})
    return out


def is_reporter_now(sims: list[tuple[int, float]], accept: float, review: float) -> bool:
    blocks = reporter_blocks(sims, accept, review)
    return bool(blocks) and blocks[-1]["decision"] == "reporter" and blocks[-1]["f1"] == sims[-1][0]


class ByteTracker:
    def __init__(self, high: float, low: float, max_lost_frames: int, iou_thr: float = 0.2):
        self.high = high
        self.low = low
        self.max_lost = max_lost_frames
        self.iou_thr = iou_thr
        self.tracks: list[Track] = []
        self.finished: list[Track] = []
        self.next_id = 1
        self.last_frame: int | None = None

    def _associate(self, tracks: list[Track], dets: list[Detection]):
        if not tracks or not dets:
            return [], list(range(len(tracks))), list(range(len(dets)))
        tb = np.array([t.kf.box for t in tracks])
        db = np.array([d.box for d in dets])
        iou = iou_matrix(tb, db)
        # dodatkowo dopasowanie po odległości środków dla małych, szybkich obiektów
        tc = tb[:, :2] + tb[:, 2:] / 2
        dc = db[:, :2] + db[:, 2:] / 2
        dist = np.linalg.norm(tc[:, None] - dc[None], axis=2) / np.maximum(tb[:, None, 2:].max(axis=2), 1)
        # spójność rozmiaru: inna osoba w tym samym miejscu ma zwykle wyraźnie inną wielkość ramki
        rw = tb[:, None, 2] / np.maximum(db[None, :, 2], 1e-6)
        rh = tb[:, None, 3] / np.maximum(db[None, :, 3], 1e-6)
        size = np.maximum(np.maximum(rw, 1 / np.maximum(rw, 1e-6)), np.maximum(rh, 1 / np.maximum(rh, 1e-6)))
        ok = ((iou >= self.iou_thr) & (size <= 2.0)) | ((dist < 0.6) & (size <= 1.5))
        cost = 1 - iou + np.where(iou > 0, 0, np.clip(dist, 0, 3) * 0.3) + np.where(ok, 0, 10.0)
        rows, cols = linear_sum_assignment(cost)
        matches, ut, ud = [], set(range(len(tracks))), set(range(len(dets)))
        for r, c in zip(rows, cols):
            if ok[r, c]:
                matches.append((r, c))
                ut.discard(r)
                ud.discard(c)
        return matches, sorted(ut), sorted(ud)

    def update(self, frame: int, dets: list[Detection]) -> list[Track]:
        dt = 1.0 if self.last_frame is None else max(frame - self.last_frame, 1)
        self.last_frame = frame
        for t in self.tracks:
            t.kf.predict(dt)
        high = [d for d in dets if d.score >= self.high]
        low = [d for d in dets if self.low <= d.score < self.high]

        matches, ut, ud = self._associate(self.tracks, high)
        for ti, di in matches:
            self._apply(self.tracks[ti], frame, high[di])
        rest = [self.tracks[i] for i in ut]
        m2, ut2, ud_low = self._associate(rest, low)
        for ti, di in m2:
            self._apply(rest[ti], frame, low[di])
        for di in ud:
            self._new(frame, high[di])
        for di in ud_low:
            self._new(frame, low[di])

        alive = []
        for t in self.tracks:
            if frame - t.last_frame > self.max_lost:
                t.alive = False
                self.finished.append(t)
            else:
                alive.append(t)
        self.tracks = alive
        return self.tracks

    def predict_box(self, t: Track, frame: int) -> tuple[float, float, float, float]:
        """Prostokąt w klatce między detekcjami: ekstrapolacja stanu Kalmana (bez jego zmiany)."""
        dt = frame - self.last_frame if self.last_frame is not None else 0
        cx, cy, w, h = t.kf.x[:4] + t.kf.x[4:] * max(dt, 0)
        w, h = max(w, 2.0), max(h, 2.0)
        return (cx - w / 2, cy - h / 2, w, h)

    def _apply(self, t: Track, frame: int, d: Detection) -> None:
        t.kf.update(d.box)
        t.last_frame = frame
        t.hits += 1
        t.max_score = max(t.max_score, d.score)
        t.keyframes.append((frame, d.box, d.score))
        if d.raw is not None:
            t.samples.append((frame, d.raw))

    def _new(self, frame: int, d: Detection) -> None:
        t = Track(id=self.next_id, kf=KalmanBox(d.box), start_frame=frame, last_frame=frame,
                  max_score=d.score)
        t.keyframes.append((frame, d.box, d.score))
        if d.raw is not None:
            t.samples.append((frame, d.raw))
        self.next_id += 1
        self.tracks.append(t)

    def finish(self) -> list[Track]:
        self.finished.extend(self.tracks)
        self.tracks = []
        return sorted(self.finished, key=lambda t: t.start_frame)
