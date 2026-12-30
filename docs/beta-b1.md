# Mostro Electrum 0.0.4b1 · solo Testnet4

Base verificata 0ff4ed635b0cced5bde3267d281b4da4ccb41625 (v0.0.4a11).
Nessun cambiamento al protocollo, schema, cifratura, journal o formato dei profili.

## Modifiche

Il worker privato resta unico. Il lock del vault fallisce subito in caso di contesa.
La a11 controllava la coda ogni 100 ms e poteva attendere un secondo tick per
avviare un comando. I segnali Qt accodati ora risvegliano il consumatore alla
ricezione di frame privati e risultati. Il timer resta come recupero. Dopo la
chiusura delle pipe il processo viene atteso direttamente, evitando fino a
100 ms di attesa su un selettore vuoto.

Send può interrompere la lettura autonoma della chat. Le letture opzionali
nel polling rispettano il segnale di priorità. La bozza resta locale in attesa.
Cambio di selezione, tentativo o peer invalida l'invio accodato. L'ack del
relay non prova che il destinatario abbia letto il messaggio. Un esito incerto
blocca il reinvio fino alla riconciliazione. Le scritture e le letture necessarie
alla verifica possono ancora ritardare la chat. Nessuna nuova sessione persistente.

Unlock evita una seconda identity.show. Il primo polling verifica gli ordini
già presenti con order.info e acquisisce le richieste di pagamento pertinenti.
Con ordini locali il recupero completo segue dopo circa tre secondi di spazio
per le azioni interattive. A lista vuota segue subito. Il ciclo completo
include order.sync, recupero chat e rotazione storica, incluso F71. Un ordine
assente localmente richiede ancora il ciclo completo. L'indicatore riflette
letture, errori e freschezza dello snapshot locale. Non certifica la connessione
continua di ciascun relay.

Pay Escrow, Pay Bond, conferma fiat e Release condividono una finestra Qt
non modale. Il pulsante resta disabilitato fino allo snapshot mirato valido.
L'autorizzazione vale una volta sola per sessione, configurazione, ordine,
tentativo e condizioni verificate. Il prezzo Lightning viene ricalcolato da
Electrum prima del pagamento. Una modifica o la scadenza richiede nuova
revisione. Annullare chiude subito la finestra, una lettura può terminare in
background. Non c'è un secondo popup né un pagamento automatico.

## Misure locali comparative

Linux x86_64, stesso host, CLI a11 0.17.1, Qt offscreen con Electrum 4.9.0.
Valori in millisecondi, mediana / p95 / massimo. I due build sono stati misurati
in sequenza con carico di laboratorio concorrente. Piccole differenze sono
compatibili con la variabilità del sistema.

| Percorso | n | a11 | b1 |
|---|---:|---:|---:|
| Clic → popup e gestione eventi | 30 | 5,88 / 6,43 / 8,04 | 6,06 / 7,50 / 13,03 |
| Send → accodamento locale | 30 | 1,04 / 1,39 / 1,77 | 0,94 / 2,11 / 3,59 |
| Send → chiamata di review con risultato pronto | 30 | 143,29 / 188,47 / 191,85 | 11,02 / 15,77 / 18,14 |
| Frame simulato → invalidazione in Qt | 30 | 51,68 / 95,00 / 96,67 | 4,34 / 5,12 / 5,54 |
| identity.show con password e vault vuoto | 20 | 214,66 / 236,02 / 245,72 | 209,49 / 234,15 / 237,62 |
| order.mine locale con chiave in sessione | 20 | 48,98 / 155,51 / 155,66 | 49,50 / 55,57 / 55,86 |
| Avvio lista pubblica → connessione WebSocket loopback | 10 | 4,91 / 5,45 / 5,45 | 4,49 / 14,35 / 14,35 |
| Lista pubblica completa su loopback | 10 | 7,88 / 10,22 / 10,22 | 7,86 / 44,43 / 44,43 |

Dettaglio PERF b1 per le operazioni locali con identità temporanea, inclusa
la creazione. Avvio Popen (165) 0,3 / 0,5 / 1,2 ms, controlli iniziali e lock
(41) 0,2 / 0,3 / 7,7 ms, vault con password (21) 154 / 174,9 / 181,2 ms,
vault con chiave già disponibile (20) 0,1 / 0,2 / 0,2 ms. La connessione
loopback include avvio del processo e handshake. Il massimo della lista
pubblica è aumentato. Non si deduce un miglioramento del trasporto remoto.

Per riprodurre la prova Qt impostare MOSTRO_LOCAL_LAB=0 nel test
test_electrum.Integration.test_zip_lifecycle con le variabili di scripts/check.sh
e tests nel PYTHONPATH. Usare 1800 per il soak. Per a11 applicare la sola funzione
local_lab e la chiamata al banco di prova originale. Per il vault eseguire
identity.init una volta in profilo temporaneo, poi 20 sessioni distinte con
identity.show e order.mine con poll vuoto. Il relay locale segue test_cli.test_local_relay
con timer dall'avvio di LIST all'handler WebSocket e al ritorno di run.

La UI simulata sostituisce la rete e l'esecuzione del comando. Misura la presa
in carico del clic, senza misurare la pubblicazione o il rendering fisico.
Non sono stati misurati arrivo di un evento autenticato reale, messaggio locale
disegnato, recupero di un trade reale, latenza WAN, relay DEV, daemon, order.info,
message.list, verifica finanziaria completa o consegna end-to-end. I timer PERF
indicano tempi aggregati per comando e non separano quei componenti di rete.
Nessuna operazione finanziaria reale.

## Verifica e installazione Rocky Linux 9 x86_64

Usare Electrum 4.8.1 AppImage verificata su Rocky 9. La 4.9.0 è stata provata
da sorgente. La sua AppImage può richiedere glibc 2.35. Non aggiornare la
glibc di sistema. Il massimo simbolo richiesto dal backend è GLIBC_2.34.

- ZIP b1 di 9.156.571 byte, limite 10.000.000.
- SHA-256 ZIP `39c8fffa5bafe76978740f8dfe7669d449035388222c211bd6273dfc55d7cfcf`.
- SHA-256 CLI `d71df75dcc34d84ce03ec97edb1e235e5191093adec964530278e8d32ea35cdd`.

Da checkout b1 verificato, collocare ZIP e checksum in dist/. Per ricostruire
lo stesso pacchetto partire dallo ZIP della release a11 nel checkout, verificare
l'hash e usare questi comandi con Python 3.12.

```bash
set -eu
echo '429e544f9e6a184111f84dd480a54111a9fd5fea4f53666d405ae61694d712c2  mostro-electrum-0.0.4a11.zip' | sha256sum -c -
unzip -oq mostro-electrum-0.0.4a11.zip 'mostro/bin/linux-x86_64/*' -d plugin
(cd plugin/mostro/bin/linux-x86_64 && sha256sum -c mostro-cli.sha256)
python3 scripts/build.py
```

Chiudere Electrum e i daemon di entrambi i profili. Eseguire un backup
protetto a freddo dei profili. Verificare i digest indipendentemente prima
di installare. Da root del checkout con Python 3.12 in PATH eseguire

```bash
set -eu
(cd dist && sha256sum -c mostro-electrum-0.0.4b1.zip.sha256)
unzip -p dist/mostro-electrum-0.0.4b1.zip mostro/bin/linux-x86_64/mostro-cli | sha256sum
```

Confrontare i due risultati con i valori sopra. Verificare le policy esistenti
di entrambi i profili contro [i pin DEV](rocky9.md) e il digest CLI. Se un
pin differisce fermarsi e verificare la provenienza. Nessun aggiornamento
policy per chi usa il binario a11 pubblicato. Eseguire
`bash scripts/update-dev-plugin.sh` solo dopo le verifiche. L'installer salva
gli ZIP in ~/mostro-plugin-backups e ripristina i precedenti in caso di errore.
Riavviare separatamente i profili Buyer e Seller in Testnet4, autorizzare
tramite Electrum e selezionare embedded. Nessuna CLI esterna.

Rollback manuale a Electrum chiuso, spostare fuori dai plugin il solo ZIP b1
di ciascun profilo, ripristinare i rispettivi ZIP verificati dalle sottocartelle
buyer e seller del backup indicato e autorizzarli nuovamente. Non ripristinare
journal o vault obsoleti. Riconciliare ogni esito incerto prima di agire.

## Collaudo manuale

1. Controllare rete, pin, nodo, versione, identità, canali e liquidità come
   in [trade.md](trade.md). Fermarsi se manca un requisito. Nessuna operazione
   finanziaria senza autorizzazione esplicita del responsabile del test.
2. Sbloccare i due profili, cronometrare ordine attivo e recupero storico.
   Aprire due trade, alternare la selezione, inviare durante Sync e controllare
   bozze e messaggi sulla controparte ufficiale. Interrompere e ripristinare
   la rete. Verificare recupero senza duplicati, Lock, Unlock e chiusura.
3. BUY con importo di prova autorizzato, pubblicare come Buyer, prendere come
   Seller. Controllare fattura Buyer, bond se richiesto ed escrow Seller.
   Annullare una verifica, controllare che non parta nulla. Riaprire, confrontare
   nodo, UUID, importo, fee e hash. Confermare solo se corretti.
4. Simulare la fase fiat senza denaro reale secondo il piano di laboratorio.
   Il Buyer conferma, il Seller verifica autonomamente prima di Release.
   Controllare esito Lightning e stato finale da entrambi i profili.
5. SELL invertendo maker e taker, ripetere i controlli. Provare scadenza e
   cambio selezione durante la verifica. Un esito ignoto impone arresto e
   riconciliazione, mai un secondo pagamento. Raccogliere solo durate PERF,
   senza dati di wallet, chat o fatture.

## Esiti e limiti

- scripts/check.sh con MOSTRO_CLI puntato al binario a11 verificato. Ruff,
  formato, Bandit -ll, packaging e checksum superati. Electrum 4.9.0 da
  sorgente 121/121, Electrum 4.8.1 da sorgente 6/6. Sono inclusi test di
  rollback, doppio pagamento, scadenza, storico F71 e invalidazione delle
  conferme. I test Qt simulano quote e pagamenti. Nessun wallet utente.
- scripts/setup-linux.sh ha preparato Electrum e secp256k1 e si è fermato
  per assenza di Cargo. Compilazione e test unitari Rust non eseguiti in
  locale. Sorgenti Rust invariati. CLI di release esercitata dai test Python.
- Soak finale 4.9.0 offscreen, 1.803,288 s inclusa inizializzazione e chiusura.
  2.108 cicli di popup, annullamento, coda chat, frame privato sintetico e
  invalidazione, con gap ogni dieci cicli. Mediana / p95 / massimo in ms
  per popup 6,86 / 10,38 / 59,52, accodamento 1,07 / 1,69 / 41,46, avvio
  review 12,01 / 16,83 / 87,13, evento 4,74 / 7,10 / 50,22.
  RSS da 148.312 a 149.096 KiB, FD da 12 a 8. Sessione simulata rinnovata
  nel banco, scadenza verificata separatamente. In parallelo 29 esecuzioni
  riuscite di test_trading.Trading.test_real_identity con vault temporaneo,
  CLI reale e risposte private simulate. Nessun mostro-cli residuo ai
  campionamenti tra prove o alla chiusura.
- Il banco Qt senza configurazione operativa ha registrato 87 avvisi
  "Mostro public read failed". Il soak privato ha superato le asserzioni.
  La continuità del book pubblico non è verificata. Verificare il feed prima
  di ogni collaudo operativo. Il test di loopback è circoscritto.
- GO per collaudo controllato Testnet4 a partire dalle verifiche in lettura.
  Fermarsi se book, policy, riconciliazione o controlli Lightning non sono
  validi. Restano da provare Rocky nativo, rete reale, interoperabilità
  con l'app ufficiale e BUY/SELL autorizzati. Nessun uso mainnet.
