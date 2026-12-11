param([string]$Python = 'python', [string]$DistPath = 'dist')
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python tools/stage_license_engine.py 'build/license-engine-0.3.25'
    if ($LASTEXITCODE -ne 0) { throw 'Preparazione del motore di licenza non riuscita.' }
    if (-not (Test-Path 'vendor/paneltools/src/paneltools/locales.json')) {
        throw 'Esegui git submodule update --init per recuperare PanelTools.'
    }
    & $Python -m PyInstaller --noconfirm --windowed --onedir --name CutManager --distpath $DistPath --icon src/cutmanager/assets/CutManager.ico `
        --paths 'vendor/paneltools/src' --add-data 'vendor/paneltools/src/paneltools/locales.json:paneltools' `
        --add-data 'src/cutmanager/assets:cutmanager/assets' `
        --add-data 'build/license-engine-0.3.25:license-engine-0.3.25' --collect-data pypdfium2_raw `
        --collect-binaries pypdfium2_raw --collect-binaries pillow_heif --collect-binaries pillow_jxl --collect-binaries Crypto src/main.py
    if ($LASTEXITCODE -ne 0) { throw 'Creazione del pacchetto non riuscita.' }
    Get-Item -LiteralPath (Join-Path $DistPath 'CutManager/CutManager.exe')
} finally {
    Pop-Location
}
