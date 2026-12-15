"""Test transmisji: publikuje plik do MediaMTX jako źródło RTSP, uruchamia sesję przez API i mierzy opóźnienie."""
import json
import subprocess
import sys
import time
import warnings
from pathlib import Path

import httpx
import pyotp

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parent.parent
FF = ROOT / "tools" / "ffmpeg" / "bin"
st = json.loads((ROOT / "testdata" / "e2e_state.json").read_text())
H = {"X-Requested-With": "anonimizator"}
sys.path.insert(0, str(ROOT))
from app.config import load_rtsp_secrets, settings  # noqa: E402
load_rtsp_secrets()
PUB = settings.rtsp_publish_pass
SRC = f"rtsp://{settings.rtsp_publish_user}:{PUB}@127.0.0.1:8554/zrodlo"
OUT = f"rtsp://{settings.rtsp_read_user}:{settings.rtsp_read_pass}@127.0.0.1:8554/anon"
secs = int(sys.argv[1]) if len(sys.argv) > 1 else 40

pub = subprocess.Popen([str(FF / "ffmpeg.exe"), "-hide_banner", "-loglevel", "error", "-re", "-stream_loop", "-1",
                        "-i", str(ROOT / "testdata" / "test720.mp4"), "-c", "copy", "-f", "rtsp",
                        "-rtsp_transport", "tcp", SRC])
time.sleep(3)
c = httpx.Client(base_url="https://localhost:8443", verify=False, timeout=60)
c.post("/api/auth/login", json={"login": "redaktor", "password": st["ed_pw"]}, headers=H)
r = c.post("/api/auth/totp", json={"code": pyotp.TOTP(st["totp_redaktor"]).now()}, headers=H)
if r.status_code != 200:
    time.sleep(31)
    c.post("/api/auth/login", json={"login": "redaktor", "password": st["ed_pw"]}, headers=H)
    c.post("/api/auth/totp", json={"code": pyotp.TOTP(st["totp_redaktor"]).now()}, headers=H)
reps = c.get("/api/reporters").json()
voice = "novoice" not in sys.argv
cfg = {"face": True, "txt": {"plates": True, "other": True}, "voice": {"mute_pii": voice, "modify": voice}}
r = c.post("/api/live/start", json={"url": "rtsp://127.0.0.1:8554/zrodlo", "username": settings.rtsp_publish_user,
                                    "password": PUB, "config": cfg,
                                    "reporter_id": reps[0]["id"] if reps else None, "record": True}, headers=H)
print("start:", r.status_code, r.text[:300])
rec = None
try:
    t0 = time.time()
    probed = False
    while time.time() - t0 < secs:
        s = c.get("/api/live/status").json()
        print(f"{time.time() - t0:5.1f}s stan={s.get('state')} blackout={s.get('blackout')} fail_closed={s.get('fail_closed')} "
              f"opóźnienie={s.get('latency_ms')} p95={s.get('latency_p95_ms')} fps={s.get('fps_in')}/{s.get('fps_analysis')}/{s.get('fps_out')} "
              f"maski={s.get('active_masks')} słowa={s.get('words_muted')} alarmy={[a['msg'] for a in s.get('alarms', [])][-2:]}")
        if not s.get("active"):
            print("sesja zakończona:", s.get("error"))
            break
        if not probed and s.get("fps_out", 0) > 0 and time.time() - t0 > 20:
            p = subprocess.run([str(FF / "ffprobe.exe"), "-v", "error", "-rtsp_transport", "tcp", "-show_entries",
                                "stream=codec_name,width,height", "-of", "compact", OUT], capture_output=True, text=True, timeout=30)
            print("wyjście RTSP:", p.stdout.strip() or p.stderr.strip()[:300])
            pv = c.get("/api/live/preview.jpg")
            (ROOT / "testdata" / "live_preview.jpg").write_bytes(pv.content)
            print("podgląd:", pv.status_code, len(pv.content))
            probed = True
        time.sleep(2)
    print("blackout:", c.post("/api/live/blackout", json={"on": True}, headers=H).json())
    time.sleep(2)
    print("stan:", {k: c.get("/api/live/status").json().get(k) for k in ("blackout", "fail_closed")})
    c.post("/api/live/blackout", json={"on": False}, headers=H)
finally:
    print("stop:", c.post("/api/live/stop", headers=H).status_code)
    time.sleep(8)
    h = c.get("/api/live/history").json()
    print("historia:", h[:1])
    pub.terminate()
