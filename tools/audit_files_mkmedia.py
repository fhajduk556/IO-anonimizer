"""Generuje media testowe do audytu WF-09..WF-17 w testdata/audit/."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FF = str(ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe")
TD = ROOT / "testdata"
OUT = TD / "audit"
OUT.mkdir(parents=True, exist_ok=True)


def ff(*args):
    cmd = [FF, "-hide_banner", "-loglevel", "error", "-y", *map(str, args)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"ffmpeg failed: {' '.join(cmd)}\n{r.stderr}")


srt = OUT / "subs.srt"
srt.write_text("1\n00:00:00,500 --> 00:00:04,000\nJan Kowalski, ul. Długa 12\n\n", encoding="utf-8")

# MP4: tytuł, GPS, model urządzenia, dodatkowa ścieżka audio, napisy, dodatkowa ścieżka wideo
ff("-t", 10, "-i", TD / "test720.mp4",
   "-f", "lavfi", "-t", 10, "-i", "sine=f=440:r=48000",
   "-f", "lavfi", "-t", 10, "-i", "color=c=red:s=320x240:r=25",
   "-i", srt,
   "-map", "0:v", "-map", "0:a", "-map", "1:a", "-map", "2:v", "-map", "3:s",
   "-c:v", "libx264", "-crf", 20, "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "mov_text",
   "-metadata", "title=Tajny tytul Kowalski", "-metadata", "artist=Jan Kowalski",
   "-metadata", "location=+52.2297+021.0122/", "-metadata", "com.apple.quicktime.location.ISO6709=+52.2297+021.0122/",
   "-metadata", "make=Apple", "-metadata", "model=iPhone 15 Pro", "-metadata", "com.apple.quicktime.model=iPhone 15 Pro",
   "-metadata", "comment=Nagrane przez Jana", "-metadata:s:a:0", "title=Mikrofon Jana",
   "-metadata:s:a:1", "language=eng", "-metadata:s:s:0", "language=pol",
   "-movflags", "+use_metadata_tags", OUT / "clip_meta.mp4")

# MOV (QuickTime) z audio PCM i metadanymi
ff("-ss", 12, "-t", 8, "-i", TD / "test720.mp4", "-c:v", "libx264", "-crf", 20, "-pix_fmt", "yuv420p",
   "-c:a", "pcm_s16le", "-metadata", "title=Tajny tytul MOV",
   "-metadata", "location=+50.0614+019.9366/", "-metadata", "model=Canon XF605",
   "-f", "mov", OUT / "clip.mov")

# MP3 z tagami ID3 i okładką
ff("-t", 10, "-i", TD / "pl.wav", "-i", TD / "lena.jpg", "-map", "0:a", "-map", "1:v",
   "-c:a", "libmp3lame", "-b:a", "128k", "-c:v", "mjpeg", "-id3v2_version", 3,
   "-metadata", "title=Wywiad z Janem Kowalskim", "-metadata", "artist=Jan Kowalski",
   "-metadata", "album=Nagrania prywatne", "-metadata", "comment=GPS 52.2297 21.0122",
   "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)",
   OUT / "audio_tags.mp3")

# Pliki do odrzucenia / walidacji
ff("-f", "lavfi", "-t", 2, "-i", "testsrc=s=640x480:r=25", "-c:v", "libx264", "-pix_fmt", "yuv420p", OUT / "small640.mp4")
(OUT / "fake.mp4").write_bytes(("To nie jest plik wideo. " * 4000).encode())
ff("-f", "lavfi", "-t", 2, "-i", "testsrc=s=1280x720:r=25", "-c:v", "mpeg4", OUT / "mpeg4.mp4")
ff("-f", "lavfi", "-t", 1, "-i", "testsrc=s=4096x2160:r=25", "-c:v", "libx264", "-preset", "ultrafast",
   "-pix_fmt", "yuv420p", OUT / "big4096.mp4")
ff("-f", "lavfi", "-t", 1860, "-i", "color=c=black:s=1280x720:r=1", "-c:v", "libx264", "-preset", "ultrafast",
   "-pix_fmt", "yuv420p", OUT / "long31.mp4")
ff("-t", 2, "-i", TD / "test720.mp4", "-c", "copy", "-f", "matroska", OUT / "mkv_as.mp4")
ff("-f", "lavfi", "-t", 2, "-i", "testsrc=s=1280x720:r=25", "-c:v", "libx265", "-preset", "ultrafast",
   "-pix_fmt", "yuv420p", "-tag:v", "hvc1", OUT / "hevc.mp4")
(OUT / "mp4_as.mp3").write_bytes((OUT / "hevc.mp4").read_bytes())
for f in sorted(OUT.iterdir()):
    print(f.name, f.stat().st_size)
