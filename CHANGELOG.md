# Changelog

Tutte le modifiche rilevanti al progetto sono elencate qui.
Il formato segue [Keep a Changelog](https://keepachangelog.com/it-IT/1.1.0/) e il progetto usa il [Versionamento Semantico](https://semver.org/lang/it/).

## [Non rilasciato]

### Aggiunto
- Licenza MIT (`LICENSE`); i file creati da `build_standalone.py` ne contengono il testo e `dist\README.txt` avvisa che il report contiene dati del PC. Nel README, tabella delle licenze delle dipendenze.
- `dist\CrashAnalyzer-Quick-EN.bat`, creato da `build_standalone.py` insieme a `CrashAnalyzer.bat`: versione portatile che parte senza menu, esegue l'analisi rapida e scrive il report in inglese.
- README: sezione «Per chi sviluppa»; `porte_log.ps1` nella struttura del progetto; opzione `--tray` tra i comandi da terminale.

### Modificato
- README riorganizzato per chi arriva dal repository pubblico: riepilogo, avvio rapido, indice, nuova sezione «Privacy e sicurezza» (cosa esce verso internet, dati contenuti nei report di Crash Analyzer, limiti noti del server locale), sezioni «Contribuire» e «Licenza».
- Crash Analyzer: la lingua predefinita del report è ora l'inglese (prima seguiva la lingua di Windows), sia da riga di comando e da `CrashAnalyzer.bat` sia nella dashboard e nell'API `/api/health/run`. L'italiano resta disponibile con `-Lang it`, il tasto `L` o il menu «Lingua del report».
- ROADMAP: la prossima versione è la 2.2 (la 2.1 è già uscita); aggiunti i miglioramenti tecnici emersi dalla revisione.

### Corretto
- Crash Analyzer: il link di ricerca online degli spegnimenti e riavvii pianificati (evento 1074) non contiene più il nome del computer, che finiva nella ricerca su Google.
- Pulizia: la dimensione delle voci non segue più le junction e i collegamenti simbolici. I «Pacchetti inutilizzati di pnpm» risultavano di decine di GB perché l'archivio di pnpm contiene collegamenti alle cartelle dei progetti, che venivano contate per intero.
- Pulizia: la «Cache di uv» considera la cartella indicata da `UV_CACHE_DIR` oltre a quella predefinita in `AppData\Local\uv\cache`, che resta orfana quando la cache viene spostata; prima si misurava una cartella e se ne svuotava un'altra.
- Pulizia: un comando di svuotamento che fallisce (npm, pip, uv, Yarn, pnpm, NuGet) è ora segnato come non riuscito, nel riepilogo e nel Diario; prima risultava riuscito con il messaggio d'errore accanto. Se la cache di uv è in uso l'avviso arriva dopo 15 secondi invece che dopo 5 minuti e dice di chiudere il programma avviato con uv o uvx.
- README: le istruzioni per chiudere il monitor indicavano di terminarlo dalla dashboard, che però rifiuta di chiudere il proprio server; ora indicano la voce «Esci» dell'icona e `Ctrl+C`.

## [2.1.0] - 2026-11-06

### Aggiunto
- **File più grandi sul disco** nella scheda Pulizia (`bigfiles.py`): ricerca su richiesta su tutti i dischi fissi (soglia 500 MB / 1 GB / 5 GB, avanzamento, interruzione), risultati divisi per categoria (video e audio, giochi, immagini disco e VM, archivi e installer, sviluppo e modelli IA, programmi, backup, dump e log, file di sistema, altro) con apertura in Esplora file e spiegazione dei file di sistema (`pagefile.sys`, `hiberfil.sys`, `swapfile.sys`, `MEMORY.DMP`).
  - Gruppo **"rimasti senza uso"**: temporanei vecchi, download interrotti, `.tmp` e dump vecchi, `Windows.old`, `$WINDOWS.~BT`, `$Windows.~WS`, `ESD`, driver estratti; eliminazione solo con scelta e conferma, verifica che il file non sia in uso, cestino quando possibile, UAC per le cartelle protette, voce nel Diario con lo spazio liberato. Il server accetta solo percorsi dell'ultima ricerca.
  - Le cartelle già coperte dalla pulizia guidata (temporanei, dump, Windows Update, Docker) rimandano alla voce corrispondente.
- API `GET /api/bigfiles`, `POST /api/bigfiles/scan`, `/cancel`, `/reveal`, `/delete`.

### Corretto (revisione prima del rilascio)
- Se lo spostamento nel cestino non riusciva, il file veniva eliminato definitivamente senza chiedere: ora l'operazione si ferma e propone di riprovare con «Elimina definitivamente».
- Le cartelle residue (`Windows.old`, `ESD`, `NVIDIA`, `AMD`, `Intel`…) si cercano solo sul disco di sistema: su un altro disco una cartella con lo stesso nome può essere dell'utente. Le cartelle che sono junction non vengono considerate.
- La dimensione di `Windows.old` ora comprende anche la sua `WinSxS` (prima saltata, quindi la cartella risultava molto più piccola).
- Un errore imprevisto durante la ricerca non la lascia più «in corso» per sempre: l'errore compare nella riga di stato.
- Interfaccia: durante la ricerca l'elenco non si ridisegna più ogni 1,5 secondi (resta solo l'avanzamento) e non si può eliminare; se il server non risponde durante un'eliminazione la pagina non resta bloccata; la soglia scelta mostra quella dell'ultima ricerca.

## [2.0.0] - 2026-10-15

Il monitor diventa uno strumento completo: oltre a osservare, controlla la configurazione del PC e la corregge in modo reversibile.

### Aggiunto
- **Scheda "Ottimizzazione"** (`audit.py`, `actions.py`): controllo in sola lettura di alimentazione, avvio automatico, sistema, rete, privacy, sicurezza, driver e BIOS, valido per fissi e portatili, con stato, spiegazione e pulsanti per sistemare.
  - Modifiche disponibili: piano Bilanciato + Prestazioni ottimali, sospensione, dischi, USB, PCIe, Wi-Fi, avvio rapido, programmi all'avvio (interruttore per ciascuno), voci orfane, SysMain, Windows Search, dump automatico, `.wslconfig`, Modalità gioco, risparmio energetico delle schede di rete, DNS cifrato, telemetria, pubblicità e suggerimenti, cronologia attività, firewall, Defender, UAC, Desktop remoto, SMB1.
  - Ogni modifica legge e salva il valore precedente; quelle che richiedono l'amministratore passano da **una sola richiesta UAC** per gruppo (`runner.py`).
  - "Applica i consigliati": elenco con le voci consigliate preselezionate.
- **Scheda "Pulizia"** (`cleanup.py`): dimensioni e svuotamento di temporanei, dump, rapporti di errore, download di Windows Update, componenti DISM, cestino, cache di npm/pip/uv/Yarn/pnpm/NuGet, Docker (immagini, cache e compattazione del disco virtuale), shader NVIDIA/AMD/DirectX, Spotify, Discord; controllo dei programmi da chiudere prima.
- **Scheda "Strumenti"**:
  - **modalità gioco** (`gamemode.py`): chiude le app scelte, Docker Desktop e WSL e le riapre al termine;
  - **benchmark** (`bench.py`): CPU, memoria, disco (sequenziale e latenza 4K), rete e DNS, con confronto tra due prove e avviso se il PC era occupato; durante la misura il monitor sospende la raccolta dei processi;
  - **avvio automatico** del monitor all'accesso a Windows.
- **Scheda "Diario"** (`journal.py`): tutte le modifiche con data, valore precedente ed esito, **annullamento**, note manuali.
- **Storico degli eventi critici** nella scheda Salute: barre per giorno e categoria su 30/90/180 giorni, segnaposto delle modifiche e delle note del Diario, dettaglio al passaggio del mouse, vista a tabella.
- **Icona nell'area di notifica** (`tray.py`, opzione `--tray`): apre la dashboard, mostra lo stato della sentinella, **notifica di Windows** a ogni nuovo evento critico; `Avvia Monitor.bat` e `Avvia come amministratore.bat` la usano.
- Dipendenza `pystray` (facoltativa: senza, il monitor funziona senza icona).

### Modificato
- Le richieste `POST` controllano anche l'intestazione Host, oltre a Origin (protezione dal DNS rebinding), perché ora possono modificare il sistema.
- La sentinella notifica i nuovi eventi a chi è in ascolto (icona) e calcola lo storico per giorno.

## [1.3.0] - 2026-10-15

### Aggiunto
- **Crash Analyzer integrato** (`crash_analyzer.ps1`, versione 2.0.0, nato dallo script `CrashAnalyzer.bat` 1.x):
  - **bilingue italiano/inglese**: parametro `-Lang`, scelta `L` nel menu, lingua di Windows come predefinita;
  - parametri da riga di comando e variabili d'ambiente (`-Mode`, `-Days`, `-OutDir`, `-Json`, `-StatusFile`, `-WinDbg`, `-NoOpen`, `-NoZip`);
  - uscita **`report.json`** e file di avanzamento per la dashboard.
- Nuovi controlli in Crash Analyzer, validi per qualsiasi configurazione:
  - **errori WHEA decodificati per dispositivo**: porta PCIe, dispositivo collegato e tipo di errore (ricevitore, TLP/DLLP, ritrasmissioni…);
  - **collegamento PCIe delle schede video** di qualsiasi produttore (linee e generazione), con `nvidia-smi` anche il massimo dello slot e il limite impostato nel BIOS;
  - **RAM oltre la specifica della piattaforma** (DDR4 e DDR5, Intel 10a-14a generazione e Core Ultra, AMD AM4/7000/8000/9000), più grave se ci sono già crash di memoria;
  - **microcode delle CPU Intel di 13a/14a generazione** (Vmin Shift);
  - build Insider, riavvio in sospeso, driver video più vecchi di un anno, usura della batteria dei portatili, più programmi RGB attivi insieme.
- **Scheda "Salute del sistema"** nella dashboard (`health.py`):
  - sentinella senza permessi di amministratore, aggiornata ogni minuto, con indicatore nell'intestazione e contatore sulla scheda;
  - avvio dell'analisi rapida o completa con richiesta UAC, avanzamento passo per passo, interruzione;
  - visualizzazione del report: ipotesi principale, risultati con cosa fare, PCIe, WHEA, WinDbg, test, eventi filtrabili; apertura del report HTML, della versione testo e dello ZIP;
  - elenco dei report salvati in `crash_reports\`.
- `CrashAnalyzer.bat` nella cartella del progetto e `build_standalone.py`, che crea `dist\CrashAnalyzer.bat` (un solo file da usare su altri PC) con `dist\README.txt` bilingue.
- Endpoint `/api/health`, `/api/health/report`, `/api/health/file`, `/api/health/run`, `/api/health/cancel`, `/api/health/open`.

### Modificato
- Le limitazioni della CPU dal firmware (evento 37, scritto una volta per thread) sono raggruppate in **episodi**: gravità in base a durata e frequenza, e "alta" solo per il vero rallentamento termico.
- Gli errori di disco hanno gravità in base al tipo: blocchi danneggiati e guasti previsti sono gravi, un reset isolato del controller è solo informativo.
- L'ipotesi principale considera anche errori PCIe + problemi del driver video, e una singola schermata blu non viene più descritta come "ricorrente".
- Il controllo XMP non riguarda più solo la DDR4.
- WinDbg non viene più installato automaticamente nelle esecuzioni non interattive: serve `-WinDbg install`.
- Il test del disco parte solo con più di 20 GB liberi (prima 8).

### Corretto
- Con un `PSModulePath` ereditato da PowerShell 7, Windows PowerShell 5.1 poteva non caricare i moduli Storage e PnpDevice.

## [1.2.0] - 2026-10-15

### Aggiunto
- **Riquadro Rete** nel riepilogo: velocità di download e upload in tempo reale, nome della scheda e velocità del collegamento (`network.py`).
- **Test di rete su richiesta**, dal pulsante nel riquadro Rete o con `python network.py`:
  - stabilità della connessione con ping ICMP intervallati al router e a due server internet: pacchetti persi, latenza minima/media/massima, jitter e verdetto in italiano;
  - confronto dei server DNS (attuale, Cloudflare, Google, Quad9, OpenDNS, AdGuard) sugli stessi nomi, con classifica dal più veloce e indicazione se conviene cambiare;
  - errori e pacchetti scartati della scheda di rete;
  - note per interpretare jitter e tempi DNS.
- Endpoint `GET /api/network?pings=N`.

### Note
- Il test usa le API ICMP di Windows, quindi funziona senza permessi di amministratore, e genera meno di 15 KB di traffico.
- Le query DNS del test sono in chiaro (UDP 53); con DNS cifrato o filtri locali i tempi reali possono differire di qualche millisecondo.

## [1.1.0] - 2026-10-14

### Aggiunto
- **Icone delle app** nella lista dei processi e nel pannello di dettaglio, estratte direttamente dagli eseguibili (`icons.py`).
- **Uso della GPU** tramite i contatori di prestazioni di Windows (`gpu.py`):
  - riquadro GPU nel riepilogo, con utilizzo totale, VRAM in uso e nomi delle schede video;
  - colonna GPU ordinabile nella lista;
  - nel dettaglio: percentuale di GPU, tipo di utilizzo (3D, decodifica/codifica video, calcolo…) e memoria GPU dedicata e condivisa.
- **Sezione "Contesto"** nel dettaglio di ogni processo (`context.py`):
  - finestre aperte e relativo titolo;
  - ruolo dei sottoprocessi di Chrome, Edge, Electron e Firefox;
  - processo che l'ha avviato;
  - avvio automatico all'accensione (Registro, cartella Esecuzione automatica, tipo di avvio dei servizi);
  - verifica della firma digitale, con avviso se il file non è firmato e si trova nella cartella utente, o se la firma non è valida.
- **Descrizione automatica** per i processi non presenti nella base di conoscenza, basata su dati del file, indizi dal nome e servizi ospitati.
- Circa 130 nuove descrizioni in `knowledge.py`: periferiche (Corsair, Focusrite, Logitech, GIGABYTE, Intel), giochi e anti-cheat, antivirus, VPN, database, strumenti di controllo remoto e altro.
- Raggruppamento per nome: GPU sommata, contesto preso dall'istanza principale e ruolo di ogni istanza nella tabella delle istanze.
- La ricerca considera anche descrizione automatica, ruolo e titoli delle finestre.

### Modificato
- L'ordine delle righe resta fermo mentre il mouse è sopra la tabella, così il clic non apre il processo sbagliato quando la lista si aggiorna.
- "System Idle Process" non viene più conteggiato come consumo di CPU (indica la CPU libera).

### Corretto
- Descrizioni dei file troncate o con caratteri spuri (es. "Spotify 4File").
- Verifica delle firme non funzionante quando il monitor veniva avviato da PowerShell 7 (variabile `PSModulePath` ereditata).
- Caratteri accentati non letti correttamente dall'output di PowerShell.
- Nel dettaglio di "System Idle Process" comparivano se stesso tra i processi figli e connessioni di rete non sue.
- I processi figli senza nome leggibile ora compaiono come "processo protetto".

## [1.0.0] - 2026-10-14

### Aggiunto
- Prima versione: server locale Python (`monitor.py`) con dashboard web (`index.html`) su http://127.0.0.1:8765.
- Elenco processi in tempo reale con CPU, RAM (working set e privata), I/O disco, thread e PID.
- Riepilogo di sistema: CPU, RAM, disco, numero di processi, tempo di accensione.
- Base di conoscenza con descrizioni in italiano e indicazione "si può chiudere" (`knowledge.py`).
- Lettura di descrizione, azienda, prodotto e versione dalle risorse degli eseguibili.
- Servizi Windows ospitati da ogni processo, con relativa descrizione.
- Avviso per processi di sistema eseguiti fuori da `System32`.
- Dettagli su richiesta: riga di comando, processi padre e figli, priorità, connessioni di rete.
- Raggruppamento per nome, ricerca, filtri per categoria, ordinamento per colonna.
- Terminazione dei processi con conferma.
- File di avvio `Avvia Monitor.bat` e `Avvia come amministratore.bat`.
