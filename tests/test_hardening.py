import json
from pathlib import Path

from app import config
from app.engine.live import redact


def test_redact_rtsp_credentials():
    msg = "Nie można otworzyć rtsp://jan:Tajne%40Haslo@10.0.0.5:554/kamera (timeout)"
    out = redact(msg)
    assert "jan" not in out and "Tajne" not in out
    assert "rtsp://***@10.0.0.5:554/kamera" in out
    assert redact("rtsp://10.0.0.5/kamera") == "rtsp://10.0.0.5/kamera"


def test_cloud_synced_paths():
    assert config.is_cloud_synced(Path(r"C:\Users\x\OneDrive\Pulpit\app\work"))
    assert not config.is_cloud_synced(Path(r"C:\Users\x\AppData\Local\Anonimizator\work"))


def test_rtsp_secrets_generated_once(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    monkeypatch.setattr(config.settings, "rtsp_publish_pass", "")
    monkeypatch.setattr(config.settings, "rtsp_read_pass", "")
    path = config.load_rtsp_secrets()
    first = json.loads(path.read_text(encoding="utf-8"))
    assert len(first["rtsp_publish_pass"]) >= 20 and first["rtsp_publish_pass"] != first["rtsp_read_pass"]
    monkeypatch.setattr(config.settings, "rtsp_publish_pass", "")
    monkeypatch.setattr(config.settings, "rtsp_read_pass", "")
    config.load_rtsp_secrets()
    assert config.settings.rtsp_publish_pass == first["rtsp_publish_pass"]


def test_env_password_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(config.settings, "data_dir", tmp_path)
    monkeypatch.setattr(config.settings, "rtsp_publish_pass", "z-env")
    monkeypatch.setattr(config.settings, "rtsp_read_pass", "")
    config.load_rtsp_secrets()
    assert config.settings.rtsp_publish_pass == "z-env"
    assert "rtsp_publish_pass" not in json.loads((tmp_path / "rtsp.json").read_text(encoding="utf-8"))
