# Roadmap

Idee e miglioramenti previsti, in ordine indicativo di priorità. Nessuna data è garantita.

## Prossima versione (2.2)

- [ ] **Interfaccia bilingue** italiano/inglese con selettore di lingua (oggi è bilingue solo Crash Analyzer).
- [ ] Crash Analyzer: confronto tra due report (prima e dopo un intervento).
- [ ] **Temperature** di CPU e GPU, dove i sensori sono accessibili (es. tramite LibreHardwareMonitor, se presente), anche nei report di Crash Analyzer.
- [ ] **Grafici storici** delle risorse: andamento di CPU, RAM, GPU e rete negli ultimi minuti, per il sistema e per il singolo processo.
- [ ] **Traffico di rete per processo** (download/upload in KB/s), non solo l'elenco delle connessioni.
- [ ] **Test di rete in background** a intervalli regolari, con storico di perdite e jitter per i problemi saltuari.
- [ ] Test DNS anche su server cifrati (DoH/DoT) e in IPv6.
- [ ] Ottimizzazione: controllo facoltativo, su richiesta, delle versioni più recenti dei driver video sui siti dei produttori.
- [ ] Modalità gioco: attivazione automatica all'avvio di un gioco scelto.

## Versioni successive

- [ ] **Albero dei processi**: vista gerarchica padre → figli.
- [ ] **Attività pianificate**: indicare se un processo è stato avviato da un'attività pianificata, ed elencarle nella scheda Ottimizzazione.
- [ ] **Avvisi configurabili**: notifica quando un processo supera una soglia di CPU, RAM o GPU per troppo tempo.
- [ ] **Esportazione** dell'istantanea dei processi, del controllo del PC e del diario in CSV o JSON.
- [ ] **Azioni aggiuntive sui processi**: apri cartella del file, cambia priorità, sospendi/riprendi.
- [ ] Aggiornamento automatico della sezione "Contesto" mentre il pannello di dettaglio è aperto.
- [ ] Ampliamento continuo della base di conoscenza (`knowledge.py`).
- [ ] Controllo facoltativo degli eseguibili sconosciuti su servizi di reputazione (es. hash su VirusTotal), solo su richiesta esplicita.

## Miglioramenti tecnici

Dalla revisione del codice:

- [ ] **Sicurezza del server locale**: controllo dell'indirizzo anche sulle richieste di lettura, segreto di sessione, protezione dall'incorniciamento, azioni dell'Ottimizzazione scelte dal server e non dal browser.
- [ ] **Reversibilità garantita**: Diario che non si perde se un file è illeggibile, annullamento disponibile anche quando una modifica si ferma a metà, modalità gioco che ricorda le app chiuse anche dopo un'interruzione.
- [ ] **Una sola istanza** del monitor: oggi un secondo avvio può far partire un secondo server.
- [ ] **Eliminazioni più prudenti** nei «rimasti senza uso»: solo vere cartelle temporanee, ricontrollo del file prima di eliminare.
- [ ] Crash Analyzer: sezioni PCIe, WHEA e WinDbg sempre visibili nella dashboard anche con una sola scheda video; errori di lettura del registro eventi segnalati invece che mostrati come «nessun evento».
- [ ] **Uso da tastiera** e accessibilità della dashboard: tabella dei processi, schede, finestre di conferma, annunci di stato, contrasto.
- [ ] Dashboard più leggera: nessun aggiornamento a scheda nascosta, tabella aggiornata solo dove cambia.
- [ ] Test automatici per la classificazione dei processi, il controllo del PC e le azioni (applicazione e annullamento), con pytest e Pester.

Altri:

- [ ] Eseguibile unico (es. con PyInstaller), avviabile senza installare Python.
- [ ] Lettura dei contatori GPU che include subito i processi appena avviati.
- [ ] Impostazioni persistenti (porta, intervallo di aggiornamento, colonne visibili).
- [ ] Pulizia: leggere la posizione reale delle cache di npm, pip, Yarn e pnpm (oggi si misura la cartella predefinita; per uv è già così) ed età dei file temporanei valutata file per file e non sulla cartella che li contiene.

## Completato

- [x] Pulizia: **file più grandi sul disco** per categoria e gruppo "rimasti senza uso" eliminabile (2.1)
- [x] Scheda **Ottimizzazione** con correzioni reversibili, **Pulizia** guidata, **modalità gioco**, **benchmark** prima/dopo, **Diario** con annullamento, **storico** della sentinella, **icona nell'area di notifica** con notifiche e **avvio automatico** (2.0)
- [x] Crash Analyzer integrato, bilingue, con sentinella degli eventi critici e scheda "Salute del sistema" (1.3)
- [x] Velocità di rete in tempo reale, test di stabilità della connessione e confronto dei server DNS (1.2)
- [x] Icone delle app (1.1)
- [x] Uso della GPU per processo e totale (1.1)
- [x] Descrizioni approfondite per i processi sconosciuti e sezione "Contesto" (1.1)
- [x] Dashboard di base con descrizioni, risorse e servizi (1.0)
