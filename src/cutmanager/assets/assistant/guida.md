# Guida CutManager

## intro | CutManager
CutManager impagina file grafici su rotolo o fogli e genera PDF o TIFF con marche di taglio. La barra sinistra raccoglie Image Filter, Impose, Image FIT, Cut Mark, copie speciali e Hot Folder. La lista immagini è a destra e l'anteprima è al centro. Il tavolo mostra un unico foglio continuo. La fascia inferiore riporta dimensioni e righe, con un cursore Zoom e il comando Adatta. Le misure alla sinistra sono in centimetri, White Gap è in millimetri. Il programma prepara i file e non comanda il tagliatore.

## immagini | Importazione e montaggio
Usa Apri file o trascina immagini e PDF. I PDF multipagina e i TIFF multipagina aggiungono un soggetto per pagina. La lista permette di cambiare misure, rotazione e copie. In Area di lavoro imposta la larghezza e confermala con Invio o cambiando campo. CutManager ricalcola il montaggio e mostra l’altezza del foglio. Se un soggetto supera la larghezza utile, appare ingrigito con il contorno rosso e la scritta Fuori area. Per esportare, allarga il rotolo o correggi il soggetto. Puoi regolare margini, passi e altezza minima. In Impose scegli As is, Custom, Tolerance o List Format. In Image FIT scegli Fit To Area, Fit Whole Area o Original Size. Il PDF conserva le sorgenti vettoriali compatibili. EPS e PS usano Ghostscript e alcuni disegni usano Inkscape. Normalize PDF usa Ghostscript.

## xla | Fotoba XLA e dentini
Seleziona Fotoba in Cut Mark. Barcode XLA è attivo normalmente e usa il PNG restituito dal servizio Fotoba storico o dalla cache. Il barcode parte da Cut1=30 e si aggiorna sulla prima riga o al cambio delle posizioni di lama. Il passo X è 4 mm per XLA e la riga contiene un massimo di cinque immagini affiancate. Il PNG occupa 121 × 12 mm. La barra verticale porta una tacca bianca 2 × 3 mm a 183 mm dal fondo. Una seconda a 198 mm indica che le lame mantengono le posizioni nella riga successiva. Le tacche si disegnano alle quote originali quando rientrano nella riga. L'anteprima segnala barcode mancanti e righe troppo corte per le tacche. Un barcode richiesto mancante impedisce l'esportazione. Duplex aggiunge riferimenti per la direzione opposta. La lettura fisica si verifica sulla propria macchina.

## export | PDF, TIFF e copie speciali
Esporta scrive il montaggio. Scegli PDF per vettori, Spot White e CutContour. L'uscita TIFF è RGB, con risoluzione scelta in Preferenze output. Le copie speciali creano i due PDF _cpyN e _End_of_Order; Close Order chiude l'ordine nel secondo PDF. Il lavoro .cutmanager salva impostazioni e riferimenti ai file sorgenti.

## hotfolder | Hot Folder
In Hot Folder indica In Folder e, per l'esportazione automatica, una Out Folder distinta. La scansione attende che i file si stabilizzino. Si può produrre automaticamente in PDF o TIFF e si possono raggruppare lavori per quantità o inattività. Run now avvia il lavoro pronto. Auto preview controlla l'anteprima. La stampante e il tagliatore sono esterni.

## assistente | Assistente, accesso e segnalazioni
F1 apre la chat. Presentazione mostra i controlli reali, anche senza collegamento. Impostazioni assistente controlla la visibilità del robot e la lettura vocale. La chat usa automaticamente la licenza Internet o USB attiva e registrata in DevStudio 8i. Il menu Protezione DevStudio mostra lo stato della licenza. In demo puoi importare file, impaginare e vedere l’anteprima. L’esportazione richiede la licenza. Segnala problema apre un'anteprima anonimizzata. Riferimenti, errori e impostazioni vengono mostrati in anteprima e l'invio parte solo su richiesta esplicita nella finestra.
