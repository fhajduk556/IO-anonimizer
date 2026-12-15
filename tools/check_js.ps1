# Sprawdza składnię wszystkich modułów ES interfejsu (node --check traktuje .js jako CommonJS, więc kopiujemy jako .mjs).
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tmp = Join-Path $env:TEMP "anon-jscheck"
New-Item -ItemType Directory -Force $tmp | Out-Null
$bad = 0
Get-ChildItem (Join-Path $root "web\js") -Recurse -Filter *.js | ForEach-Object {
    $dst = Join-Path $tmp ($_.BaseName + ".mjs")
    Copy-Item $_.FullName $dst -Force
    $out = cmd /c "node --check `"$dst`" 2>&1"
    if ($LASTEXITCODE) { $bad++; Write-Host "BŁĄD $($_.Name)"; $out | Select-Object -First 5 | Write-Host }
}
if ($bad) { exit 1 } else { Write-Host "Składnia JS poprawna." }
