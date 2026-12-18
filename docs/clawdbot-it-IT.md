# OpenClaw 2026.12.13 — Guida ad aggiornamento, backup, ripristino e ritorno alla versione precedente

Richiede Olares 1.12.8 o successivo. Con 1.12.7 aggiorna prima Olares per ricevere questa versione.

**I dati originali restano intatti anche se la migrazione non riesce.** La nuova versione usa una copia separata. Le nuove conversazioni e le modifiche non vengono sincronizzate con la versione precedente. Se elimini i dati dell’app durante la disinstallazione, rischi di perdere entrambe le copie.

**Prima di aggiornare**
Apri `Data/clawdbot/` in File. Tutti i percorsi seguenti partono da questa cartella. Esegui un backup completo dei dati dell’app al di fuori della cartella. Conserva al sicuro le impostazioni e il vecchio pacchetto di installazione. Lascia spazio per entrambe le copie. Aggiorna prima l’installazione principale e poi un clone alla volta. Per ogni clone usa la cartella con il suo ID sotto `Data/`.

**Dopo il primo avvio**
L’app accede a `config/` in sola lettura. Copia in `agent/live/` le conversazioni, la memoria, i file di lavoro, le credenziali, le attività pianificate e le competenze personalizzate supportate del profilo predefinito. Se il nuovo profilo esiste già, l’importazione viene saltata. I canali e le attività compatibili mantengono lo stato di attivazione e possono riprendere subito. Controlla le vecchie conversazioni, le voci in pausa e i conflitti. Invia un messaggio di prova con `default-chat`.

**Se la migrazione sembra incompleta**
Apri `migration/result.json` e controlla `status`.

- `VERIFYING` indica che la verifica è in corso. Controlla di nuovo più tardi. `IMPORTED` conferma che l’importazione è riuscita. `historyStatus` = `NO_DATABASE` indica che mancava il database della cronologia. Gli altri dati possono comunque essere trasferiti.
- Se compare `REJECTED`, conserva gli originali e controlla `reason`. Libera spazio se necessario. Se superi i limiti, esegui un backup esterno prima di spostare temporaneamente i file grandi o in eccesso fuori dall’area di lavoro. Lascia spazio per i metadati entro il limite di 1 GiB e 20.000 voci. Una volta risolto il problema, arresta e riavvia l’app, poi ricontrolla il rapporto. All’avvio l’app verifica lo spazio disponibile e l’integrità del database. Se la verifica della copia fallisce, lascia intatta la cartella `agent/rejected/`.
- Se il database presenta errori, il rapporto continua a mancare, compare `FRESH` nonostante i dati precedenti o il nuovo tentativo fallisce, lascia l’app installata e conserva il database e i registri. Comunica al responsabile solo lo stato e il motivo. Non inviare chiavi o backup.

**Tornare alla versione precedente dell’app**
Se hai cloni, mantieni l’installazione principale e tutti i cloni. Chiedi al responsabile un pacchetto di ripristino che conservi gli ID senza disinstallare l’app. Questo aggiornamento non lo include. Non ricreare i cloni.

Segui questi passaggi solo per un’installazione singola senza cloni.

1. Esegui il backup dei nuovi dati e delle impostazioni. Verifica di avere una copia funzionante del vecchio pacchetto di installazione.
2. Durante la disinstallazione scegli di conservare i dati dell’app. Annulla se non puoi confermare che verranno conservati.
3. Reinstalla il vecchio pacchetto, ripristina le impostazioni se necessario e controlla una vecchia conversazione. Le modifiche della nuova versione restano separate.

**Altre modifiche**
Apri **OpenClaw CLI** dal desktop di Olares. Il terminale privato esegue Bash nel contenitore dell’app e permette di modificare le impostazioni, leggere le credenziali e installare plugin. Esegui solo comandi affidabili. Per la chat, apri OpenClaw. Controlla i vecchi collegamenti al terminale, gli indirizzi delle API, l’autenticazione e gli script. Gli strumenti vengono eseguiti tramite SSH in `sandbox/` senza privilegi di root. L’accesso a Home ed External è facoltativo.

Controlla l’associazione di WhatsApp e le impostazioni di Slack e Feishu. Le cartelle `node/`, `brew/` e `docker/` restano al loro posto. Strumenti, immagini e volumi non vengono importati. Sono inclusi solo i client Docker, Buildx e Compose, senza motore integrato né montaggio del socket dell’host.

**Operazioni facoltative che mantengono la nuova versione**
In File crea un file di testo semplice senza estensione `.txt`. Invia una sola richiesta per riavvio e controlla il risultato.

- **Esportare il nuovo profilo.** Scrivi `backup` in `migration/backup`. Riavvia e verifica che `migration/backup.json` riporti `BACKED_UP`. Salva una copia sicura dello ZIP indicato da `archive` fuori dall’app. Contiene credenziali. Non include la sandbox, le chiavi di identità SSH e le impostazioni dell’app. Conserva anche il backup completo. Puoi esportare fino a 19.999 file normali per un totale massimo di 1 GiB.
- **Ripristinare lo ZIP nella stessa installazione.** Lascia lo ZIP originale in `migration/` e conserva il relativo rapporto di esportazione. Sostituisci `HASH` sia nel nome `migration/restore-HASH` sia nel contenuto `restore HASH` con il valore completo di `sha256` in `migration/backup.json`. Riavvia e controlla che `migration/restore.json` riporti `RESTORED` e un nuovo identificativo `operation`. Ogni ripristino richiede spazio per una copia separata del profilo precedente in `agent/`. Il nome della cartella è in `saved`.
- **Annullare l’importazione e iniziare con un profilo vuoto.** Esegui prima un backup. Sostituisci `ID` nel nome `migration/rollback-ID` e nel contenuto `rollback ID` con il valore completo di `id` in `migration/result.json` dopo l’importazione riuscita. Riavvia e verifica che il rapporto riporti `ROLLED_BACK`. Il profilo importato resta in `agent/rolled-back/`.

Per richieste errate, duplicate o incompatibili controlla `migration/request-error.json`. I file rifiutati vengono rinominati `rejected-…`. Correggi il problema e invia una sola nuova richiesta. Se il passaggio si interrompe, conserva tutti i file e riavvia per continuare.

Dopo aver annullato l’importazione puoi ripristinare lo ZIP della stessa importazione sulla stessa installazione. `saved` identifica il profilo vuoto con le modifiche successive e `retained` il profilo importato conservato in precedenza. Verifica il nuovo valore di `operation`.

`review` elenca canali, attività e competenze. `index` parte da 1 e indica la posizione in `.migration-review/index.json` nello ZIP. Mantieni riservati lo ZIP e le impostazioni.
