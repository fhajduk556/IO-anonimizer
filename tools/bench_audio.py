"""Analiza dźwięku bez serwera: python tools/bench_audio.py [plik]."""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DEFAULT_TUNABLES  # noqa: E402
from app.engine import analysis, gpu  # noqa: E402
from app.engine.media import probe  # noqa: E402

gpu.setup_cuda_dlls()
src = Path(sys.argv[1] if len(sys.argv) > 1 else "testdata/test720.mp4")
info = probe(src, src.suffix.lstrip(".").lower())
cfg = {"voice": {"mute_pii": True, "modify": True}}
t = time.time()
with tempfile.TemporaryDirectory() as d:
    res = analysis.analyze_audio(src, info, cfg, DEFAULT_TUNABLES, [], Path(d), lambda f, s=None: None)
el = time.time() - t
print(f"czas {el:.1f} s, RTF {el / info.duration_s:.2f}")
print("okna/mówcy:", [(round(x["start"], 1), round(x["end"], 1), x["speaker"]) for x in res["turns"]][:12])
print("tekst:", " ".join(f"{w['text']}" for w in res["words"]))
print("wyciszone:", " | ".join(f"{m['text']}({m['category']})" for m in res["mute"]))
print("flagi:", res["flags"])
