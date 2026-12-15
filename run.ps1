# Uruchamia serwer (HTTPS, port 8443). Przy pierwszym starcie hasło admina trafia do data\PIERWSZE_LOGOWANIE.txt
# Kod wyjścia 75 = serwer sam zażądał restartu po awarii karty graficznej; przerwane zadania są wznawiane.
Set-Location $PSScriptRoot
while ($true) {
    & .\.venv\Scripts\python.exe -m app.main
    if ($LASTEXITCODE -ne 75) { exit $LASTEXITCODE }
    Write-Host "Restart serwera po awarii karty graficznej..."
    Start-Sleep -Seconds 3
}
