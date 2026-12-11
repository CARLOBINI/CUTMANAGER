# CutManager

Prima versione Windows del montaggio per Fotoba. Il pacchetto di sviluppo si avvia con
`dist\CutManager\CutManager.exe`. Tieni la cartella `_internal` accanto all’eseguibile.

## Setup Windows

Il setup mostra le versioni disponibili e la cartella di destinazione.
Installa per l’utente corrente e verifica gli SHA-256 prima di installare.
Gli aggiornamenti riusano i pacchetti verificati già scaricati e scaricano
da DevSupport i componenti mancanti. La disinstallazione è disponibile da
**App installate** in Windows. Il setup crea un collegamento sul desktop e
nel menu Start, mostra la cartella di destinazione e avvia l’app al termine.

Per compilare il setup di una build esistente con Inno Setup 6.4.3:

```powershell
python tools/build_setup.py --iscc "C:\percorso\ISCC.exe" --app-dir dist/CutManager --version 0.1.2 --previous-packages dist/Setup-CutManager/packages
```

L’output è in `dist/setup`. Il setup incorpora l’elenco delle release e gli hash dei pacchetti.
**Aggiorna elenco** ricontrolla la disponibilità delle release incluse.
Il setup pubblico legge gli archivi da
`https://devsupport.it/CutManager/packages/`. Per una prova senza Internet,
lascia la cartella `packages` accanto a `CutManagerSetup.exe` e avvia
`.\CutManagerSetup.exe /OFFLINE`. Entrambe le modalità verificano gli stessi
hash.

Per una build pubblica firmata, aggiungi `--sign` e riusa la configurazione
**Firma Windows** di Gestione Release di PrintStudio 8i passando
`--signing-config "E:\Git ai\carlo_sviluppo\userdata\release-signing\config.json"`.
Puoi anche indicare il file con `CUTMANAGER_SIGNING_CONFIG` o
`PRINTSTUDIO_SIGNING_CONFIG`. Sono supportati il certificato Code Signing
nell’archivio Windows e Azure Artifact Signing con profilo Public Trust.
Il setup viene firmato con SHA-256 e timestamp RFC 3161. La build con firma
richiesta si interrompe se i controlli falliscono. Dopo la firma, il file
`windows-signing.json` riporta l’editore e lo SHA-256 del setup da pubblicare.

## Prova il flusso

1. Apri i file vettoriali o raster oppure trascinali nella finestra.
2. In **Image Filter** imposta larghezza e margini del rotolo in centimetri.
3. In **Impose**, **Image FIT** e **Cut Mark** scegli formato, immagini per riga e marche.
4. Controlla l’anteprima. Le colonne della lista permettono di modificare dimensioni, copie e rotazione.
5. Seleziona **Esporta** per generare il PDF vettoriale o il TIFF RGB alla risoluzione scelta.

Con **Fotoba** selezionato, il barcode per **XLA Series** è attivo per
impostazione predefinita. Il servizio storico riceve la sequenza `Cut1`,
`Cut2`, ecc. e, se abilitato, `Jobcode`. L’anteprima carica il PNG reale dal
servizio o dalla cache. Il PDF lo inserisce in 121 × 12 mm. Se manca un barcode
richiesto l’export segnala errore. Da **Barcode XLA…** si può disattivare la
generazione, scegliere la cache o impostare un URL alternativo. La configurazione
XLA usa 4 mm di passo X e un massimo di cinque immagini affiancate.

Il barcode viene stampato sulla prima riga e a ogni cambio della sequenza delle
lame. La barra verticale porta una tacca bianca di 2 × 3 mm a 183 mm dal fondo
(origine del rettangolo). La seconda è a 198 mm e indica che la riga successiva
mantiene le posizioni. Le copie continue con una sequenza uniforme mantengono la
seconda tacca sull’ultima riga del PDF `_cpyN`. Le tacche si disegnano alle quote
originali quando rientrano nella riga. L’anteprima segnala le righe corte.

L’opzione **Hot Folder** può importare automaticamente i file oppure esportarli
in una cartella distinta. Il lavoro `.cutmanager` conserva riferimenti ai file
sorgenti e impostazioni.

## Spalla sinistra di ImposeFotoba

I sei pannelli riprendono l’ordine e le intestazioni di `BaseOP(0…5)`. Lo stato
aperto/chiuso si conserva tra gli avvii. Le misure della spalla sono in cm, con
White Gap in mm. Il tavolo e l’export usano un foglio continuo con altezza calcolata. Il cursore Zoom cambia l’ingrandimento e Adatta inquadra il foglio intero.

- **Image Filter**: larghezza confermata con Invio o uscita dal campo, formati, quattro margini, passi,
  altezza minima, destinazione e normalizzazione PDF opzionale via Ghostscript.
- **Impose**: formato fisso, originale, tolleranza anche automatica, lista formati
  e overflow, direzione, riferimenti duplex, abbondanza Mirror/Pixel/Fit, Spot
  White e White Gap. Il calcolo automatico confronta la lunghezza dei montaggi.
- **Image FIT**: contenimento, riempimento o dimensione reale, orientamento e ordine.
- **Cut Mark**: crocini, Fotoba e Gera, offset ai margini, posizioni,
  opzioni barcode XLA e Index Print. FTP conserva l’attivazione del servizio
  storico per le configurazioni esistenti.
- **Multiple copies special settings**: esporta la coppia PDF `_cpyN` e
  `_End_of_Order`. Close Order aggiunge la chiusura al secondo file.
- **Hot Folder**: configurazione delle cartelle, sottocartelle, avvio automatico,
  anteprima, Run now ed eventuale esportazione a gruppi per quantità o inattività.

Il tavolo permette di trascinare una copia con il tasto sinistro. L’immagine segue il cursore con le sue dimensioni. Vicino a un aggancio valido compare un rettangolo e l’anteprima ricalcola l’altezza delle righe. Il tasto destro ruota il soggetto mentre il sinistro rimane premuto. Al rilascio su un aggancio visibile viene applicato l’ordine manuale
e l’intero spostamento si può annullare con Ctrl+Z.

CutManager conserva le geometrie della finestra, le separazioni tra i pannelli,
l’ordine e la larghezza delle colonne della lista, le impostazioni del
montaggio, lo zoom e le ultime cartelle usate.

Tiling, Mosaic, Manage Image e il collegamento al RIP restano fuori da questa fase.

## Lingue e assistente DevStudio

Il menu **Lingua** usa le otto lingue di DevStudio 8i. Le traduzioni condivise
vengono importate dal suo Git, le etichette specifiche di CutManager sono nel
catalogo locale. La lingua scelta vale anche per le visite e le risposte in chat.

La prima apertura propone la **Dimostrazione Fotoba XLA** con ingombri di
esempio. Mostra i quattro modi di impaginazione, i dentini delle marche e una
simulazione del montaggio manuale. Il robot spiega ogni passaggio nel fumetto
mentre gli ingombri di esempio occupano il tavolo. Alla chiusura torna il
montaggio aperto. La freccia accanto al tasto **Assistente IA** riapre la demo.

**F1** apre la chat. Il robot e la voce sono configurabili. Dal menu **?** si
possono ripetere la presentazione completa e aprire visite per argomento. Il robot
si sposta fra i controlli e mostra le istruzioni nel fumetto. Le presentazioni
funzionano anche offline. La chat HTTPS su devstudio.it usa il seriale della
licenza attiva di DevStudio 8i, Internet o USB. Il servizio deve avere abilitato
quel seriale anche per l’assistente. **? → Protezione DevStudio** mostra lo stato.
Con la modalità demo puoi importare file, impaginare e usare l’anteprima. La
chat e le esportazioni manuali, hot folder e console richiedono una licenza valida.

All’avvio CutManager mostra la finestra della licenza. Se la licenza è già
valida, mostra il riepilogo ed entra dopo cinque secondi. Per registrare una licenza Internet
inserisci il seriale, premi **Registrazione Internet…** e completa il passaggio
su devstudio.it nel browser. Scarica il file dal sito, quindi premi **Importa
file di licenza…** in CutManager. Dopo la verifica CutManager salva
`%LOCALAPPDATA%/DevStudio/CutManager/licensing/internet-license.json` in formato
KeyCBX cifrato. **? → Protezione DevStudio** riapre la finestra. Per la chiave Rockey puoi selezionare l’ID USB e verificare o importare la registrazione. CutManager controlla il modulo 15 sia nella lista sia nella quindicesima posizione della stringa dei moduli. Per una licenza Full verifica la copertura della data di rilascio, per una licenza a tempo verifica la scadenza.

Il pacchetto Windows include il motore di licenza della release PrintStudio
0.3.25. Può riusare anche una licenza registrata da DevStudio 8i. Se
l’installazione si trova altrove, imposta `DEVSTUDIO8I_APP_DIR` sulla cartella
dell’eseguibile e, se serve, `DEVSTUDIO8I_LICENSE_IMAGES` sulla cartella delle
immagini `.fci`. Il file privato KeyCBX già predisposto localmente si può indicare
con `DEVSTUDIO8I_KEYCBX_FILE` se non si trova in
`userdata/license-protocol/keycbx1.key`. Resta fuori dal pacchetto. Per una
licenza USB il motore verifica la presenza del dongle senza leggerne la memoria.

L’assistente conosce la guida CutManager, le misure e le opzioni del lavoro, gli
ultimi errori e le ultime operazioni. I dati dei controlli escludono percorsi,
nomi dei file e credenziali. Le segnalazioni si possono rivedere prima di inviarle
allo stesso servizio DevStudio. CutManager non raccoglie minidump.

### Aggiornare dal Git DevStudio 8i

Dopo un fetch della copia di riferimento, da CutManager esegui:

```powershell
python tools/sync_devstudio.py 'E:\Git ai\carlo_sviluppo' --ref origin/main
```

L’importatore legge l’istantanea Git senza fare checkout, aggiorna lingue ed
etichette condivise e registra il commit in `assets/locales/devstudio.json`.
Segnala quali file dell’assistente upstream sono cambiati. Per aggiornare le
funzioni, adatta il cambiamento ai controlli e al flusso di CutManager, poi rivedi
`assets/assistant/guida.md`, `assets/assistant/tours/cutmanager.json` e
`assets/locales/cutmanager.json` se cambiano guida o testi. I flussi RIP rimangono in DevStudio.

La prima verifica di una licenza Internet può avvenire online anche senza
KeyCBX locale. In questo caso il codice viene ricordato e viene verificato
online alle aperture successive. Le licenze disponibili offline continuano
a usare i dati KeyCBX cifrati.

## Formati in ingresso

- Vettoriali: PDF, AI con PDF incorporato, SVG e SVGZ. Per l’AI PostScript,
  EPS e PS serve Ghostscript. DXF, CDR, EMF e WMF passano attraverso gli
  importatori disponibili di Inkscape. Le versioni dei file e gli effetti
  supportati dipendono dal convertitore. In SVG filtri o immagini incorporate
  possono risultare raster anche nel PDF.
- Raster: JPEG, PNG/APNG, TIFF, PSD con composito, BMP, GIF, WebP, AVIF,
  HEIC/HEIF, JPEG 2000, JPEG XL, TGA, PCX, DDS, ICO, PNM e altri elencati
  nel dialogo. I file multipagina aggiungono un soggetto per pagina.
- CutManager cerca i convertitori nel PATH e nelle installazioni note di
  Windows. Per scegliere un eseguibile esplicitamente, imposta la variabile
  `CUTMANAGER_INKSCAPE` oppure `CUTMANAGER_GHOSTSCRIPT` al suo percorso.

## Riferimento e perimetro

Il progetto Reader indicato contiene moduli di misura e profilazione. La finestra
di riferimento si trova in `PhotoAPP/photoapp 2.2 3dAI.xojo_xml_project`, blocco
`ImposeFotoba` (ID 2121895935). Comprende 96 metodi, quattro eventi finestra, 235
controlli e gli eventi associati. Sono pertinenti soprattutto i flussi
`addfilelist`, `UsaformatiFOT`, `crea_impose`, `Creapreview`, `CreaPDF`,
`creabarecodefotoba`, `scrivifilemark`, `PreparaImposeHF` e `elaboraHF`.
Il fondale della barra e le immagini dei tasti in riposo, passaggio del mouse e
pressione provengono dai collegamenti in `PhotoAPP/Image/ToolBar`. Il programma è isolato da PhotoAPP e
PrintStudio.

L’interfaccia usa Qt 6.12 Widgets, la stessa famiglia tecnologica di PrintStudio,
tramite PySide6. La geometria usa millimetri, l’anteprima PDF usa PDFium e
l’export usa i form PDF di QPDF, mantenendo i contenuti sorgente vettoriali.
Il TIFF è RGB. Per le tinte piatte si usa il PDF.

Restano fuori ActiveX/RIP, l’archivio stampe esterno, il file laterale XLA170,
la chiusura dopo stampa e la priorità della vecchia hot folder. Duplex e Gera sono
stati ricostruiti a livello di montaggio e PDF. La verifica con un tagliatore reale
resta da fare.

## Compilazione Windows

Con Python 3.11 x64 in un ambiente virtuale:

```powershell
git submodule update --init --recursive
python -m pip install -r requirements.txt PyInstaller==6.22.3
.\build.ps1
$env:PYTHONPATH = 'src'
python -m unittest discover -s tests -v
```

Con una licenza attiva puoi esportare anche da console con i parametri predefiniti.

```powershell
Start-Process -FilePath '.\dist\CutManager\CutManager.exe' -ArgumentList '--export "montaggio.pdf" "sorgente.pdf"' -Wait -PassThru
```

### Pannellizzazione e Mosaico

Il pulsante nella barra apre [PanelTools](https://github.com/CARLOBINI/PanelTools)
nella lingua corrente. La scheda Pannellizzazione separa l’arte in pannelli
con sovrapposizione ai giunti. La scheda Mosaico calcola fuga, faccia finita
e ripiego della tela. **Genera e importa PDF** aggiunge i pannelli al lavoro
aperto; i file si salvano nella cartella scelta e il lavoro conserva i riferimenti.
Il modulo è un sottomodulo Git, da inizializzare anche dopo il clone. Per D8i,
vedi [contratto e procedura di integrazione](vendor/paneltools/docs/INTEGRAZIONE-D8I.md).
