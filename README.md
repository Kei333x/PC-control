<div align="center">

# PC-control

**Monitor Processi** — dashboard locale per Windows 10/11: processi spiegati in chiaro, salute del sistema, ottimizzazione reversibile e pulizia guidata.

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB)
![Licenza MIT](https://img.shields.io/badge/licenza-MIT-green)
![Solo in locale](https://img.shields.io/badge/rete-solo%20127.0.0.1-informational)

</div>

![La scheda Processi della dashboard](docs/dashboard.png)

<sub>Schermata con dati dimostrativi.</sub>

> **English summary** — A local dashboard for Windows 10/11. It lists every running process and explains what it does and whether it is safe to close, watches system health (crashes, blue screens, hardware errors), audits your configuration with fixes you can undo, and cleans caches safely. It runs entirely on your PC (`127.0.0.1` only, no telemetry). The interface is in Italian; Crash Analyzer reports are available in English.

## In breve

| | |
|---|---|
| **Processi** | Tutti i processi attivi con CPU, RAM, GPU, disco e rete, e una spiegazione in italiano di cosa sono e se si possono chiudere |
| **Salute del sistema** | Sentinella per crash, schermate blu, spegnimenti improvvisi ed errori hardware; analisi approfondita con Crash Analyzer |
| **Ottimizzazione** | Controllo della configurazione in 7 gruppi con correzioni reversibili: ogni modifica si può annullare |
| **Pulizia** | Cache e file temporanei che si ricreano da soli, più la ricerca dei file più grandi sul disco |
| **Strumenti** | Modalità gioco, benchmark prima/dopo, avvio automatico con icona nell'area di notifica |
| **Diario** | Registro di tutte le modifiche fatte, con valore precedente e annullamento |

Nessuna installazione, nessun account, nessuna libreria nel browser: un server Python locale e una sola pagina web.

## Avvio rapido

```powershell
git clone https://github.com/Kei333x/PC-control.git
cd PC-control
python -m pip install --user -r requirements.txt
python monitor.py
```

Si apre il browser su http://127.0.0.1:8765. In alternativa scarica lo ZIP da **Code → Download ZIP**, estrailo e fai doppio clic su `Avvia Monitor.bat`.

## Indice

- [Funzionalità](#funzionalità)
- [Requisiti](#requisiti) · [Avvio](#avvio)
- [Crash Analyzer](#crash-analyzer)
- [Privacy e sicurezza](#privacy-e-sicurezza)
- [Test di rete da terminale](#test-di-rete-da-terminale)
- [Come aggiungere una descrizione](#come-aggiungere-una-descrizione)
- [API locali](#api-locali) · [Struttura del progetto](#struttura-del-progetto)
- [Limitazioni note](#limitazioni-note)
- [Contribuire](#contribuire) · [Licenza](#licenza)

## Funzionalità

- **Elenco processi in tempo reale** (aggiornamento ogni 2 secondi), con icona dell'app, CPU, RAM, GPU, I/O disco, thread e PID.
- **Scheda "Salute del sistema"**:
  - **sentinella** sempre attiva, senza permessi di amministratore: ogni minuto conta reset del driver video, errori hardware WHEA, spegnimenti improvvisi e schermate blu dall'ultimo avvio e negli ultimi 7 giorni; un indicatore in alto diventa rosso appena compare un evento critico;
  - **analisi di crash** con un clic (rapida o completa, periodo, lingua del report italiano/inglese): esegue Crash Analyzer con la richiesta UAC, mostra l'avanzamento e poi i risultati direttamente nella pagina: ipotesi principale, problemi con cosa fare, collegamento PCIe della scheda video, errori WHEA per dispositivo, analisi WinDbg, test ed eventi filtrabili per categoria;
  - **report salvati** in `crash_reports\`, riapribili dalla dashboard, con versione HTML completa, testo e ZIP;
  - **storico degli eventi critici** (30, 90 o 180 giorni): barre impilate per giorno e categoria, con le modifiche e le note del Diario come linee tratteggiate, così si vede se un intervento ha funzionato; dettaglio al passaggio del mouse e vista a tabella.
- **Scheda "Ottimizzazione"**: controllo della configurazione in 7 gruppi, valido su qualsiasi PC (fisso o portatile), con stato (a posto / da valutare / consigliato / problema), spiegazione e pulsante per sistemare:
  - **Alimentazione**: piano energetico, sospensione, spegnimento dei dischi, sospensione selettiva USB, risparmio PCIe, Wi-Fi, avvio rapido (sul portatile cambia solo l'alimentazione da rete);
  - **Avvio automatico**: programmi all'avvio con interruttore per ciascuno, voci orfane, voci che puntano a file inesistenti, programmi non firmati, riavvio in sospeso;
  - **Sistema**: SysMain, Windows Search, file di paging, dump delle schermate blu, spazio su disco, build Insider, limiti di WSL/Docker (`.wslconfig`), Modalità gioco, pianificazione GPU;
  - **Rete**: velocità del collegamento rispetto alla scheda, risparmio energetico della scheda, DNS cifrato;
  - **Privacy**: dati diagnostici, ID pubblicitario, app promozionali e suggerimenti, cronologia attività;
  - **Sicurezza**: antivirus, firewall, Secure Boot, TPM, VBS e integrità della memoria, UAC, Desktop remoto, SMB1, programmi di accesso remoto;
  - **Driver e BIOS**: versione e data del BIOS, microcode delle CPU Intel di 13a/14a generazione, driver video con link ai siti ufficiali, driver molto vecchi, dispositivi con errori.
  
  Ogni modifica salva il valore precedente nel Diario e si può annullare. Le modifiche che richiedono l'amministratore passano da **una sola richiesta UAC**, anche se sono più di una. Il pulsante **"Applica i consigliati"** propone l'elenco con le voci consigliate già selezionate e quelle personali da scegliere.
- **Scheda "Pulizia"**: dimensione di cache e file temporanei (Windows, rapporti di errore, Windows Update, DISM, cestino, npm, pip, uv, Yarn, pnpm, NuGet, Docker con compattazione del disco virtuale, shader NVIDIA/AMD/DirectX, Spotify, Discord) e pulizia con un clic. Si cancella solo ciò che si ricrea da solo; i file personali (Download) sono solo mostrati; le dimensioni non contano ciò che sta dietro junction e collegamenti; una pulizia non riuscita è segnalata come tale; le voci che richiedono un programma chiuso lo verificano prima.
  - **File più grandi sul disco** (su richiesta, soglia 500 MB / 1 GB / 5 GB): cerca su tutti i dischi fissi, con avanzamento e interruzione, e divide i file per categoria (video e audio, giochi, immagini disco e macchine virtuali, archivi e installer, sviluppo e modelli IA, programmi installati, backup, dump e log, file di sistema con la spiegazione di `pagefile.sys`/`hiberfil.sys`/`swapfile.sys`, altro). Ogni file si apre in Esplora file. Il gruppo **"rimasti senza uso"** (temporanei più vecchi di 3 giorni, download interrotti, `.tmp` vecchi, dump di crash vecchi, `Windows.old`, `$WINDOWS.~BT`, `$Windows.~WS`, `ESD`, driver NVIDIA/AMD/Intel estratti) è l'unico eliminabile: scelta esplicita, conferma, verifica che il file non sia in uso, cestino quando possibile (altrimenti lo dice), UAC per le cartelle protette, tutto nel Diario. `Package Cache` di ProgramData è mostrata ma non eliminabile (serve ai programmi di disinstallazione). Le cartelle residue si cercano solo sul disco di sistema. Se il cestino non accetta un file, il monitor non lo elimina di sua iniziativa: chiede di riprovare con «Elimina definitivamente». Non segue junction e collegamenti simbolici e salta `WinSxS` e `node_modules` (tranne dentro `Windows.old`, che si misura per intero). La prima ricerca può richiedere qualche minuto; le successive sono molto più rapide.
- **Scheda "Strumenti"**:
  - **modalità gioco**: chiude le app scelte (con richiesta normale; forzata solo se attivata), Docker Desktop e WSL, mostra la RAM liberata e al termine riapre tutto;
  - **benchmark prima/dopo** (circa 30 secondi): CPU su un core e su tutti, memoria, disco (sequenziale e latenza 4K), latenza internet e DNS; confronto tra due prove con le differenze in percentuale e avviso se il PC era occupato durante la misura;
  - **avvio automatico** del monitor all'accesso a Windows, con icona nell'area di notifica.
- **Scheda "Diario"**: tutte le modifiche fatte dal monitor (con data, valore precedente, esito) con annullamento, più note manuali per gli interventi fatti a mano (BIOS, hardware…).
- **Icona nell'area di notifica** (con `--tray`, usata da `Avvia Monitor.bat` e dall'avvio automatico): apre la dashboard, mostra lo stato della sentinella e invia una **notifica di Windows** quando compare un nuovo evento critico.
- **Riepilogo di sistema**: uso di CPU, RAM, GPU (con VRAM in uso e nomi delle schede video), disco di sistema, numero di processi, tempo di accensione e **velocità di rete** in tempo reale (download/upload, scheda e velocità del collegamento).
- **Test di rete su richiesta** (pulsante nel riquadro Rete, oppure `python network.py` da terminale):
  - **stabilità della connessione**: ping intervallati al router di casa e a due server internet, con pacchetti persi, latenza minima/media/massima e jitter, più un verdetto in italiano che distingue i problemi "dentro casa" da quelli dell'operatore;
  - **confronto dei server DNS**: interroga il DNS attuale e i principali DNS pubblici (Cloudflare, Google, Quad9, OpenDNS, AdGuard) sugli stessi nomi e li ordina dal più veloce, dicendo se vale la pena cambiare;
  - errori e pacchetti scartati della scheda di rete;
  - genera meno di 15 KB di traffico e non richiede permessi di amministratore (usa le API ICMP di Windows).
- **Descrizioni in italiano** per circa 300 processi comuni (Windows, driver, antivirus, browser, giochi, strumenti di sviluppo…), con indicazione se è **sicuro chiuderli**.
- **Descrizione automatica** per i processi sconosciuti, ricavata da:
  - dati del file eseguibile (descrizione, azienda, prodotto, versione);
  - indizi dal nome (programma di aggiornamento, icona di notifica, servizio, gestore dei crash…);
  - servizi Windows ospitati (fondamentale per `svchost.exe`).
- **Sezione "Contesto"** nel dettaglio di ogni processo:
  - finestre aperte e relativo titolo, oppure lavoro in background;
  - **ruolo dei sottoprocessi** di Chrome, Edge, Electron e Firefox (scheda, estensione, GPU, rete, audio…);
  - processo che l'ha avviato e processi figli;
  - **avvio automatico** all'accensione (chiavi Run del Registro, cartella Esecuzione automatica, servizi);
  - **firma digitale** (chi l'ha firmato, oppure avviso se non è firmato o se la firma non è valida);
  - per cosa usa la GPU (3D, decodifica/codifica video, calcolo…).
- **Avvisi di sicurezza**: segnala i processi con nomi di sistema (es. `svchost.exe`) che non si trovano in `System32`, tipico dei malware.
- **Dettagli avanzati**: riga di comando, cartella di lavoro, priorità, tempo CPU totale, handle, connessioni di rete.
- **Raggruppamento per nome** (es. tutte le istanze di Chrome sommate), ricerca libera, filtri per categoria, ordinamento per colonna.
- **Terminazione dei processi** con conferma e avviso se il processo è critico.
- Tema chiaro/scuro automatico, layout adatto anche a finestre strette.

## Requisiti

- Windows 10 o 11
- Python 3.10 o superiore
- Dipendenze Python (vedi `requirements.txt`):

```powershell
python -m pip install --user -r requirements.txt
```

| Dipendenza | A cosa serve | Licenza |
|---|---|---|
| [psutil](https://github.com/giampaolo/psutil) | Dati su processi e sistema | BSD-3-Clause |
| [Pillow](https://github.com/python-pillow/Pillow) | Icone dei programmi | MIT-CMU |
| [pystray](https://github.com/moses-palmer/pystray) | Icona nell'area di notifica (facoltativa) | LGPL-3.0 |

Le dipendenze si installano con `pip` e non sono incluse nel repository.

## Avvio

| File | Cosa fa |
|---|---|
| `Avvia Monitor.bat` | Avvia il monitor in background con l'icona nell'area di notifica e apre il browser su http://127.0.0.1:8765 |
| `Avvia come amministratore.bat` | Come sopra, ma con permessi di amministratore: mostra percorso, icona, firma e consumi anche dei processi di sistema protetti |

In alternativa, da terminale:

```powershell
python monitor.py               # apre automaticamente il browser
python monitor.py --no-browser  # solo server
python monitor.py --tray        # con l'icona nell'area di notifica
```

Se il monitor è già in esecuzione, un nuovo avvio si limita ad aprire il browser.

**Per chiuderlo:** tasto destro sull'icona nell'area di notifica → **Esci**; se l'hai avviato da terminale, `Ctrl+C`. Senza icona, termina da Gestione attività il processo `pythonw.exe` la cui riga di comando contiene `monitor.py` (la dashboard non può terminare il proprio server).

## Crash Analyzer

Analisi di crash e spegnimenti improvvisi di Windows (`crash_analyzer.ps1`). Non modifica il sistema: legge registri ed eventi, chkdsk lavora in sola lettura e sfc verifica soltanto. L'unica installazione possibile è WinDbg, e solo se richiesta.

**Analisi rapida (2-5 minuti):**
- spegnimenti imprevisti (Kernel-Power 41) classificati in: schermata blu, spegnimento improvviso senza errori (alimentazione/temperatura), tasto di accensione tenuto premuto, crash in sospensione;
- schermate blu con nome, categoria (RAM, driver, scheda video, disco, hardware, file di sistema) e spiegazione; lettura dell'intestazione dei minidump;
- **errori hardware WHEA decodificati per dispositivo**: per gli errori PCIe indica la porta, il dispositivo collegato (es. la scheda video) e il tipo di errore (es. "errore del ricevitore" = segnale elettrico degradato);
- **collegamento PCIe delle schede video** di qualsiasi produttore: linee e generazione attuali e massime, con avviso se la scheda lavora a x8 invece di x16 o se la generazione è limitata nel BIOS (con `nvidia-smi` anche il massimo dello slot);
- **RAM oltre la specifica ufficiale della piattaforma** (profili XMP/EXPO), riconoscendo Intel 10a-14a generazione e Core Ultra, AMD Ryzen AM4, 7000/8000 e 9000;
- **microcode delle CPU Intel di 13a/14a generazione** (problema di degrado Vmin Shift: serve 0x12B o successivo);
- errori di disco/controller (gravità in base al tipo: blocchi danneggiati e guasti previsti sono gravi, reset isolati no), danneggiamenti NTFS, problemi del driver video, blocchi recuperati (LiveKernelEvent);
- limitazioni della CPU dal firmware raggruppate in **episodi**, distinguendo il vero rallentamento termico dai limiti di potenza;
- salute SMART, temperatura e usura dei dischi; spazio libero; configurazione di dump e file di paging;
- driver di terze parti (antivirus, anti-cheat, overclock, RGB) e **conflitti tra più programmi RGB**;
- build Insider, riavvii in sospeso, macchine virtuali, BIOS datati, driver video vecchi, **usura della batteria** dei portatili.

**Analisi completa (15-40 minuti):** in più WinDbg (`!analyze -v`) sui dump per individuare il driver colpevole, `chkdsk` in sola lettura, DISM CheckHealth e `sfc /verifyonly`, test della RAM dentro Windows e test di scrittura e rilettura di 2 GB sul disco di sistema (solo con più di 20 GB liberi).

**Risultato:** `REPORT.html` (interattivo, con filtri per categoria e link di ricerca), `REPORT.txt` (da incollare in chat o email), `report.json` (per la dashboard), dati grezzi e copie dei minidump in `data\` e `minidump\`, più uno ZIP.

> [!WARNING]
> Il report e lo ZIP contengono dati del tuo PC: nome del computer e dell'utente, hardware, programmi e driver installati, registro eventi e copie dei minidump (che possono includere frammenti di memoria). Inviali solo a persone di cui ti fidi e **non allegarli a una segnalazione pubblica**.

### Modi di usarlo

| Modo | Come |
|---|---|
| Dalla dashboard | Scheda **Salute del sistema** → **Avvia analisi** (accetta la finestra UAC) |
| Da questa cartella | Doppio clic su `CrashAnalyzer.bat`: menu interattivo con scelta della lingua (`L`) |
| Su un altro PC | `python build_standalone.py` crea `dist\CrashAnalyzer.bat`, un unico file con lo script dentro, più `dist\README.txt` bilingue. Sul PC di destinazione non serve Python |
| Versione veloce, su qualsiasi PC | `dist\CrashAnalyzer-Quick-EN.bat` (creato dallo stesso comando): parte subito senza menu, analisi rapida, report in inglese |

Da riga di comando (come amministratore):

```powershell
powershell -ExecutionPolicy Bypass -File crash_analyzer.ps1 -Mode quick -Lang en -Days 30 -OutDir C:\Report -Json
```

| Parametro | Valori | Predefinito |
|---|---|---|
| `-Mode` | `quick`, `full` (senza: menu interattivo) | menu |
| `-Lang` | `it`, `en` | `en` |
| `-Days` | numero di giorni da analizzare | 90 |
| `-OutDir` | cartella del report | `Desktop\Crash-Report-PC-DATA` |
| `-Json` | scrive anche `report.json` | no |
| `-StatusFile` | file JSON con l'avanzamento (usato dalla dashboard) | nessuno |
| `-WinDbg` | `ask`, `install`, `skip` | `ask` dal menu, `skip` altrimenti |
| `-NoOpen`, `-NoZip` | non apre il report / non crea lo ZIP | no |

Le stesse impostazioni si possono dare con le variabili d'ambiente `CRASH_MODE` (`1`/`2`/`quick`/`full`), `CRASH_LANG`, `CRASH_DAYS`, `CRASH_OUTDIR`, `CRASH_WINDBG`. Compatibile con Windows PowerShell 5.1 e PowerShell 7.

## Privacy e sicurezza

- **Solo in locale**: il server ascolta su `127.0.0.1` e non è raggiungibile da altri computer. Non c'è telemetria e nessun report viene inviato in automatico.
- **Quando esce traffico verso internet**, sempre su tua azione:
  - test di rete, confronto DNS e benchmark: ping e query DNS verso server pubblici (Cloudflare, Google, Quad9, OpenDNS, AdGuard);
  - pulsanti di ricerca online: aprono Google nel browser con il nome del processo o il modello della scheda madre;
  - analisi completa di Crash Analyzer con WinDbg: scarica i simboli di debug dai server Microsoft.
- **Modifiche reversibili**: prima di cambiare un'impostazione il monitor salva il valore precedente nel Diario, da cui si può annullare. Le eliminazioni riguardano solo ciò che si ricrea da solo o i residui che scegli tu, con il cestino quando possibile.
- **Permessi di amministratore**: le operazioni che li richiedono passano da una richiesta UAC esplicita. Con `Avvia come amministratore.bat` l'intero server gira con privilegi elevati: usalo solo quando ti serve vedere i processi di sistema protetti.
- **Protezione delle richieste**: quelle che modificano il sistema (`POST`) controllano le intestazioni Origin e Host. Non c'è ancora un segreto di sessione né lo stesso controllo sulle richieste di lettura: sono tra i miglioramenti previsti in [`ROADMAP.md`](ROADMAP.md).
- **Report di Crash Analyzer**: contengono dati del tuo PC, vedi l'avviso nella sezione [Crash Analyzer](#crash-analyzer).
- **Dati locali**: diario, benchmark e impostazioni stanno in `data\`, i report in `crash_reports\`; entrambe le cartelle sono escluse dal repository.

## Test di rete da terminale

```powershell
python network.py       # 20 ping per destinazione (circa 10 secondi)
python network.py 40    # test più lungo, utile per cogliere oscillazioni saltuarie
```

Stampa la stessa tabella mostrata dalla dashboard. Le query DNS del test sono in chiaro (UDP 53): se usi un DNS cifrato (DoH/DoT) o un filtro come AdGuard, i tempi reali possono differire di qualche millisecondo.

## Come aggiungere una descrizione

Apri `knowledge.py` e aggiungi una voce al dizionario `KNOWN`, con il nome dell'eseguibile in minuscolo:

```python
"nomeprogramma.exe": ("App", "Cosa fa il programma, spiegato in modo semplice.", "sì"),
```

- **Categorie:** `Sistema`, `Servizio`, `Sicurezza`, `Driver`, `App`, `Sviluppo`, `Altro`.
- **Si può chiudere:** `"sì"`, `"sconsigliato"` oppure `"no"` (critico per Windows).

Riavvia il monitor per applicare le modifiche.

## API locali

| Endpoint | Descrizione |
|---|---|
| `GET /api/processes` | Elenco dei processi con risorse, descrizioni e contesto, più i dati di sistema |
| `GET /api/details?pid=N` | Dettagli calcolati su richiesta: riga di comando, processi padre e figli, connessioni di rete |
| `GET /api/icon?path=...` | Icona PNG dell'eseguibile (solo per processi in esecuzione) |
| `GET /api/network?pings=20` | Esegue il test di rete (5-60 ping per destinazione) e restituisce stabilità, classifica DNS, dati della scheda e verdetti. Richiede circa 10 secondi; un solo test alla volta |
| `GET /api/health` | Sentinella (conteggi e ultimi eventi), stato dell'analisi in corso, elenco dei report salvati |
| `GET /api/health/report?id=...` | Report salvato in formato JSON |
| `GET /api/health/file?id=...&name=REPORT.html` | File del report (`REPORT.html` o `REPORT.txt`) |
| `POST /api/health/run?mode=quick&lang=it&days=90&windbg=skip` | Avvia l'analisi con la richiesta UAC (una sola alla volta) |
| `POST /api/health/cancel` | Interrompe l'analisi in corso |
| `POST /api/health/open?id=...` | Apre in Esplora file lo ZIP o la cartella del report |
| `GET /api/health/history?days=90` | Eventi critici per giorno e categoria, con i segnaposto del Diario |
| `GET /api/audit` · `POST /api/audit/refresh` | Voci del controllo del PC ed elenco dei programmi all'avvio / nuovo controllo |
| `POST /api/actions/run` | Applica una o più modifiche (corpo JSON `{"items":[{"id":…,"params":{…}}]}`) |
| `GET /api/journal` · `POST /api/journal/undo?id=` · `POST /api/journal/note` · `POST /api/journal/delete?id=` | Diario: elenco, annullamento, note manuali |
| `GET /api/cleanup` · `POST /api/cleanup/scan` · `POST /api/cleanup/run` · `POST /api/cleanup/open?id=` | Pulizia: dimensioni, ricalcolo, svuotamento (`{"ids":[…]}`), apertura cartella |
| `GET /api/bigfiles` · `POST /api/bigfiles/scan` · `POST /api/bigfiles/cancel` · `POST /api/bigfiles/reveal` · `POST /api/bigfiles/delete` | File più grandi: stato e risultati con avanzamento, avvio (`{"min":byte}`), interruzione, apertura in Esplora file (`{"path":…}`), eliminazione dei soli "rimasti senza uso" dell'ultima ricerca (`{"paths":[…],"permanent":false}`) |
| `GET /api/gamemode` · `POST /api/gamemode/settings` · `POST /api/gamemode/on` · `POST /api/gamemode/off` | Modalità gioco |
| `GET /api/bench` · `POST /api/bench/run` · `POST /api/bench/delete?id=` | Benchmark |
| `GET /api/settings` · `POST /api/settings/autostart` | Avvio automatico e icona |
| `POST /api/open` | Apre una pagina delle Impostazioni di Windows o un indirizzo `https://` nel browser |
| `POST /api/kill?pid=N` | Termina il processo (con controllo di Origin e Host) |

## Struttura del progetto

| File | Contenuto |
|---|---|
| `monitor.py` | Server HTTP locale, raccolta dei dati sui processi, API e assemblaggio delle descrizioni |
| `knowledge.py` | Base di conoscenza: descrizioni in italiano, categorie e indicazione "si può chiudere" |
| `context.py` | Finestre aperte, avvio automatico, firma digitale, ruolo dei sottoprocessi, indizi dal nome |
| `gpu.py` | Uso della GPU per processo tramite i contatori di prestazioni di Windows (PDH) |
| `icons.py` | Estrazione delle icone dagli eseguibili e conversione in PNG |
| `audit.py` | Controllo della configurazione (scheda Ottimizzazione): raccolta dei dati in sola lettura e valutazione delle voci |
| `actions.py` | Modifiche applicabili dalla scheda Ottimizzazione: valore precedente, applicazione, annullamento |
| `runner.py` | Esecuzione di script PowerShell, con un'unica richiesta UAC per gruppo di operazioni |
| `journal.py` | Diario degli interventi (`data\journal.json`) |
| `cleanup.py` | Pulizia guidata: dimensioni e svuotamento di cache e temporanei |
| `bigfiles.py` | File più grandi sul disco: ricerca su richiesta per categoria, residui eliminabili (cestino, UAC), eseguibile anche da solo (`python bigfiles.py [GB]`) |
| `gamemode.py` | Modalità gioco: chiusura e riapertura delle app, Docker e WSL |
| `bench.py` | Benchmark prima/dopo (CPU, memoria, disco, rete), eseguibile anche da solo |
| `tray.py` | Icona nell'area di notifica, notifiche e avvio automatico |
| `health.py` | Sentinella degli eventi critici, avvio di Crash Analyzer con la richiesta UAC, gestione dei report salvati |
| `crash_analyzer.ps1` | Crash Analyzer: crash, schermate blu, errori hardware, dischi, driver e piattaforma (italiano/inglese) |
| `CrashAnalyzer.bat` | Avvia Crash Analyzer da questa cartella con il menu interattivo |
| `build_standalone.py` | Crea `dist\CrashAnalyzer.bat`, la versione in un solo file da usare su altri PC |
| `network.py` | Velocità di rete in tempo reale, test di stabilità (ping ICMP) e confronto dei server DNS; eseguibile anche da solo |
| `index.html` | Interfaccia web (HTML, CSS e JavaScript, nessuna libreria esterna) |
| `porte_log.ps1` | Script a sé, in sola lettura: registra in `data\porte_*.csv` le porte dinamiche usate da ogni processo, finché non premi `Ctrl+C` |

## Limitazioni note

- Senza permessi di amministratore, alcuni processi di sistema non mostrano percorso, icona, firma e consumi di disco.
- I processi avviati da poco compaiono nella colonna GPU entro circa 30 secondi.
- La verifica delle firme digitali avviene in background: al primo avvio può richiedere qualche secondo.
- Il test di rete misura solo IPv4; i server DNS IPv6 configurati vengono ignorati.
- Windows non registra le temperature reali di CPU e GPU né la qualità dell'alimentazione: per gli spegnimenti senza schermata blu servono anche HWiNFO64 e, se possibile, la prova di un altro alimentatore.
- Il test della RAM di Crash Analyzer è un controllo di base: il test affidabile resta MemTest86 da chiavetta USB.
- Interrompendo un'analisi completa, eventuali processi figli già avviati (WinDbg, chkdsk) proseguono fino alla fine per conto loro.
- I report in `crash_reports\` non vengono cancellati automaticamente.
- L'interfaccia della dashboard è in italiano; i report di Crash Analyzer sono in italiano o in inglese.
- Il controllo del PC richiede 10-20 secondi e la misura della pulizia fino a un minuto: vengono preparati in background dopo l'avvio.
- Pulizia: la cache di uv non si svuota finché è aperto un programma avviato con `uv` o `uvx` (la voce lo segnala). Per npm, pip, Yarn e pnpm si misura la cartella predefinita: se è stata spostata altrove, la dimensione mostrata non corrisponde. «Cache di npm» svuota i pacchetti scaricati, non i log né i pacchetti di `npx`, quindi non scende a zero.
- La modalità gioco chiude i programmi come il pulsante X: quelli che chiedono di salvare restano aperti, a meno di attivare la chiusura forzata.
- L'icona nell'area di notifica richiede la libreria `pystray` (in `requirements.txt`); senza, il monitor funziona lo stesso.
- I dati del monitor (diario, benchmark, impostazioni, stato della modalità gioco) stanno in `data\`.
- Funziona solo su Windows.

## Contribuire

Segnalazioni e proposte sono benvenute nelle [Issue](https://github.com/Kei333x/PC-control/issues). Prima di allegare schermate o report controlla che non contengano dati personali (nome del computer, percorsi, righe di comando).

- Il modo più semplice per contribuire è [aggiungere la descrizione di un programma](#come-aggiungere-una-descrizione).
- Idee e miglioramenti previsti: [`ROADMAP.md`](ROADMAP.md). Novità delle versioni: [`CHANGELOG.md`](CHANGELOG.md).
- Vincoli del progetto: nessuna libreria esterna nell'interfaccia, compatibilità con Windows PowerShell 5.1, ogni modifica al sistema deve essere annullabile.
- Non ci sono ancora test automatici. La struttura prevista è pytest in `tests\` e Pester in `tests\ps\`.

## Licenza

[MIT](LICENSE): puoi usarlo, modificarlo e ridistribuirlo liberamente. Il software è fornito così com'è, senza garanzie: le modifiche al sistema sono pensate per essere annullabili, ma usalo sotto la tua responsabilità. I file creati da `build_standalone.py` contengono il testo della licenza, così li accompagna anche quando vengono copiati da soli.
