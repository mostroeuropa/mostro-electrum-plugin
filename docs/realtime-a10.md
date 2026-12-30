# Mostro Electrum 0.0.4a10 · Testnet4

Base a9 verificata a 5a49b14946e56dd88714994c0dc2f44d4351caf5.
Il collaudo BUY e SELL riferito dall’operatore riguarda la a9.
**GO per laboratorio isolato. NO-GO per release stabile.** Occorre provare la a10
su Rocky, con le due controparti, il daemon DEV e il wallet dell’operatore
di laboratorio. Non utilizzare denaro, profili o chiavi di produzione.

## Build nativa cumulativa su Rocky Linux 9 x86_64

Usare un account di test su un host di laboratorio con /dev/shm in tmpfs,
senza swap attivo, rustup stable (Rust almeno 1.94) e Python 3.12.
Se i controlli falliscono fermarsi. Non sostituire la glibc.
Le dipendenze Qt possono variare con la versione del desktop.

```bash
set -eu
umask 077
sudo dnf install git make gcc gcc-c++ pkgconf-pkg-config openssl-devel binutils python3.12 python3.12-pip python3.12-devel mesa-libEGL mesa-libGL libxkbcommon dbus-libs fontconfig libXrender libX11-xcb unzip
test "$(uname -m)" = x86_64
test "$(findmnt -n -o FSTYPE /dev/shm)" = tmpfs
test "$(wc -l < /proc/swaps)" -eq 1
git clone --branch feature/v0.0.4a10-realtime-guided-ux --single-branch https://github.com/mostroeuropa/mostro-electrum.git mostro-a10
cd mostro-a10
git merge-base --is-ancestor 5a49b14946e56dd88714994c0dc2f44d4351caf5 HEAD
git rev-parse HEAD
```

Confrontare HEAD con il commit consegnato. Usare una directory di build
nuova. Lasciare intatto il checkout della a9. La prima venv seleziona Python
3.12 per gli script che usano python3. Le altre due sono create dallo script.

```bash
set -eu
export MOSTRO_DEV="$HOME/.local/share/mostro-build-a10"
python3.12 -m venv "$MOSTRO_DEV/bootstrap"
export PATH="$MOSTRO_DEV/bootstrap/bin:$HOME/.cargo/bin:$PATH"
rustup run stable rustc --version
scripts/setup-linux.sh
scripts/check.sh
(cd dist && sha256sum -c mostro-electrum-0.0.4a10.zip.sha256)
bin=plugin/mostro/bin/linux-x86_64/mostro-cli
getconf GNU_LIBC_VERSION
readelf -V "$bin" | grep -oE 'GLIBC_[0-9.]+' | sort -Vu | tail -1
"$bin" --version
```

La patch si applica al CLI 0.17.1, commit 0665895f0a9806756252bd34a0572416f7c13e61.
Lo script confronta il checkout con un indice Git isolato, usa Cargo.lock e
crea lo ZIP con il backend incorporato. Non riutilizzare il digest di un altro
binario. Il vincolo Electrum è di 10.000.000 byte per lo ZIP.

In cloud la build nativa richiedeva GLIBC_2.39. Per lo ZIP di questa prova
ho eseguito `scripts/link-linux-234.sh` tra setup e check su Debian x86_64.
Questo passaggio facoltativo per Debian estrae due pacchetti Bookworm
2.36-9+deb12u14 verificati con SHA-256 dall’indice firmato, collega il solo
eseguibile e controlla le versioni dei simboli ELF dopo lo strip.
La versione massima richiesta è GLIBC_2.34. La verifica dei simboli
non certifica l’esecuzione su Rocky. La CI standard usa l’ambiente nativo
di GitHub e può produrre un requisito e digest diversi. Per Rocky preferire
la procedura nativa sopra. Non installare pacchetti Debian su Rocky.

Per uno ZIP ricevuto verificare il digest attraverso una fonte indipendente.
La verifica del file .sha256 nello stesso archivio di distribuzione non prova
l'autenticità del pacchetto. Verificare anche la provenienza di Electrum.

## Installazione e aggiornamento

Chiudere Electrum e salvare separatamente i profili, inclusi vault e journal.
Per aggiornare entrambi i profili preesistenti dal checkout della stessa build
eseguire `scripts/update-dev-plugin.sh`. Verifica il contenuto contro i sorgenti,
crea backup sotto ~/mostro-plugin-backups, sostituisce ogni ZIP con rename
atomico e rilegge entrambi. Ripristina i file precedenti in caso di eccezione.
L'atomicità è per singolo file. In caso di interruzione elettrica controllare
entrambi i profili e ripristinare i soli ZIP dal backup a Electrum chiuso.
Se lo ZIP ha un nome personalizzato usare il gestore plugin di Electrum.

Per la prima installazione creare i profili Testnet4 con i comandi sotto,
usare Strumenti → Plugin → Aggiungi e selezionare lo ZIP per ciascuno.
Autorizzare sempre tramite Electrum, anche quando cambia solo il digest.
Chiudere Electrum prima di creare la policy. Questo blocco genera solo
policy mancanti e mostra il pin per aggiornare quelle esistenti, preservando
le impostazioni locali di commissioni, CLTV e scadenza. Verificare tali
parametri con l'operatore del laboratorio prima di procedere.

```bash
set -eu
umask 077
test "$(findmnt -n -o FSTYPE /dev/shm)" = tmpfs
test "$(wc -l < /proc/swaps)" -eq 1
zip=dist/mostro-electrum-0.0.4a10.zip
pin=$(unzip -p "$zip" mostro/bin/linux-x86_64/mostro-cli | sha256sum | cut -d' ' -f1)
test "$pin" = "$(unzip -p "$zip" mostro/bin/linux-x86_64/mostro-cli.sha256 | cut -d' ' -f1)"
echo "$pin"
for role in buyer seller; do
  dir="$HOME/.electrum-mostro-$role/testnet4"
  test -d "$dir"
  policy="$dir/mostro-testnet4.json"
  if test -e "$policy"; then
    echo "Verificare manualmente il campo sha256 in $policy"
  else
    (set -C; sed "s/@CLI_SHA256@/$pin/" config/mostro-testnet4.json.in > "$policy")
  fi
done
```

```bash
electrum --testnet4 -D "$HOME/.electrum-mostro-buyer" &
electrum --testnet4 -D "$HOME/.electrum-mostro-seller" &
```

Selezionare Mostro → Impostazioni, verificare Testnet4, chiave e relay DEV,
salvare con intervallo 30 s. Usare identità di prova indipendenti e
passphrase distinte. Mai inserire il seed Electrum nel plugin.

Il rilevamento dei processi distingue launcher, AppImage, AppRun di Electrum,
script Python e daemon. Un editor con un file electrum aperto non blocca
l’aggiornamento. Per launcher personalizzati verificare anche manualmente
che nessun processo usi i profili. Dopo un rollback verificare il pin del
backend ripristinato. Non riportare indietro il journal per ripetere una
transazione.

## Realtime e modello di fiducia

Nella a9 la notifica risvegliava una lettura, che poteva attendere la fine
di una riconciliazione e una seconda interrogazione della chat. Questo
spiega una fonte di ritardo. Il contributo della rete ai 5–7 secondi
osservati non è misurabile qui.

- Il watcher pubblico segnala eventi firmati e provoca una lettura del book.
  I burst vengono accorpati. Il catalogo delle valute ancora valido si riusa.
  Il book conserva la selezione a termini identici. Nessun evento pubblico
  autorizza un’operazione privata.
- Fino a quattro watcher privati per finestra su copie temporanee indipendenti.
  Il trade selezionato ha priorità. Oltre il limite, rotazione ogni 15 s per
  gli altri. I trade fuori dal gruppo non ricevono eventi in continuo.
  Sessione di 15 minuti, watcher di 600 s, replay di un minuto e backoff
  fino a 60 s più jitter. Lock e chiusura invalidano il canale.
- La pipe JSON v2 è legata a wallet, sessione, nodo, UUID e chiave del tentativo.
  La CLI verifica i messaggi Nostr. Passano chat e identificativi degli eventi
  del daemon, senza payload di pagamento. Nessuna porta di ascolto nel plugin.
  Coda da 64 frame, cache di 4096 ID, fino a 800 messaggi in attesa di
  salvataggio nel vault. Un arretrato o un’interruzione possono richiedere
  recupero dal relay. La chat ricevuta appena prima del lock può non essere
  ancora persistita. Vedere [contratto e confronto statico](chat.md).
- Qt consuma la coda ogni 100 ms anche durante le letture. Per la chat
  aggiorna il thread locale ordinato e deduplicato. Per nuovi eventi daemon
  invalida l’autorizzazione, rilegge order.info per il singolo ordine e
  verifica message.list se necessario. La procedura riapre ancora il vault
  e l’elenco locale delle chiavi. Nessuna ricerca storica remota nel giro
  mirato. Il polling periodico copre riconnessioni, ordini mancanti e recupero.
- Le richieste dell’utente interrompono le letture facoltative dello storico
  e della chat. Una lettura indispensabile già in corso può ritardare la
  conferma. Una sola scrittura per volta. Per escrow, bond, fiat e release
  i termini vengono verificati di nuovo prima della conferma. Un cambio
  di selezione, sessione, tentativo o dati invalida la richiesta. L’invoice
  usa il controllo del piano di payout. Un esito incerto richiede riscontro.
- La guida distingue protocollo e accredito Lightning. Un ordine riproposto
  mostra il range. L’assenza di prove private mantiene il tentativo in
  riconciliazione anche con UUID ricomparso nel book. La CLI limita la
  ricerca storica a 10080 minuti e 200 messaggi senza paginazione per UUID.
  Una richiesta Electrum scaduta viene segnalata dopo confronto di hash,
  importo e HTLC. Il journal originale resta disponibile in Avanzate.
- Interfaccia principale e guida in inglese, italiano, spagnolo, francese,
  tedesco e portoghese. Alcuni errori, diagnostica e finestre secondarie
  restano in inglese. La CLI supporta unità intere. Il form accetta la
  parte decimale locale pari a zero per fiat e blocca frazioni non nulle.

## Collaudo dell'operatore

1. Controllare identità, pin, rete, fee e journal dopo riapertura. Con pin
   alterato su un profilo sacrificabile il backend deve rifiutare l'avvio.
2. Con due identità DEV provare BUY e SELL, prezzo fisso e range. Misurare
   separatamente evento, aggiornamento della vista e conferma del daemon.
   Verificare l'assenza di Sync obbligatorio. Registrare solo tempi e conteggi.
3. Lasciare scadere la richiesta invoice, poi l'escrow su un altro trade.
   Verificare entrambi i ruoli, UUID riproposto e nuova chiave, senza
   selezionare il tentativo vecchio. Archiviare, bloccare e riaprire.
4. Disconnettere il client dal relay, poi riconnetterlo. Provare chat
   bidirezionale con l'app ufficiale, duplicati, non letti e bozze.
   Verificare che un invio incerto non venga ripetuto automaticamente.
5. Solo dopo autorizzazione esplicita, seguire [trade.md](trade.md) per
   bond, invoice, escrow e rilascio, con fiat simulato. Controllare importi,
   scadenze, CLTV, hash, commissioni e ogni singola conferma. Ripetere
   annullamento e disputa su ordini separati. Fermarsi davanti a esiti incerti.
6. Lasciare scadere la sessione, chiudere sotto carico e controllare che
   processi, file descriptor e directory private in tmpfs vengano rilasciati.
   Ripetere per almeno 30 minuti. Confrontare con a9 sullo stesso laboratorio.

Se la vista è indisponibile controllare prima versione, glibc, autorizzazione,
policy, tmpfs e swap. Usare Sync per recupero manuale e Avanzate per lo stato
originale. Non incollare messaggi, invoice o chiavi in segnalazioni pubbliche.
Se manca una prova mantenere il tentativo aperto alla riconciliazione.

7. Con due trade attivi, lasciare aperto una bozza nel primo mentre arriva
   una chat sul secondo. Cambiare selezione durante una notifica. Verificare
   focus, contatore e ordine dei messaggi. Durante una sincronizzazione
   premere una volta Crea fattura. Verificare che un cambio d’importo o
   tentativo annulli la richiesta e non possa avviare un pagamento.
8. Provare 800×600, 900×800, 1024×768, 1920×1080 e metà schermo 960×1080,
   anche a 125% e 150%. Controllare scorrimento, Tab e Shift+Tab, premium
   negativo, importi fuori range, conservazione dei valori e testo localizzato.

## Risultati locali

1.191 test Rust superati sul checkout upstream con patch. Superati 120 test nella suite su
Electrum 4.9.0 e 6 test su 4.8.1 con plugin ZIP, Ruff, Bandit e checksum.
Le prove di aggiornamento usano profili temporanei, includono installazione
a pari versione, manomissione e rollback dopo il secondo cambio di file.
Le cinque geometrie indicate sopra sono dimensioni Qt logiche, provate
offscreen con fattori 1, 1.25 e 1.5. Non è stato provato un desktop Rocky.

| Loopback, tempi in ms | Campioni | Mediana | p95 | Massimo |
|---|---:|---:|---:|---:|
| Chat fino al rendering Qt | 50 | 64,04 | 111,51 | 124,66 |
| Evento del daemon e stato sintetico fino al rendering Qt | 50 | 71,15 | 118,74 | 142,93 |

Il test Rust pubblica eventi firmati su un relay locale con chiavi effimere.
Il tempo parte subito prima della pubblicazione, include verifica nel CLI
debug, pipe, coda, timer Qt da 100 ms, aggiornamento del modello e cattura
della finestra. Per gli stati si esercita refresh_private con risposte
order.info sintetiche dopo l’invalidazione. Sono esclusi accesso al vault,
tempo di un daemon remoto, saldo Lightning e latenza di un display fisico.
I dati **non** dimostrano i tempi sul campo né un ciclo finanziario reale.
I cicli BUY e SELL esercitano proiezioni di stato e autorizzazioni per entrambi
i ruoli. L’integrazione col relay verifica chat e segnalazione privata.

### Ripetere le misure dalla radice del checkout

```bash
export PATH="$MOSTRO_DEV/ev/bin:$PATH"
export LD_LIBRARY_PATH="$MOSTRO_DEV/secp/lib"
export TEST_ELECTRUM=4.9.0 QT_QPA_PLATFORM=offscreen
export PYTHONPATH="$MOSTRO_DEV/electrum:tests"
export MOSTRO_CLI="$MOSTRO_DEV/mostro-cli/target/debug/mostro-cli"
export MOSTRO_BENCH_BIN="$(find "$MOSTRO_DEV/mostro-cli/target/debug" -name 'order_watch_process-*' -type f -executable -print -quit)"
test -x "$MOSTRO_BENCH_BIN"
MOSTRO_SHOTS="$PWD/dist/shots" python -m unittest test_electrum.Integration
unset MOSTRO_BENCH_BIN
for scale in 1.25 1.5; do
  QT_SCALE_FACTOR=$scale MOSTRO_SHOTS="$PWD/dist/shots-$scale" python -m unittest test_electrum.Integration
done
python -m scripts.soak
SOAK_SECONDS=180 MOSTRO_CLI="$PWD/plugin/mostro/bin/linux-x86_64/mostro-cli" python -m scripts.soak
```

Le prove di durata usano il watcher pubblico su loopback, duplicati e disconnessioni ogni 25 eventi. Il processo di prova registra tempi, conteggi, RSS e file descriptor senza contenuti privati.

| Backend pubblico | Durata | Eventi osservati | Sottoscrizioni | Risultato |
|---|---:|---:|---:|---|
| Debug | 1.801 s | 1.601 | 65 | PASS |
| Incorporato nello ZIP | 180 s | 162 | 7 | PASS |

Nel test lungo, campionamento ogni 10 s, un solo PID figlio, 10–11 descriptor
e zero file nel profilo temporaneo. Alla chiusura il processo è terminato.
RSS da 22.184 a 27.732 KiB. La crescita richiede una misura più lunga per
escludere perdite. Nel secondo test ho aggiunto il conteggio diretto sul
relay, con picco di una connessione e zero attive alla chiusura.
Il test di 30 minuti non copre il vault privato né l’intera applicazione Qt.

Digest SHA-256 dello ZIP di laboratorio cloud
`699101f0c88ce309100975210493bf613d86644208ecac2f7d58180cb1cb2bf8`.
