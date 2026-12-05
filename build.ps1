param([string]$Python = 'python', [string]$DistPath = 'dist')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python -m PyInstaller --noconfirm --windowed --onedir --name CutManager --distpath $DistPath --icon src/cutmanager/assets/CutManager.ico `
        --add-data 'src/cutmanager/assets:cutmanager/assets' --collect-data pypdfium2_raw `
        --collect-binaries pypdfium2_raw --collect-binaries pillow_heif --collect-binaries pillow_jxl --collect-binaries Crypto src/main.py
    if ($LASTEXITCODE -ne 0) { throw 'Creazione del pacchetto non riuscita.' }
    Get-Item -LiteralPath (Join-Path $DistPath 'CutManager/CutManager.exe')
} finally {
    Pop-Location
}
