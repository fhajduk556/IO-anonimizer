"""Detektory obrazu ukryte za wspólnym interfejsem (NF-28).

* Twarze: YuNet (OpenCV Zoo, MIT) – uruchamiany na CUDA przez ONNX Runtime, z własnym
  dekodowaniem wyjść identycznym jak w cv2.FaceDetectorYN; w razie braku CUDA – OpenCV DNN.
* Rozpoznanie reportera: SFace (OpenCV Zoo, Apache 2.0) przez cv2.FaceRecognizerSF.
* Tekst w kadrze: detektor DB z PP-OCR (Apache 2.0) na CUDA; fallback cv2.dnn_TextDetectionModel_DB.
* Tablice rejestracyjne: YOLOv9-t (open-image-models, MIT), wersja end2end z NMS w grafie.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import cv2
import numpy as np

from .gpu import ort_session
from .models import model_path
from .tracking import Detection

log = logging.getLogger("anon.vision")


def nms(boxes: np.ndarray, scores: np.ndarray, thr: float = 0.3) -> list[int]:
    if len(boxes) == 0:
        return []
    idx = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), 0.0, thr)
    return [int(i) for i in np.array(idx).reshape(-1)]


def tiles(w: int, h: int, tw: int, th: int, overlap: int) -> list[tuple[int, int, int, int]]:
    xs = list(range(0, max(w - tw, 0) + 1, max(tw - overlap, 1)))
    ys = list(range(0, max(h - th, 0) + 1, max(th - overlap, 1)))
    if xs[-1] + tw < w:
        xs.append(w - tw)
    if ys[-1] + th < h:
        ys.append(h - th)
    return [(x, y, min(tw, w), min(th, h)) for y in ys for x in xs]


class _GraphRunner:
    """IO binding + CUDA Graph dla modeli o stałych kształtach – mniejszy narzut uruchamiania kerneli (WDDM)."""

    def __init__(self, path, shape: tuple[int, ...]):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.log_severity_level = 3
        o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(str(path), sess_options=o, providers=[
            ("CUDAExecutionProvider", {"device_id": 0, "enable_cuda_graph": "1", "cudnn_conv_algo_search": "HEURISTIC"})])
        self.inp = ort.OrtValue.ortvalue_from_numpy(np.zeros(shape, np.float32), "cuda", 0)
        self.bind = self.sess.io_binding()
        self.bind.bind_ortvalue_input(self.sess.get_inputs()[0].name, self.inp)
        self.names, self.outs = [], []
        for out in self.sess.get_outputs():
            ov = ort.OrtValue.ortvalue_from_shape_and_type([int(d) for d in out.shape], np.float32, "cuda", 0)
            self.bind.bind_ortvalue_output(out.name, ov)
            self.names.append(out.name)
            self.outs.append(ov)
        # CUDA EP trzyma graf w kontekście wątku, a podczas przechwytywania inne sesje CUDA w procesie
        # kończą się błędem – dlatego wszystkie wywołania idą przez jeden wątek, a przechwycenie
        # (po kilku zwykłych przebiegach) następuje tutaj, przy rozgrzewaniu modeli
        self.exec = ThreadPoolExecutor(1, thread_name_prefix="yunet-graph")
        for _ in range(4):
            self.run(np.zeros(shape, np.float32))

    def _run(self, x: np.ndarray) -> dict:
        self.inp.update_inplace(np.ascontiguousarray(x, np.float32))
        self.sess.run_with_iobinding(self.bind)
        return dict(zip(self.names, [o.numpy() for o in self.outs]))

    def run(self, x: np.ndarray) -> dict:
        return self.exec.submit(self._run, x).result()


# ---------------------------------------------------------------- twarze (YuNet)

class FaceDetector:
    STRIDES = (8, 16, 32)

    def __init__(self, score_floor: float = 0.25, max_side: int = 1920):
        self.path = model_path("yunet")
        self.floor = score_floor
        self.max_side = max_side
        self.lock = threading.Lock()
        self.sess = None
        self.cv = None
        self.fixed = None
        self.batch = False
        try:
            sess = ort_session(self.path)
            if sess.get_providers()[0] == "CUDAExecutionProvider":
                self.sess = sess
                inp = sess.get_inputs()[0]
                self.input_name = inp.name
                self.outputs = [o.name for o in sess.get_outputs()]
                if not self._dynamic(sess):
                    self.fixed = (int(inp.shape[3]), int(inp.shape[2]))
                    self.batch = not isinstance(inp.shape[0], int)
        except Exception as e:
            log.warning("YuNet przez ONNX Runtime niedostępny: %s", e)
        self.graph = None
        if self.fixed and not self.batch:
            try:
                self.graph = _GraphRunner(self.path, (1, 3, self.fixed[1], self.fixed[0]))
            except Exception as e:
                log.info("CUDA Graph dla YuNet niedostępny (%s) – zwykłe wywołania", e)
        if self.sess is None:
            self.cv = cv2.FaceDetectorYN.create(str(self.path), "", (320, 320), score_floor, 0.3, 5000)
            try:
                if cv2.cuda.getCudaEnabledDeviceCount() > 0:
                    self.cv = cv2.FaceDetectorYN.create(str(self.path), "", (320, 320), score_floor, 0.3, 5000,
                                                        cv2.dnn.DNN_BACKEND_CUDA, cv2.dnn.DNN_TARGET_CUDA)
            except Exception:
                pass
        self.backend = "onnxruntime-cuda" if self.sess else "opencv"

    @staticmethod
    def _dynamic(sess) -> bool:
        shape = sess.get_inputs()[0].shape
        return not all(isinstance(s, int) for s in shape[2:])

    def _run(self, img: np.ndarray) -> np.ndarray:
        """Zwraca [N,15]: x,y,w,h, 5 punktów charakterystycznych, wynik."""
        h, w = img.shape[:2]
        if self.sess is None:
            with self.lock:
                self.cv.setInputSize((w, h))
                _, faces = self.cv.detect(img)
            return faces if faces is not None else np.zeros((0, 15), np.float32)
        pw, ph = (w + 31) // 32 * 32, (h + 31) // 32 * 32
        blob = np.zeros((1, 3, ph, pw), np.float32)
        blob[0, :, :h, :w] = img.transpose(2, 0, 1)
        outs = dict(zip(self.outputs, self.sess.run(self.outputs, {self.input_name: blob})))
        return self._decode(outs, pw, 0)

    def _decode(self, outs: dict, pw: int, b: int) -> np.ndarray:
        rows = []
        for s in self.STRIDES:
            cols = pw // s
            cls = np.clip(outs[f"cls_{s}"][b].reshape(-1), 0, 1)
            obj = np.clip(outs[f"obj_{s}"][b].reshape(-1), 0, 1)
            score = np.sqrt(cls * obj)
            keep = np.where(score >= self.floor)[0]
            if len(keep) == 0:
                continue
            bbox = outs[f"bbox_{s}"][b].reshape(-1, 4)[keep]
            kps = outs[f"kps_{s}"][b].reshape(-1, 10)[keep]
            c = (keep % cols).astype(np.float32)
            r = (keep // cols).astype(np.float32)
            cx = (c + bbox[:, 0]) * s
            cy = (r + bbox[:, 1]) * s
            bw = np.exp(bbox[:, 2]) * s
            bh = np.exp(bbox[:, 3]) * s
            lm = np.empty_like(kps)
            lm[:, 0::2] = (kps[:, 0::2] + c[:, None]) * s
            lm[:, 1::2] = (kps[:, 1::2] + r[:, None]) * s
            rows.append(np.column_stack([cx - bw / 2, cy - bh / 2, bw, bh, lm, score[keep]]))
        if not rows:
            return np.zeros((0, 15), np.float32)
        arr = np.concatenate(rows).astype(np.float32)
        keep = nms(arr[:, :4], arr[:, 14], 0.3)
        return arr[keep]

    def _run_fixed(self, frame: np.ndarray) -> list[np.ndarray]:
        """Model o stałym wejściu (np. 640×640): cały kadr w jednym oknie + nakładające się kafelki."""
        tw, th = self.fixed
        h, w = frame.shape[:2]
        views = []
        s0 = min(tw / w, th / h, 1.0)
        views.append((cv2.resize(frame, (int(w * s0), int(h * s0)), interpolation=cv2.INTER_AREA) if s0 < 1 else frame, 0, 0, s0))
        if s0 < 0.75:
            s1 = min(1.0, self.max_side / max(w, h))
            big = cv2.resize(frame, (int(w * s1), int(h * s1)), interpolation=cv2.INTER_AREA) if s1 < 1 else frame
            bh, bw = big.shape[:2]
            for (x, y, cw, ch) in tiles(bw, bh, tw, th, max(tw, th) // 8):
                views.append((big[y:y + ch, x:x + cw], x, y, s1))
        blobs = np.zeros((len(views), 3, th, tw), np.float32)
        for i, (img, *_ ) in enumerate(views):
            ih, iw = img.shape[:2]
            blobs[i, :, :ih, :iw] = img.transpose(2, 0, 1)
        if self.batch:
            outs = dict(zip(self.outputs, self.sess.run(self.outputs, {self.input_name: blobs})))
            decoded = [self._decode(outs, tw, i) for i in range(len(views))]
        else:
            decoded = []
            for i in range(len(views)):
                if self.graph:
                    outs = self.graph.run(blobs[i:i + 1])
                else:
                    outs = dict(zip(self.outputs, self.sess.run(self.outputs, {self.input_name: blobs[i:i + 1]})))
                decoded.append(self._decode(outs, tw, 0))
        res = []
        for r, (_, ox, oy, s) in zip(decoded, views):
            if len(r):
                r = r.copy()
                r[:, 0] += ox
                r[:, 1] += oy
                r[:, 4:14:2] += ox
                r[:, 5:14:2] += oy
                r[:, :14] /= s
                res.append(r)
        return res

    def detect(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        if self.fixed:
            results = self._run_fixed(frame) or [np.zeros((0, 15), np.float32)]
            arr = np.concatenate(results)
            if len(arr) > 1:
                arr = arr[nms(arr[:, :4], arr[:, 14], 0.3)]
            return self._to_dets(arr, w, h)
        results = [self._run(frame)]
        # druga skala dla dużych (bliskich) twarzy
        scale = 640.0 / max(w, h)
        if scale < 0.75:
            small = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            r = self._run(small)
            if len(r):
                r = r.copy()
                r[:, :14] /= scale
                results.append(r)
        arr = np.concatenate(results) if len(results) > 1 else results[0]
        if len(arr) > 1:
            arr = arr[nms(arr[:, :4], arr[:, 14], 0.3)]
        return self._to_dets(arr, w, h)

    @staticmethod
    def _to_dets(arr: np.ndarray, w: int, h: int) -> list[Detection]:
        dets = []
        for row in arr:
            x, y, bw, bh = row[:4]
            if bw < 4 or bh < 4:
                continue
            x2, y2 = min(x + bw, w), min(y + bh, h)
            x, y = max(x, 0), max(y, 0)
            dets.append(Detection((float(x), float(y), float(x2 - x), float(y2 - y)), float(row[14]),
                                  landmarks=row[4:14].reshape(5, 2), raw=row.copy()))
        return dets


class FaceEmbedder:
    def __init__(self):
        self.rec = cv2.FaceRecognizerSF.create(str(model_path("sface")), "")
        self.lock = threading.Lock()

    def embed(self, frame: np.ndarray, raw_row: np.ndarray) -> np.ndarray:
        with self.lock:
            aligned = self.rec.alignCrop(frame, raw_row.reshape(1, -1).astype(np.float32))
            feat = self.rec.feature(aligned)
        v = feat.reshape(-1).astype(np.float32)
        return v / (np.linalg.norm(v) + 1e-9)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) + 1e-9))


# ---------------------------------------------------------------- tekst (PP-OCR DB)

class TextDetector:
    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)

    def __init__(self, bin_thr: float = 0.3, unclip: float = 1.6, max_side: int = 1984):
        self.path = model_path("text_det")
        self.bin_thr = bin_thr
        self.unclip = unclip
        self.max_side = max_side
        self.sess = ort_session(self.path)
        self.input_name = self.sess.get_inputs()[0].name
        shape = self.sess.get_inputs()[0].shape
        self.fixed = (shape[2], shape[3]) if all(isinstance(s, int) for s in shape[2:]) else None
        self.backend = self.sess.get_providers()[0]

    def _run(self, img: np.ndarray) -> list[tuple[tuple[float, float, float, float], float]]:
        h, w = img.shape[:2]
        if self.fixed:
            th, tw = self.fixed
        else:
            scale = min(1.0, self.max_side / max(h, w))
            tw, th = max(32, int(round(w * scale / 32)) * 32), max(32, int(round(h * scale / 32)) * 32)
        resized = cv2.resize(img, (tw, th))
        x = (resized.astype(np.float32) / 255.0 - self.MEAN) / self.STD
        prob = self.sess.run(None, {self.input_name: x.transpose(2, 0, 1)[None]})[0][0, 0]
        bitmap = (prob > self.bin_thr).astype(np.uint8)
        contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        sx, sy = w / tw, h / th
        out = []
        for cnt in contours[:2000]:
            if len(cnt) < 3:
                continue
            rect = cv2.minAreaRect(cnt)
            (cw, ch) = rect[1]
            if min(cw, ch) < 2:
                continue
            bx, by, bw, bh = cv2.boundingRect(cnt)
            mask = np.zeros((bh, bw), np.uint8)
            cv2.drawContours(mask, [cnt - [bx, by]], -1, 1, -1)
            score = float(cv2.mean(prob[by:by + bh, bx:bx + bw], mask)[0])
            area, peri = cw * ch, 2 * (cw + ch)
            d = area * self.unclip / max(peri, 1e-6)
            rect = (rect[0], (cw + 2 * d, ch + 2 * d), rect[2])
            pts = cv2.boxPoints(rect)
            x1, y1 = pts.min(axis=0)
            x2, y2 = pts.max(axis=0)
            out.append(((x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy), score))
        return out

    def detect(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        found = []
        if max(w, h) > self.max_side + 100:
            for (tx, ty, tw, th) in tiles(w, h, 1920, 1080, 96):
                for (bx, by, bw, bh), s in self._run(frame[ty:ty + th, tx:tx + tw]):
                    found.append(((bx + tx, by + ty, bw, bh), s))
        else:
            found = self._run(frame)
        if not found:
            return []
        boxes = np.array([b for b, _ in found], np.float32)
        scores = np.array([s for _, s in found], np.float32)
        keep = nms(boxes, scores, 0.5)
        dets = []
        for i in keep:
            x, y, bw, bh = boxes[i]
            x, y = max(0.0, x), max(0.0, y)
            bw, bh = min(bw, w - x), min(bh, h - y)
            if bw > 3 and bh > 3:
                dets.append(Detection((float(x), float(y), float(bw), float(bh)), float(scores[i])))
        return dets


# ---------------------------------------------------------------- tablice (YOLOv9-t end2end)

class PlateDetector:
    CANDIDATE = 0.01  # słabsze wyjścia modelu na tle bez tablic praktycznie nie występują

    def __init__(self):
        self.path = model_path("plate")
        self.sess = ort_session(self.path)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2]) if isinstance(inp.shape[2], int) else 640
        self.backend = self.sess.get_providers()[0]

    def _letterbox(self, img: np.ndarray):
        h, w = img.shape[:2]
        r = self.size / max(h, w)
        nw, nh = int(round(w * r)), int(round(h * r))
        canvas = np.full((self.size, self.size, 3), 114, np.uint8)
        dx, dy = (self.size - nw) // 2, (self.size - nh) // 2
        canvas[dy:dy + nh, dx:dx + nw] = cv2.resize(img, (nw, nh))
        return canvas, r, dx, dy

    def _run(self, img: np.ndarray) -> list[tuple[tuple[float, float, float, float], float]]:
        canvas, r, dx, dy = self._letterbox(img)
        x = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        out = self.sess.run(None, {self.input_name: x})[0]
        out = np.asarray(out).reshape(-1, out.shape[-1])
        res = []
        for row in out:
            # format end2end: [batch, x1, y1, x2, y2, klasa, wynik]
            if len(row) >= 7:
                _, x1, y1, x2, y2, _, s = row[:7]
            else:
                x1, y1, x2, y2, s = row[:5]
            x1, x2 = (x1 - dx) / r, (x2 - dx) / r
            y1, y2 = (y1 - dy) / r, (y2 - dy) / r
            res.append(((float(x1), float(y1), float(x2 - x1), float(y2 - y1)), float(s)))
        return res

    def tile_side(self, w: int, h: int) -> int:
        # kafelek ~800 px daje skalę ~0,8 na wejściu 640 – tablica 40 px ma wtedy ~32 px zamiast 20 px
        # (720p: 2 kafelki, 1080p: 6); dla 4K większe kafelki, żeby nie przekroczyć 8 przebiegów
        return 800 if max(w, h) <= 2000 else 1300

    def detect(self, frame: np.ndarray, extra: list[Detection] | None = None, text=None,
               fb_score: float = 0.3) -> list[Detection]:
        """extra: tablice wskazane heurystyką z detektora tekstu (plate_like) – łączone z wynikiem modelu.

        text: detektor tekstu (funkcja kadr → detekcje) do sprawdzenia słabych kandydatów modelu
        w powiększonym wycinku; potwierdzony kandydat dostaje wynik fb_score.
        """
        h, w = frame.shape[:2]
        found = list(self._run(frame))
        side = self.tile_side(w, h)
        if max(w, h) > side * 1.2:
            for (tx, ty, cw, ch) in tiles(w, h, side, side, side // 8):
                for (bx, by, bw, bh), s in self._run(frame[ty:ty + ch, tx:tx + cw]):
                    found.append(((bx + tx, by + ty, bw, bh), s))
        if text is not None:
            weak = sorted((f for f in found if self.CANDIDATE <= f[1] < fb_score), key=lambda f: -f[1])
            found += [(d.box, d.score) for d in self._confirm(frame, [b for b, _ in weak[:6]], text, fb_score)]
        found += [(d.box, d.score) for d in extra or []]
        if not found:
            return []
        boxes = np.array([b for b, _ in found], np.float32)
        scores = np.array([s for _, s in found], np.float32)
        dets = []
        for i in nms(boxes, scores, 0.4):
            x, y, bw, bh = boxes[i]
            if bw > 6 and bh > 3:
                dets.append(Detection((float(max(x, 0)), float(max(y, 0)), float(bw), float(bh)), float(scores[i])))
        return dets

    def _confirm(self, frame: np.ndarray, boxes: list, text, score: float) -> list[Detection]:
        h, w = frame.shape[:2]
        out = []
        for bx, by, bw, bh in boxes:
            if bw < 6 or bh < 3 or bw > w * 0.35:
                continue
            x1, y1 = int(max(bx - bw * 0.6, 0)), int(max(by - bh * 1.2, 0))
            x2, y2 = int(min(bx + bw * 1.6, w)), int(min(by + bh * 2.2, h))
            if x2 - x1 < 8 or y2 - y1 < 8:
                continue
            s = float(np.clip(160.0 / bw, 1.0, 4.0))
            crop = cv2.resize(frame[y1:y2, x1:x2], None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
            ch, cw = crop.shape[:2]
            pad = np.full(((ch + 31) // 32 * 32, (cw + 31) // 32 * 32, 3), 114, np.uint8)
            pad[:ch, :cw] = crop
            for d in plate_like(text(pad), cw, ch, score, whole_frame=False):
                dx, dy, dw, dh = d.box
                out.append(Detection((x1 + dx / s, y1 + dy / s, dw / s, dh / s), score))
        return out


def plate_like(text_dets: list[Detection], w: int, h: int, score: float, whole_frame: bool = True) -> list[Detection]:
    """Zapas dla tablic: krótkie napisy o proporcjach tablicy (ok. 2:1–7:1) z detektora tekstu.

    Model tablic słabo ocenia odległe lub nietypowe tablice; przy włączonych tablicach i wyłączonym
    pozostałym tekście taki napis byłby widoczny. Prostokąt jest poszerzany o pas UE i ramkę tablicy.
    """
    out = []
    for d in text_dets:
        x, y, bw, bh = d.box
        if bh < 5 or bw < 14 or (whole_frame and (bh > h * 0.12 or bw > w * 0.35)):
            continue
        if not 1.8 <= bw / bh <= 7.5:
            continue
        nx, ny = x - bw * 0.2, y - bh * 0.25
        nw, nh = bw * 1.3, bh * 1.5
        nx, ny = max(nx, 0.0), max(ny, 0.0)
        out.append(Detection((nx, ny, min(nw, w - nx), min(nh, h - ny)), score))
    return out


@lru_cache(maxsize=1)
def face_detector() -> FaceDetector:
    return FaceDetector()


@lru_cache(maxsize=1)
def face_embedder() -> FaceEmbedder:
    return FaceEmbedder()


@lru_cache(maxsize=1)
def text_detector() -> TextDetector:
    return TextDetector()


@lru_cache(maxsize=1)
def plate_detector() -> PlateDetector:
    return PlateDetector()
