# Mostro DEV su Rocky Linux 9 x86-64

Usa l'AppImage Electrum **4.8.1** già verificata e funzionante con Testnet4.
Sul PC di prova la 4.9.0 richiede GLIBC_2.35, superiore alla glibc 2.34 di
Rocky 9. Non sostituire la glibc di sistema. Lo stesso ZIP supporta la 4.9.0
su sistemi compatibili. I test automatici usano Electrum da sorgente e Qt
offscreen. L'esecuzione dell'AppImage su Rocky resta un collaudo locale.

Per la [beta 0.0.4b1](beta-b1.md) segui la procedura dedicata. Le istruzioni
seguenti per la 0.0.2 riguardano soltanto il book in lettura.
Imposta ROOT separatamente a ~/.electrum-mostro-buyer e ~/.electrum-mostro-seller
al posto del profilo di esempio. Conserva la policy esistente se valida.

## 1. Identità DEV e verifica del pacchetto

Parametri forniti per il laboratorio dedicato, da confermare con il gestore
prima della prima lettura. Nessun accesso RPC a Bitcoin Core o LND.

- Mostro DEV 0.20.5, Protocol 2, Bitcoin Core 32.1.0 Testnet4, LND 0.22.0-beta
- Relay esclusivo `wss://relay-dev.shadowbip.com`
- npub `npub1knc4x47esf0czt892eztua84nmccy7w4hnytlcwcngzhdpjumnnqayj455`
- hex `b4f15357d9825f812ce55644be74f59ef18279d5bcc8bfe1d89a0576865cdce6`

Estrai l'artefatto di GitHub Actions in una cartella privata. Apri Bash in
quella cartella. Lascia chiuso lo ZIP interno. Verifica il digest anche con
quello della PR ottenuto separatamente. Fermati se una verifica fallisce.

```bash
getconf GNU_LIBC_VERSION
sha256sum -c mostro-electrum-0.0.2.zip.sha256
sha256sum mostro-electrum-0.0.2.zip
```

## 2. Mostro CLI locale

Se hai già un binario attendibile 0.17.1 compilato per Rocky 9, usa il suo
percorso assoluto come BIN nella sezione successiva. Altrimenti installa
Git, make, GCC, pkg-config e gli header OpenSSL con DNF se mancanti.
È necessario rustup da fonte verificata con toolchain stable (Rust >=1.94).
Compila come utente normale sulla macchina di collaudo per usare la sua glibc.
Verifica indipendentemente il commit upstream prima della compilazione.

```bash
sudo dnf install git make gcc gcc-c++ pkgconf-pkg-config openssl-devel
(
  set -eu
  mkdir -p "$HOME/src"
  cd "$HOME/src"
  git clone --depth 1 -b v0.17.1 https://github.com/MostroP2P/mostro-cli.git mostro-cli-dev
  cd mostro-cli-dev
  test "$(git rev-parse HEAD)" = 0665895f0a9806756252bd34a0572416f7c13e61
  CARGO_PROFILE_DEV_DEBUG=0 cargo +stable build --locked -j2
  chmod 755 target/debug/mostro-cli
)
```

## 3. Configurazione isolata

Dalla cartella dell'artefatto, con Electrum chiuso, esegui il blocco in Bash.
Il binario deve chiamarsi mostro-cli e avere percorso e directory protetti.
Controlla i valori nella configurazione prima di procedere. Il blocco rifiuta
di sovrascrivere una policy esistente. Se ne esiste già una, confrontala e
conservala prima di aggiornarla. Il digest locale rileva modifiche successive,
non autentica l'origine di un eseguibile sconosciuto.

```bash
BIN="$HOME/src/mostro-cli-dev/target/debug/mostro-cli"
ROOT="$HOME/.electrum-mostro-dev"
(
  set -eu
  umask 077
  test "$("$BIN" --version)" = 'mostro-cli 0.17.1'
  "$BIN" --output json schema >/dev/null
  hash=$(sha256sum "$BIN" | cut -d ' ' -f1)
  mkdir -p "$ROOT/testnet4"
  set -C
  sed "s/@CLI_SHA256@/$hash/" mostro-testnet4.json.in > "$ROOT/testnet4/mostro-testnet4.json"
  cat "$ROOT/testnet4/mostro-testnet4.json"
  printf 'Mostro CLI path: %s\n' "$BIN"
)
```

## 4. Avvio e prova in sola lettura

Sostituisci il percorso dell'AppImage se diverso. Nella stessa shell avvia:

```bash
"$HOME/Downloads/electrum-4.8.1-x86_64.AppImage" --testnet4 -D "$ROOT"
```

1. Controlla Testnet4 e usa soltanto un wallet di prova. Se stai aggiornando
   un profilo esistente, disinstalla il vecchio ZIP e riavvia prima di aggiungere
   il nuovo. La 4.8.1 rifiuta un file con lo stesso nome.
2. **Tools → Plugins → Add**. Se richiesto, configura la password dei plugin
   e la chiave pubblica di sistema tramite la procedura ufficiale Electrum
   (`/etc/electrum/plugins_key`). Non sovrascrivere una chiave esistente.
   Ripeti Add, scegli `mostro-electrum-0.0.2.zip`, autorizza la versione
   interna 0.0.2 e abilitala.
3. **Mostro → Settings**. Incolla il percorso BIN stampato sopra.
   Verifica la chiave hex e il relay precompilati. Il timer predefinito è 30 secondi. Zero lo disattiva.
   Usa **Save and refresh**. La CLI legge solo gli ordini pubblici pending.
   Zero ordini con data aggiornata indica lettura riuscita e lista vuota.
   Un errore di connessione non equivale a una lista vuota.
4. Confronta gli ordini con quelli noti in DEV. Prova i filtri e un intervallo
   di 30 secondi, poi chiudi e riavvia con gli stessi parametri. Verifica
   persistenza, disattivazione e rimozione da Tools → Plugins.
5. In caso di errore verifica ora, DNS, certificati e accesso WSS alla porta
   443 del solo relay DEV. Non disattivare TLS e non usare relay alternativi.
   La CLI viene avviata con ambiente minimo e non eredita proxy o credenziali.

L'identità Nostr non certifica la blockchain sottostante. La versione 0.0.2 consente solo letture. Nessuna verifica live del
laboratorio è implicita nei test automatici.

Ripeti separatamente per Buyer e Seller con i rispettivi profili originali.
Prima di aggiornare conserva ZIP e checksum precedenti, policy e configurazione
a Electrum chiuso. Per il rollback rimuovi solo il plugin tramite Plugins,
riavvia e autorizza lo ZIP precedente verificato. Non ripristinare vecchi
file wallet o stati di canale. Non cancellare directory dei profili.
