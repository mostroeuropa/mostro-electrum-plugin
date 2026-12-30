# MostroEuropa 0.0.4a9 · Testnet4

Partenza verificata su feature/v0.0.4a9-realtime-ux a 1288e79bf61b8c7d9e673071067d9826750289d3.
Solo profili di laboratorio. Nessun accesso a VPS o fondi reali.
Verificare il sistema prima di aprire un wallet. Per questa build Linux x86-64
readelf riporta GLIBC_2.39. Su Rocky Linux 9 standard (2.34) fermarsi e
ricompilare su un sistema compatibile. La compatibilità Rocky resta da provare.

## Build e verifica

Usare un checkout fidato, Python 3.12 con venv, rustup stable, Git, binutils,
compilatore C/C++, make e librerie Qt come nel workflow Plugin. Il primo
blocco è per chi costruisce il pacchetto. Il backend è incluso nello ZIP.

```bash
set -eu
export MOSTRO_DEV="$HOME/.local/share/mostro-build-a9"
scripts/setup-linux.sh
scripts/check.sh
(cd dist && sha256sum -c mostro-electrum-0.0.4a9.zip.sha256)
readelf -V plugin/mostro/bin/linux-x86_64/mostro-cli | grep -oE 'GLIBC_[0-9.]+' | sort -Vu | tail -1
getconf GNU_LIBC_VERSION
```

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
zip=dist/mostro-electrum-0.0.4a9.zip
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

## Architettura e sicurezza

Per finestra, un processo pubblico per il book e uno privato per il trade
verificato selezionato. Comunicazione unidirezionale su stdout dedicato,
nessun listener locale. L'ambiente del processo imposta MOSTRO_PUBLIC_STREAM
o MOSTRO_PRIVATE_STREAM. Frame ASCII terminati da LF, `changed` per
invalidare la vista e `ping` per il battito pubblico. Un frame sconosciuto o
troppo lungo interrompe la lettura. Il contesto è quello del processo, del
wallet, della sessione e della selezione. Nessun dato di pagamento passa
su questo canale. Le risposte JSON alle singole operazioni rimangono
isolate per processo. L'eseguibile viene letto dal loader autorizzato di
Electrum, verificato con i due digest e sigillato in memoria dal kernel.

Il watcher pubblico riusa Session::live, verifica sottoscrizione, autore,
kind e firma, ricorda 512 ID e si rinnova ogni ora. Lato privato Follow::UntilEnd
segue messaggi e chat della chiave locale su copia volatile isolata, con
replay iniziale di un minuto e rinnovo dopo dieci minuti. Il supervisore
ritenta con ritardo esponenziale fino a 60 s più jitter. Il recupero dei
buchi dipende anche dagli snapshot periodici e dai limiti del relay.
Il lock cancella il watcher e le operazioni in corso. Verificare sempre
l'esito di un'operazione già trasmessa. Non ripetere pagamenti o chat incerti.

Il ciclo privato ha un budget di 20 s per le chiamate dopo l'apertura del
vault. Un batch legge fino a dieci ordini. In caso di warning si isolano
al massimo due richieste individuali. Un timeout del batch non genera dieci
retry. Una richiesta storica per giro scorre gli UUID irrisolti, anche con
selezione fissa. message.list accetta 10080 minuti e massimo 200 messaggi.
La CLI non espone paginazione dello storico per singolo ordine. Un troncamento
o una chiave non letta impediscono di concludere il recupero. Non inferire
una cancellazione da pending pubblico o orders_not_returned. Le prove
storiche non abilitano azioni né aggiornano il journal. Il riuso di UUID
con una chiave diversa conserva la proiezione e la chat precedenti nel
vault. La vista Archiviati è temporanea fino al lock e non sospende la
riconciliazione. Il formato cifrato rimane invariato.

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
   Ripetere per almeno 30 minuti. Confrontare con a8 sullo stesso laboratorio.

Se la vista è indisponibile controllare prima versione, glibc, autorizzazione,
policy, tmpfs e swap. Usare Sync per recupero manuale e Avanzate per lo stato
originale. Non incollare messaggi, invoice o chiavi in segnalazioni pubbliche.
Se manca una prova mantenere il tentativo aperto alla riconciliazione.

## Limiti della verifica

Simulazione con relay loopback e dati sintetici. Il test pubblico invia tre
eventi e relativi duplicati su una sola REQ. Il test Rust embedded_stream
misura la notifica chat incluso il ritardo programmato. I test Qt usano
il plugin installato e il vero binario per la versione. Le proiezioni BUY
e SELL sono sintetiche. Restano da verificare la latenza fino alla UI,
la prova di durata, l'interoperabilità sul campo e l'intero regolamento
Lightning. Gli ordini non selezionati dipendono ancora dal ciclo periodico.
Alcune conferme, schermate diagnostiche ed errori restano in inglese.

## Risultati locali sul checkout a9

- Build locked debug e release con la patch versionata. 1190 test Rust superati, inclusi i 345 della libreria. Cargo ha segnalato la dipendenza inutilizzata lnurl-rs.
- Ruff, controllo formato e Bandit da scripts/check.sh superati. 112 test Python con Electrum 4.9.0, altri 5 su 4.8.1. Nessuno skip.
- Relay pubblico locale con firma sintetica, tre segnali in 1,16 / 1,84 / 1,63 ms dal send al flag Python. Chat privata in 515 ms fino alla pipe, incluso il ritardo programmato. Campione limitato.
- ZIP da 9.150.198 byte. Verificati checksum, avvio dal pacchetto autorizzato, rifiuto di un pin alterato, sostituzione a versione invariata e rollback dopo il secondo rename.
- GO per installazione e verifiche non finanziarie in laboratorio compatibile. NO-GO per il rilascio stabile. Nessun test su infrastruttura reale o esecuzione remota di GitHub Actions.
