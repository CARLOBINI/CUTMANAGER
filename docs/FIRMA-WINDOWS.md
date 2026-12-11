# Firma Windows di CutManager

La procedura usa Windows x64, SignTool del Windows SDK, Azure CLI x64 e
Microsoft Artifact Signing Client 1.0.151. Quel client richiede .NET 10 x64.
Su questa postazione gli strumenti per la firma sono sotto
`%LOCALAPPDATA%\DevStudio\SigningTools`. Il percorso della DLL è
`artifact-signing-1.0.151\bin\x64\Azure.CodeSigning.Dlib.dll` dentro quella cartella.

In **Gestione Release → Firma Windows** usa **Azure Artifact Signing · Public Trust**.
Conserva i valori del tenant e del profilo nella configurazione locale. CutManager
legge `userdata\release-signing\config.json` oppure il file indicato da
`CUTMANAGER_SIGNING_CONFIG`. Entrambi i progetti escludono le configurazioni locali
dal Git. I dati della sessione Azure restano nell'archivio della CLI.

Dalla radice di CutManager esegui in PowerShell:

```powershell
$tools = Join-Path $env:LOCALAPPDATA 'DevStudio\SigningTools'
$env:PATH = (Join-Path $tools 'azure-cli\bin') + ';' + $env:PATH
$env:DOTNET_ROOT = Join-Path $tools 'dotnet'
$env:DOTNET_ROOT_X64 = $env:DOTNET_ROOT
az account show --query '{tenant:tenantId,user:user.name}' -o json
# Se necessario, esegui az login --tenant <ID del tenant autorizzato>.

$python = 'C:\Temp\cutmanager-build-env\Scripts\python.exe'
$iscc = Join-Path $env:TEMP 'cutmanager-inno\compiler643\ISCC.exe'
$release = 'dist/Release-0.1.2-Signed'
$config = (Resolve-Path 'userdata/release-signing/config.json').Path
.\build.ps1 -Python $python -DistPath $release
.\tools\Sign-CutManagerSetup.ps1 -ConfigPath $config -ExePath "$release/CutManager/CutManager.exe" -ReceiptPath "$release/app-signing.json"
.\tools\Sign-CutManagerSetup.ps1 -ConfigPath $config -ExePath "$release/CutManager/_internal/license-engine-0.3.25/LicenseEngine.exe" -ReceiptPath "$release/engine-signing.json"
& $python tools/build_setup.py --iscc $iscc --app-dir "$release/CutManager" --output "$release/Setup" --version 0.1.2 --previous-packages dist/Setup-CutManager/packages --signing-config $config
```

Per una nuova pubblicazione assegna una nuova versione prima di distribuire i
pacchetti firmati. Firma gli eseguibili prima di creare gli ZIP. Lo script
preserva una firma valida del motore di licenza, genera la configurazione
temporanea per SignTool in UTF-8 senza BOM e usa SHA-256 con timestamp RFC 3161.

Per il programma autonomo PanelTools, lo stesso script accetta anche
`PanelTools.exe`; conserva la ricevuta accanto alla build.

Per ogni EXE esegui `signtool verify /pa /v /tw <percorso.exe>`. Per gli
eseguibili firmati con il profilo DEVSTUDIO il certificato deve identificare
**DEVSTUDIO SRL** e la verifica deve riportare la marca temporale. Le ricevute
JSON riportano anche gli SHA-256 dei singoli file.

La build locale contiene anche la cartella `packages` accanto al setup. Per
collaudare un setup firmato i cui pacchetti sono ancora locali, avvialo con
`CutManagerSetup.exe /OFFLINE`.

## Aggiornamenti dalla schermata di protezione

Aggiorna `src/cutmanager/version.py` e usa lo stesso numero nel setup.
Per la versione 0.1.7 il setup riutilizza i pacchetti già pubblicati delle
versioni precedenti con `--previous-packages dist/Setup-0.1.3-Signed/packages`.

La build firmata produce `CutManagerSetup.exe`, una copia con la versione
nel nome, `update.json` e la cartella `packages`. Il manifest contiene
la versione e l'impronta SHA-256 del setup con il nome versionato.

Pubblica in quest'ordine sotto `X:\CutManager`.

1. Copia in `packages` i nuovi ZIP. Conserva gli ZIP delle versioni precedenti.
2. Carica `CutManagerSetup-<versione>.exe`. Verifica il download HTTPS,
   l'impronta SHA-256 e la firma del file scaricato.
3. Aggiorna `CutManagerSetup.exe`, il link di installazione pubblico.
4. Pubblica `update.json` per ultimo. Verifica che il catalogo HTTP indichi
   la nuova versione e che i pacchetti siano disponibili in Gestione Release.

Su Windows, **Controlla aggiornamenti** nella schermata di protezione
legge il manifest da `https://devsupport.it/CutManager/update.json`.
Se trova una versione più recente, chiede conferma, scarica il setup
versionato e verifica l'impronta, la firma Authenticode di **DEVSTUDIO SRL**
e la marca temporale. Avvia il setup e chiude la schermata di protezione.
Gestione Release continua a gestire la scelta della versione, il download
dei componenti e la riapertura di CutManager.

I client con versioni precedenti alla 0.1.7 usano una prima volta il link
pubblico del setup. Dalla 0.1.7 possono usare il pulsante nel programma.
