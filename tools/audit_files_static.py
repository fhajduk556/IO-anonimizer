"""Audyt statyczny: klucze tłumaczeń, teksty na sztywno w web/js, adresy API z front-endu vs trasy FastAPI."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web" / "js"
pl = json.loads((ROOT / "web" / "i18n" / "pl.json").read_text(encoding="utf-8"))

# ---- trasy backendu
routes = []
for f in (ROOT / "app" / "api").glob("*_routes.py"):
    src = f.read_text(encoding="utf-8")
    m = re.search(r'APIRouter\(prefix="([^"]*)"', src)
    prefix = m.group(1) if m else ""
    for mm in re.finditer(r'@router\.(get|post|put|patch|delete)\("([^"]*)"', src):
        routes.append((mm.group(1).upper(), prefix + mm.group(2), f.name))
src = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
for mm in re.finditer(r'@app\.(get|post|put|patch|delete)\("([^"]*)"', src):
    routes.append((mm.group(1).upper(), mm.group(2), "main.py"))


def route_re(path):
    return re.compile("^" + re.sub(r"\{[^}]+\}", r"[^/]+", path) + "$")


compiled = [(meth, route_re(p), p) for meth, p, _ in routes]

print("== Trasy backendu:", len(routes))
missing_keys, hard, urls = [], [], []
for f in sorted(WEB.rglob("*.js")):
    text = f.read_text(encoding="utf-8")
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        for k in re.findall(r"\bt\('([^']+)'", line):
            if k not in pl:
                missing_keys.append(f"{f.relative_to(ROOT)}:{i}: {k}")
        for k in re.findall(r"\bt\(`([^`]+)`", line):
            prefix = k.split("${")[0]
            if not any(x.startswith(prefix) for x in pl):
                missing_keys.append(f"{f.relative_to(ROOT)}:{i}: (template) {k}")
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("import"):
            continue
        for s in re.findall(r"'([^'\\]*(?:\\.[^'\\]*)*)'|`([^`]*)`", line):
            s = s[0] or s[1]
            if re.search(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]", s) or re.search(r"\b[A-ZŁŚ][a-ząćęłńóśźż]{3,}\b.*\s", s):
                if s.startswith("/api") or s.startswith("#/") or "${" in s and not re.search(r"[a-ząćęłńóśźż]{4,} [a-ząćęłńóśźż]{3,}", s.split("${")[0] + s.split("}")[-1]):
                    continue
                hard.append(f"{f.relative_to(ROOT)}:{i}: {s[:110]}")
        for meth, u in re.findall(r"api\('(GET|POST|PUT|PATCH|DELETE)',\s*[`']([^`']+)[`']", line):
            urls.append((meth, u, f"{f.relative_to(ROOT)}:{i}"))
        for u in re.findall(r"(?:download|fetch)\(\s*[`']([^`']+)[`']", line):
            urls.append(("GET", u, f"{f.relative_to(ROOT)}:{i}"))
        for u in re.findall(r"(?:src|href):\s*[`'](/api[^`']+)[`']", line):
            urls.append(("GET", u, f"{f.relative_to(ROOT)}:{i}"))

print("\n== Brakujące klucze tłumaczeń:")
print("\n".join(missing_keys) or "(brak)")
print("\n== Teksty na sztywno (podejrzane):")
print("\n".join(hard) or "(brak)")
print("\n== Adresy API z front-endu:")
for meth, u, loc in urls:
    if not u.startswith("/api"):
        continue
    path = re.sub(r"\$\{[^}]+\}", "X", u).split("?")[0]
    ok = any(m == meth and r.match(path) for m, r, _ in compiled)
    print(f"{'OK ' if ok else 'BRAK'} {meth:6} {u:60} {loc}")
