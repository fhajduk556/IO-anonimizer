"""Obsługa mediów przez FFmpeg/ffprobe: walidacja (WF-10), dekodowanie, audio, proxy podglądu."""
from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..config import settings

log = logging.getLogger("anon.media")

NO_WINDOW = 0x08000000 if hasattr(subprocess, "STARTUPINFO") else 0


class MediaError(Exception):
    """Błąd z komunikatem dla redaktora (po polsku)."""


@dataclass
class ProbeInfo:
    container: str  # mp4 | mov | mp3
    video_codec: str | None
    width: int | None
    height: int | None
    fps: float | None
    frames: int | None
    duration_s: float
    has_audio: bool
    audio_streams: int
    rotation: int = 0
    vfr: bool = False


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, **kw)


def _sniff(path: Path) -> str | None:
    with open(path, "rb") as f:
        head = f.read(64)
    if len(head) < 12:
        return None
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        return "mov" if brand == b"qt  " else "mp4"
    if head[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip"):
        return "mov"
    if head[:3] == b"ID3" or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "mp3"
    return None


def _fps(rate: str | None) -> float | None:
    if not rate or rate in ("0/0", "0"):
        return None
    n, _, d = rate.partition("/")
    try:
        return float(n) / float(d or 1)
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: Path, ext: str) -> ProbeInfo:
    sniff = _sniff(path)
    ext = ext.lower().lstrip(".")
    if ext not in ("mp4", "mov", "mp3"):
        raise MediaError("Nieobsługiwany format pliku. Dozwolone: MP4, MOV, MP3.")
    if sniff is None:
        raise MediaError("Zawartość pliku nie jest prawidłowym plikiem MP4, MOV ani MP3.")
    if (ext == "mp3") != (sniff == "mp3"):
        raise MediaError("Rozszerzenie pliku nie odpowiada jego zawartości.")
    r = run([settings.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if r.returncode != 0:
        raise MediaError("Plik jest uszkodzony lub nie daje się odczytać (ffprobe).")
    data = json.loads(r.stdout or b"{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    names = fmt.get("format_name", "")
    if ext == "mp3" and "mp3" not in names:
        raise MediaError("Plik nie jest prawidłowym plikiem MP3.")
    if ext in ("mp4", "mov") and "mov" not in names and "mp4" not in names:
        raise MediaError("Plik nie jest prawidłowym kontenerem MP4/MOV.")
    duration = float(fmt.get("duration") or 0)
    if duration <= 0:
        raise MediaError("Nie można ustalić czasu trwania materiału.")
    if duration > settings.max_duration_s:
        raise MediaError("Materiał jest dłuższy niż 30 minut.")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    video = [s for s in streams if s.get("codec_type") == "video"
             and not (s.get("disposition") or {}).get("attached_pic")]
    if ext == "mp3":
        if not audio:
            raise MediaError("Plik MP3 nie zawiera ścieżki dźwiękowej.")
        return ProbeInfo("mp3", None, None, None, None, None, duration, True, len(audio))
    if not video:
        raise MediaError("Plik nie zawiera ścieżki wideo.")
    v = video[0]
    codec = {"h264": "h264", "hevc": "h265"}.get(v.get("codec_name", ""))
    if codec is None:
        raise MediaError(f"Nieobsługiwany kodek wideo ({v.get('codec_name')}). Dozwolone: H.264, H.265.")
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rotation = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"]) % 360
    if rotation in (90, 270):
        w, h = h, w
    long_side, short_side = max(w, h), min(w, h)
    if long_side < settings.min_w or short_side < settings.min_h:
        raise MediaError(f"Rozdzielczość {w}×{h} jest mniejsza niż 1280×720.")
    if long_side > settings.max_w or short_side > settings.max_h:
        raise MediaError(f"Rozdzielczość {w}×{h} jest większa niż 3840×2160.")
    avg = _fps(v.get("avg_frame_rate"))
    real = _fps(v.get("r_frame_rate"))
    fps = avg or real or 25.0
    vfr = bool(avg and real and abs(avg - real) > 0.01 * real)
    frames = int(v["nb_frames"]) if str(v.get("nb_frames", "")).isdigit() else int(round(duration * fps))
    return ProbeInfo(ext, codec, w, h, fps, frames, duration, bool(audio), len(audio), rotation, vfr)


@lru_cache(maxsize=1)
def encoders() -> set[str]:
    r = run([settings.ffmpeg, "-hide_banner", "-encoders"])
    out = r.stdout.decode(errors="ignore")
    found = set()
    for name in ("h264_nvenc", "hevc_nvenc", "libx264", "libx265", "aac", "libmp3lame"):
        if f" {name} " in out:
            found.add(name)
    return found


@lru_cache(maxsize=1)
def nvenc_works() -> bool:
    if "h264_nvenc" not in encoders():
        return False
    r = run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=black:s=256x256:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"])
    return r.returncode == 0


@lru_cache(maxsize=1)
def cuda_hwaccel() -> bool:
    if not settings.use_gpu:
        return False
    r = run([settings.ffmpeg, "-hide_banner", "-hwaccels"])
    return b"cuda" in r.stdout


def video_encoder_args(codec: str, crf: int = 18) -> list[str]:
    if nvenc_works():
        enc = "h264_nvenc" if codec == "h264" else "hevc_nvenc"
        return ["-c:v", enc, "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 1), "-b:v", "0"]
    enc = "libx264" if codec == "h264" else "libx265"
    return ["-c:v", enc, "-preset", "medium", "-crf", str(crf)]


def decode_args(path: Path, fps: float | None = None, scale: tuple[int, int] | None = None) -> list[str]:
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if cuda_hwaccel():
        cmd += ["-hwaccel", "cuda"]
    cmd += ["-i", str(path), "-map", "0:v:0"]
    vf = []
    if fps:
        vf.append(f"fps={fps:.6f}")
    if scale:
        vf.append(f"scale={scale[0]}:{scale[1]}")
    if vf:
        cmd += ["-vf", ",".join(vf)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    return cmd


class FrameReader:
    """Dekoduje kolejne klatki BGR przez potok FFmpeg (NVDEC, gdy dostępny)."""

    def __init__(self, path: Path, width: int, height: int, fps: float | None = None):
        self.w, self.h = width, height
        self.size = width * height * 3
        self.proc = subprocess.Popen(decode_args(path, fps), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     bufsize=self.size * 2, creationflags=NO_WINDOW)

    def __iter__(self):
        return self

    def __next__(self) -> np.ndarray:
        buf = self.proc.stdout.read(self.size)
        if len(buf) < self.size:
            raise StopIteration
        return np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)

    def close(self) -> None:
        try:
            self.proc.stdout.close()
        except Exception:
            pass
        try:
            self.proc.kill()
        except Exception:
            pass
        self.proc.wait()


def extract_audio(path: Path, dst: Path, rate: int, streams: int = 1) -> None:
    """Wszystkie ścieżki audio są miksowane do jednej ścieżki mono (rozdział 7.1)."""
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(path)]
    if streams > 1:
        ins = "".join(f"[0:a:{i}]" for i in range(streams))
        cmd += ["-filter_complex", f"{ins}amix=inputs={streams}:normalize=0[a]", "-map", "[a]"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += ["-ac", "1", "-ar", str(rate), "-c:a", "pcm_f32le", "-f", "wav", str(dst)]
    r = run(cmd)
    if r.returncode != 0:
        raise MediaError("Nie udało się odczytać ścieżki dźwiękowej.")


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    import soundfile as sf
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if data.ndim > 1:
        data = data.mean(axis=1)
    return data, sr


def write_wav(path: Path, data: np.ndarray, sr: int) -> None:
    import soundfile as sf
    sf.write(str(path), np.clip(data, -1, 1).astype(np.float32), sr, subtype="FLOAT")


def make_proxy(path: Path, dst: Path, has_video: bool) -> None:
    """Zmniejszona kopia 720p H.264 do odtwarzania w edytorze przeglądu."""
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if has_video:
        if cuda_hwaccel():
            cmd += ["-hwaccel", "cuda"]
        cmd += ["-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:720",
                "-map_metadata", "-1"]
        cmd += (["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "28"] if nvenc_works()
                else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"])
        cmd += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "1", "-movflags", "+faststart",
                "-f", "mp4", str(dst)]
    else:
        cmd += ["-i", str(path), "-map", "0:a:0", "-vn", "-map_metadata", "-1", "-c:a", "aac", "-b:a", "128k",
                "-ac", "1", "-movflags", "+faststart", "-f", "mp4", str(dst)]
    r = run(cmd)
    if r.returncode != 0:
        log.error("ffmpeg (podgląd): %s", r.stderr.decode(errors="ignore")[-1500:])
        raise MediaError("Nie udało się przygotować podglądu – plik może być uszkodzony.")
