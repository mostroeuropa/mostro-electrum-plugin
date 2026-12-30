# Mostro Electrum 0.0.4b3 · Note di collaudo

Build locale da b2 60afa91 per Linux x86-64, Electrum Qt 4.8.1 e 4.9.0. Richiede memfd con seal, /dev/shm su tmpfs, swap disattivata e AES-GCM. Il test iniziale va svolto su Testnet4 con wallet dedicati. Beta pubblica sperimentale. I trade Mainnet non sono ancora collaudati.

## Novità

- La chat invia con un worker separato e riceve tramite il flusso privato anche dopo Success. Il backend controlla UUID, chiave del tentativo e controparte prima della pubblicazione. Lo storico viene aggiornato separatamente. Una conferma del relay non prova che il destinatario abbia letto il messaggio.
- Solo il worker degli ordini aggiorna SQLite. Il vault unisce le variazioni della chat al salvataggio del sync. Il journal degli invii incerti impedisce il reinvio automatico. Se la consegna resta incerta, verificare lo storico e non ripetere l'invio.
- Il plugin usa la rete di Electrum. In Settings inserire una chiave verificata npub o hex. Aggiungere e togliere relay modificando la lista separata da virgole, fino a otto URL wss distinti. Restore default relays sostituisce la lista nel modulo. Check each relay richiede informazioni firmate del nodo su ciascun relay. Un risultato negativo può indicare anche metadati assenti o incompatibili.
- Per i nodi pubblici occorrono protocollo 2, rete lnd_networks esplicita, chiave LND, fee, limiti e finestra invoice. Una rete generica testnet non identifica Testnet4. Il limite CLTV pubblicato nei metadata firmati ha precedenza. Se assente, il limite è sconosciuto e il plugin utilizza l'invoice nativa Electrum, che il daemon potrebbe rifiutare. La gestione CLTV è automatica e non richiede configurazione utente. Electrum genera normalmente invoice con CLTV 147. Non vengono ridotte le protezioni native del wallet. Il preset storico DEV conserva la policy locale.
- Advanced conserva l'ultimo errore operativo nella sessione. Il file .diagnostics accanto al vault conserva timestamp e fasi della richiesta invoice. Se resta Prepared, confrontare review, prepared, validated, publishing e acknowledged con eventuali errori prima di riconciliare. Non cancellare journal o richieste Electrum. I dati precedenti alla b3 non permettono di attribuire una causa certa al caso da 8 EUR.

## Procedura riservata agli sviluppatori: aggiornamento Buyer e Seller Testnet4

1. Chiudere entrambe le istanze dopo aver verificato che non ci siano azioni in corso. Fare un backup separato e protetto di ciascun profilo completo, inclusi wallet, configurazione, plugin, policy, vault e file .payments. Conservare percorsi e nomi originali. Non scambiare i due profili.
2. Verificare lo SHA256 dello ZIP con un digest indipendente. Per ciascun profilo sostituire solo il plugin b2 con lo ZIP b3 tramite il gestore plugin di Electrum, eliminando eventuali copie duplicate del plugin. Autorizzare tramite Electrum.
3. Per il preset DEV verificare il digest del backend con `unzip -p mostro-electrum-0.0.4b3.zip mostro/bin/linux-x86_64/mostro-cli | sha256sum`. Nella copia di mostro-testnet4.json di ciascun profilo aggiornare manualmente solo sha256 al digest del backend verificato. Mantenere permessi privati, rete, chiave, relay, fee e limiti. Nessuna modifica automatica alla policy.
4. Avviare separatamente Buyer e Seller con --testnet4. Verificare rete e nodo prima dello sblocco. Scegliere Unlock con la passphrase esistente. Se manca l'identità fermarsi, senza crearne una nuova. Controllare identità, storico, chat dopo Success e riconciliazioni. Il percorso DEV originale e il nome autenticato del vault sono invariati.
5. Con entrambi i profili verificati, misurare da Send alla comparsa sull'altro schermo mentre è in corso Sync. Ripetere nei due sensi, anche dopo Success, verificando duplicati, disconnessione e bozze. Per tornare alla b2 prima di nuove operazioni ripristinare plugin e policy precedenti a Electrum chiuso. Dopo nuove operazioni conservare lo stato più recente e riconciliare prima di qualsiasi ripristino.

## Limiti

La chiave ufficiale MostroEuropa è inclusa come default Mainnet per i nuovi profili. Non utilizzare chiavi dedotte dal nome del nodo. BUY e SELL sono stati collaudati su Testnet4. Restano da verificare i trade Mainnet e il recupero completo delle invoice rifiutate. Aggiornamenti manuali. Aggiornamento automatico previsto in una versione futura.
