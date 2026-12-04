param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python -m PyInstaller --noconfirm --windowed --onedir --name CutManager --icon src/cutmanager/assets/CutManager.ico `
        --add-data 'src/cutmanager/assets:cutmanager/assets' --collect-data pypdfium2_raw `
        --collect-binaries pypdfium2_raw src/main.py
    if ($LASTEXITCODE -ne 0) { throw 'Creazione del pacchetto non riuscita.' }
    Get-Item -LiteralPath 'dist/CutManager/CutManager.exe'
} finally {
    Pop-Location
}
