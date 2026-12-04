# CutManager

Prima versione Windows del montaggio per Fotoba. Il pacchetto di sviluppo si avvia con
`dist\CutManager\CutManager.exe`. Tieni la cartella `_internal` accanto all’eseguibile.

## Prova il flusso

1. Apri i file vettoriali o raster oppure trascinali nella finestra.
2. Nella scheda **Area** imposta larghezza e margini del rotolo in millimetri.
3. Nelle schede **Imponi** e **Marche** scegli formato, copie per riga e marche.
4. Controlla l’anteprima. Le colonne della lista permettono di modificare dimensioni, copie e rotazione.
5. Seleziona **Esporta** per generare il PDF vettoriale o il TIFF RGB alla risoluzione scelta.

Il barcode Fotoba è opzionale. Attivalo e indica una cartella cache con i PNG
compatibili oppure l’URL del servizio che restituisce il barcode per i parametri `Cut1`,
`Cut2` e, se presente, `Jobcode`. In assenza di risposta utilizzabile l’esportazione
segnala errore. L’anteprima indica lo spazio riservato. L’opzione **Hot folder** può
importare automaticamente i file oppure esportarli individualmente in una cartella
distinta. Il lavoro `.cutmanager` conserva riferimenti ai file sorgenti e impostazioni.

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

Restano da riprodurre le varianti duplex, i flussi Gera, Mosaic e ActiveX/RIP,
l’archivio stampe esterno, il file laterale XLA170, i profili/output della vecchia
pipeline TIFF e i flussi legacy di hot folder con ordini multipli. I test software
non attestano la lettura delle marche su un tagliatore reale.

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
