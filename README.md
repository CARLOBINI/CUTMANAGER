# CutManager

Prima versione Windows del montaggio per Fotoba. Il pacchetto di sviluppo si avvia con
`dist\CutManager\CutManager.exe`. Tieni la cartella `_internal` accanto all’eseguibile.

## Prova il flusso

1. Apri i file vettoriali o raster oppure trascinali nella finestra.
2. In **Image Filter** imposta larghezza e margini del rotolo in centimetri.
3. In **Impose**, **Image FIT** e **Cut Mark** scegli formato, immagini per riga e marche.
4. Controlla l’anteprima. Le colonne della lista permettono di modificare dimensioni, copie e rotazione.
5. Seleziona **Esporta** per generare il PDF vettoriale o il TIFF RGB alla risoluzione scelta.

Il barcode Fotoba è opzionale. Attivalo e indica una cartella cache con i PNG
compatibili oppure l’URL del servizio che restituisce il barcode per i parametri `Cut1`,
`Cut2` e, se presente, `Jobcode`. In assenza di risposta utilizzabile l’esportazione
segnala errore. L’anteprima indica lo spazio riservato. L’opzione **Hot folder** può
importare automaticamente i file oppure esportarli individualmente in una cartella
distinta. Il lavoro `.cutmanager` conserva riferimenti ai file sorgenti e impostazioni.

## Spalla sinistra di ImposeFotoba

I sei pannelli riprendono l’ordine e le intestazioni di `BaseOP(0…5)`. Lo stato
aperto/chiuso si conserva tra gli avvii. Le misure della spalla sono in cm, con
White Gap in mm. L’altezza automatica mostra la misura calcolata.

- **Image Filter**: area fissa o automatica, formati, quattro margini, passi,
  altezza minima, destinazione e normalizzazione PDF opzionale via Ghostscript.
- **Impose**: formato fisso, originale, tolleranza anche automatica, lista formati
  e overflow, direzione, riferimenti duplex, abbondanza Mirror/Pixel/Fit, Spot
  White e White Gap. Il calcolo automatico confronta la lunghezza dei montaggi.
- **Image FIT**: contenimento, riempimento o dimensione reale, orientamento e ordine.
- **Cut Mark**: crocini, Fotoba, Gera o CutContour, offset ai margini, posizioni,
  opzioni barcode e Index Print. FTP seleziona il servizio HTTP usato dal sorgente
  storico se non è stato impostato un URL personalizzato.
- **Multiple copies special settings**: esporta la coppia PDF `_cpyN` e
  `_End_of_Order`. Close Order aggiunge la chiusura al secondo file.
- **Hot Folder**: configurazione delle cartelle, sottocartelle, avvio automatico,
  anteprima, Run now ed eventuale esportazione a gruppi per quantità o inattività.

Tiling, Mosaic, Manage Image e il collegamento al RIP restano fuori da questa fase.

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
Le icone di apertura, destinazione, anteprima, elaborazione e rapporto provengono
dai collegamenti in `PhotoAPP/Image/ToolBar`. Il programma è isolato da PhotoAPP e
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
python -m pip install -r requirements.txt PyInstaller==6.22.3
.\build.ps1
$env:PYTHONPATH = 'src'
python -m unittest discover -s tests -v
```

Con i parametri predefiniti è disponibile anche l’export da console:

```powershell
Start-Process -FilePath '.\dist\CutManager\CutManager.exe' -ArgumentList '--export "montaggio.pdf" "sorgente.pdf"' -Wait -PassThru
```
