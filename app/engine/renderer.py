"""Renderer: nakłada plan maskowania na oryginał, składa plik wynikowy i usuwa metadane (WF-14, WF-15)."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from ..config import settings
from . import pii
from .media import NO_WINDOW, FrameReader, MediaError, ProbeInfo, extract_audio, read_wav, run, video_encoder_args, write_wav
from .plan import box_at, expand
from .voice import apply_beeps, apply_voice_plan, speaker_regions

log = logging.getLogger("anon.render")

STRIP = ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn", "-fflags", "+bitexact"]


def render_audio(src: Path, plan: dict, info: ProbeInfo, tun: dict, work: Path) -> tuple[Path, list]:
    wav = work / "a48.wav"
    extract_audio(src, wav, 48000, info.audio_streams)
    audio, sr = read_wav(wav)
    cfg = plan["config"].get("voice", {})
    speakers = {s["id"]: s for s in plan["speakers"]}
    regions = speaker_regions(len(audio) / sr, plan["turns"], speakers, bool(cfg.get("modify")),
                              plan.get("default_voice") or {"pitch_semitones": 4.0, "formant_ratio": 1.12})
    failed = []
    if regions:
        audio, failed = apply_voice_plan(audio, sr, regions)
    ranges = [(m["start"], m["end"]) for m in plan["mute"] if m.get("state") == "muted"]
    audio = apply_beeps(audio, sr, ranges, tun["beep_hz"], tun["beep_dbfs"], tun["beep_margin_s"])
    write_wav(wav, audio, sr)
    return wav, failed


class _ActiveTracks:
    """Przemiatanie osi czasu: aktywne ścieżki dla kolejnych klatek bez pełnego przeszukiwania."""

    def __init__(self, tracks: list[dict]):
        spans = []
        for t in tracks:
            if t.get("state") != "masked" or not t["keyframes"]:
                continue
            if t.get("source") == "manual" and t.get("end") is not None:
                spans.append((t["start"], t["end"], t))
            else:
                spans.append((t["keyframes"][0]["t"], t["keyframes"][-1]["t"], t))
        self.spans = sorted(spans, key=lambda s: s[0])
        self.i = 0
        self.active: list = []

    def at(self, t: float) -> list[dict]:
        while self.i < len(self.spans) and self.spans[self.i][0] <= t + 1e-6:
            self.active.append(self.spans[self.i])
            self.i += 1
        self.active = [s for s in self.active if s[1] >= t - 1e-6]
        return [s[2] for s in self.active]


def draw_masks(frame: np.ndarray, tracks: list[dict], t: float, tun: dict, show_labels: bool) -> int:
    h, w = frame.shape[:2]
    n = 0
    for tr in tracks:
        box = box_at(tr, t, tun["hold_s"])
        if box is None:
            continue
        margin = tun["margin_face"] if tr["type"] == "face" else tun["margin_plate"] if tr["type"] == "plate" \
            else tun["margin_text"]
        if tr.get("source") == "manual":
            margin = 0.0
        x1, y1, x2, y2 = expand(box, margin, w, h)
        if x2 <= x1 or y2 <= y1:
            continue
        frame[y1:y2, x1:x2] = 0
        n += 1
        if show_labels and (x2 - x1) > 60 and (y2 - y1) > 18:
            cv2.putText(frame, tr["pseudonym"], (x1 + 4, y1 + min(18, y2 - y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.45, (255, 255, 255), 1, cv2.LINE_AA)
    return n


def render_video(src: Path, dst: Path, plan: dict, info: ProbeInfo, tun: dict, audio_wav: Path | None,
                 progress: Callable[[float], None]) -> int:
    w, h, fps = info.width, info.height, info.fps
    fmt = "mov" if info.container == "mov" else "mp4"
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:.6f}", "-i", "-"]
    if audio_wav:
        cmd += ["-i", str(audio_wav)]
    cmd += ["-map", "0:v:0"] + (["-map", "1:a:0"] if audio_wav else [])
    cmd += video_encoder_args(info.video_codec or "h264") + ["-pix_fmt", "yuv420p"]
    if info.video_codec == "h265":
        cmd += ["-tag:v", "hvc1"]
    if audio_wav:
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += STRIP + ["-movflags", "+faststart", "-f", fmt, str(dst)]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    reader = FrameReader(src, w, h)
    active = _ActiveTracks(plan["tracks"])
    show = bool(plan["config"].get("show_pseudonyms"))
    total = max(info.frames or 1, 1)
    n = 0
    try:
        for n, frame in enumerate(reader):
            t = n / fps
            frame = frame.copy()
            draw_masks(frame, active.at(t), t, tun, show)
            enc.stdin.write(frame.tobytes())
            if n % 50 == 0:
                progress(min(n / total, 0.999))
        n += 1
    except BrokenPipeError:
        pass
    finally:
        reader.close()
        try:
            enc.stdin.close()
        except Exception:
            pass
    err = enc.stderr.read().decode(errors="ignore")
    if enc.wait() != 0:
        raise MediaError("Błąd kodowania pliku wynikowego: " + err[-400:])
    return n


def render_mp3(audio_wav: Path, dst: Path) -> None:
    r = run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(audio_wav), "-vn",
             "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "48000", "-id3v2_version", "0", "-write_id3v1", "0",
             *STRIP, "-f", "mp3", str(dst)])
    if r.returncode != 0:
        raise MediaError("Błąd kodowania MP3: " + r.stderr.decode(errors="ignore")[-300:])


def verify_output(result: Path, plan: dict, info: ProbeInfo, tun: dict, work: Path) -> list[dict]:
    """Weryfikacja zwrotna (WF-32): detektory na wyniku (1 klatka/s) i ASR w miejscach wyciszeń."""
    flags: list[dict] = []
    if info.container != "mp3" and plan["config"].get("face"):
        from .vision import face_detector
        fd = face_detector()
        allowed = [t for t in plan["tracks"] if t["state"] in ("reporter", "unmasked")]
        reader = FrameReader(result, info.width, info.height, fps=1.0)
        try:
            for sec, frame in enumerate(reader):
                for d in fd.detect(frame):
                    if d.score < 0.6:
                        continue
                    x, y, bw, bh = d.box
                    ok = False
                    for tr in allowed:
                        b = box_at(tr, float(sec), tun["hold_s"] + 0.5)
                        if b and not (x > b[0] + b[2] or x + bw < b[0] or y > b[1] + b[3] or y + bh < b[1]):
                            ok = True
                            break
                    if not ok:
                        flags.append({"type": "residual_face", "t": float(sec),
                                      "box": [round(v, 1) for v in d.box], "start": float(sec)})
        finally:
            reader.close()
    muted = [m for m in plan["mute"] if m.get("state") == "muted" and m.get("text")]
    if muted:
        from .asr import asr
        wav = work / "verify16.wav"
        extract_audio(result, wav, 16000, 1)
        audio, sr = read_wav(wav)
        wav.unlink(missing_ok=True)
        model = asr()
        for m in muted[:200]:
            a, b = max(int((m["start"] - 0.4) * sr), 0), min(int((m["end"] + 0.4) * sr), len(audio))
            if b - a < sr * 0.3:
                continue
            words = model.transcribe(audio[a:b], "pl" if m.get("lang", "pl") == "pl" else "en", a / sr)
            target = pii.norm(m["text"])
            if target and any(pii.norm(w.text) == target for w in words):
                flags.append({"type": "residual_word", "start": m["start"], "end": m["end"], "text": m["text"]})
    return flags
