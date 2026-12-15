"""Rejestr modeli i ich pobieranie (wszystkie działają lokalnie, bez usług chmurowych)."""
from __future__ import annotations

import logging
import shutil
import tarfile
import urllib.request
from pathlib import Path

from ..config import settings

log = logging.getLogger("anon.models")

# nazwa -> (plik, [adresy], licencja, opis)
REGISTRY: dict[str, dict] = {
    "yunet": {
        "file": "face_detection_yunet_2023mar.onnx",
        "urls": [
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
        ],
        "license": "MIT", "desc": "Detekcja twarzy YuNet (OpenCV Zoo)",
    },
    "sface": {
        "file": "face_recognition_sface_2021dec.onnx",
        "urls": [
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
            "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
        ],
        "license": "Apache-2.0", "desc": "Osadzenia twarzy SFace (rozpoznanie reportera)",
    },
    "text_det": {
        "file": "ch_PP-OCRv4_det_infer.onnx",
        "urls": [
            "https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx",
            "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/master/onnx/PP-OCRv4/det/ch_PP-OCRv4_det_infer.onnx",
        ],
        "license": "Apache-2.0", "desc": "Detekcja tekstu PP-OCRv4 DB (PaddleOCR)",
    },
    "plate": {
        "file": "yolo-v9-t-640-license-plates-end2end.onnx",
        "urls": [
            "https://github.com/ankandrew/open-image-models/releases/download/assets/yolo-v9-t-640-license-plates-end2end.onnx",
        ],
        "license": "MIT", "desc": "Detekcja tablic rejestracyjnych YOLOv9-t (open-image-models)",
    },
    "diar_segmentation": {
        "file": "sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
        "archive": "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        "urls": [],
        "license": "MIT", "desc": "Segmentacja mówców pyannote 3.0 (ONNX)",
    },
    "speaker_embedding": {
        "file": "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        "urls": [
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        ],
        "license": "Apache-2.0", "desc": "Osadzenia mówców (diaryzacja, profil głosu reportera)",
    },
}


def model_path(name: str) -> Path:
    return settings.models_dir / REGISTRY[name]["file"]


def _fetch(url: str, dst: Path) -> None:
    tmp = dst.with_suffix(dst.suffix + ".part")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "anonimizator/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1024 * 1024)
    if tmp.stat().st_size < 1024:
        tmp.unlink()
        raise IOError(f"Plik zbyt mały: {url}")
    tmp.replace(dst)


def ensure_model(name: str) -> Path:
    spec = REGISTRY[name]
    path = model_path(name)
    if path.exists():
        return path
    if "archive" in spec:
        arch = settings.models_dir / Path(spec["archive"]).name
        log.info("Pobieranie %s", spec["archive"])
        _fetch(spec["archive"], arch)
        with tarfile.open(arch) as t:
            t.extractall(settings.models_dir, filter="data")
        arch.unlink()
        return path
    last = None
    for url in spec["urls"]:
        try:
            log.info("Pobieranie %s", url)
            _fetch(url, path)
            return path
        except Exception as e:
            last = e
            log.warning("Nie udało się pobrać %s: %s", url, e)
    raise RuntimeError(f"Nie udało się pobrać modelu {name}: {last}")


def ensure_all() -> None:
    settings.models_dir.mkdir(parents=True, exist_ok=True)
    for name in REGISTRY:
        ensure_model(name)
