"""Składnia modułów ES interfejsu i spójność kluczy tłumaczeń (WF-64)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
JS = sorted((WEB / "js").rglob("*.js"))


@pytest.mark.skipif(shutil.which("node") is None, reason="brak Node.js")
@pytest.mark.parametrize("path", JS, ids=lambda p: p.name)
def test_js_syntax(path, tmp_path):
    # node --check traktuje .js jako CommonJS; kopia .mjs wymusza parsowanie jako moduł ES
    mjs = tmp_path / (path.stem + ".mjs")
    mjs.write_bytes(path.read_bytes())
    r = subprocess.run(["node", "--check", str(mjs)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_translation_keys_exist():
    pl = json.loads((WEB / "i18n" / "pl.json").read_text(encoding="utf-8"))
    missing = set()
    for path in JS:
        for key in re.findall(r"\bt\('([a-z_]+(?:\.[a-z_0-9]+)+)'", path.read_text(encoding="utf-8")):
            if key not in pl:
                missing.add(f"{path.name}: {key}")
    assert not missing, sorted(missing)
