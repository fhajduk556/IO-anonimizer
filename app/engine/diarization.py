"""Diaryzacja (pyannote segmentation 3.0 + osadzenia mówców) przez sherpa-onnx – bez PyTorcha."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .models import model_path

log = logging.getLogger("anon.diar")


@dataclass
class Turn:
    start: float
    end: float
    speaker: str


class Diarizer:
    def __init__(self, threshold: float = 0.6):
        import sherpa_onnx
        self.so = sherpa_onnx
        cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(model_path("diar_segmentation"))),
                num_threads=4),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(model_path("speaker_embedding")), num_threads=4),
            clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=threshold),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if not cfg.validate():
            raise RuntimeError("Nieprawidłowa konfiguracja diaryzacji")
        self.sd = sherpa_onnx.OfflineSpeakerDiarization(cfg)
        self.lock = threading.Lock()

    def run(self, audio16k: np.ndarray) -> list[Turn]:
        with self.lock:
            result = self.sd.process(audio16k.astype(np.float32)).sort_by_start_time()
        return [Turn(float(r.start), float(r.end), f"S{int(r.speaker)}") for r in result]


class SpeakerEmbedder:
    def __init__(self):
        import sherpa_onnx
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model_path("speaker_embedding")), num_threads=2)
        self.ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.lock = threading.Lock()

    def embed(self, audio16k: np.ndarray) -> np.ndarray | None:
        if len(audio16k) < 16000 * 0.8:
            return None
        with self.lock:
            st = self.ex.create_stream()
            st.accept_waveform(16000, audio16k.astype(np.float32))
            st.input_finished()
            if not self.ex.is_ready(st):
                return None
            v = np.array(self.ex.compute(st), np.float32)
        return v / (np.linalg.norm(v) + 1e-9)


@lru_cache(maxsize=1)
def diarizer() -> Diarizer:
    return Diarizer()


@lru_cache(maxsize=1)
def speaker_embedder() -> SpeakerEmbedder:
    return SpeakerEmbedder()


def merge_turns(turns: list[Turn], gap: float = 0.8, max_len: float = 28.0) -> list[Turn]:
    """Łączy sąsiednie wypowiedzi tego samego mówcy w fragmenty do rozpoznawania mowy."""
    out: list[Turn] = []
    for t in turns:
        if out and out[-1].speaker == t.speaker and t.start - out[-1].end <= gap and t.end - out[-1].start <= max_len:
            out[-1].end = max(out[-1].end, t.end)
        else:
            out.append(Turn(t.start, t.end, t.speaker))
    return out
