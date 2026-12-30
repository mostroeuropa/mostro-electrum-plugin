Per la UI 0.0.4a9 vedi [My Trades](chat.md). I nomi CLI sotto identificano anche le operazioni avanzate e le procedure di recupero precedenti.

# Collaudo Mostro DEV su Testnet4

**NO-GO per l’invio se il limite CLTV DEV è ignoto o inferiore a 147.**
La verifica locale e la riconciliazione senza invio restano disponibili.
Il trade completo con questa build deve ancora essere collaudato.

## Aggiornamento da 0.0.3a1 e recupero

1. Chiudi Electrum normalmente. Salva la coppia vault e payments di ogni
   profilo come indicato in fondo. Segui [Rocky 9](rocky9.md) per sostituire
   solo lo ZIP su Buyer e Seller. Riusa gli stessi wallet, percorsi e
   passphrase. Non eseguire identity.init. Controlla entrambe le npub.
2. Verifica con l’operatore la configurazione **effettiva** del daemon.
   Nella policy locale mostro-testnet4.json sono supportati tre campi
   numerici aggiuntivi. I default sono `"fee": 0.0`,
   `"invoice_expiration_window": 3600` e `"max_final_cltv_expiry_delta": 144`.
   Riporta solo i valori verificati. La fee è la frazione totale (0.01 per
   1%). Modificare la policy non cambia il daemon. Con il limite standard
   144 Electrum richiede 147 e il plugin impedisce l’invio.
3. Nel Buyer, My Trades, inserisci `da617cf0-f268-4909-a7bd-85ea45bfc18e`.
   Leggi order.info e message.list. Serve waiting-buyer-invoice e un
   CantDo invalid_invoice con request_id `10841647070096973805`.
   Se ordine e prove non coincidono o l’ordine è scaduto fermati.
4. Seleziona order.add-invoice, inserisci il solo request_id del punto 3
   nel campo accanto al comando e premi Review. Il primo passaggio con
   blocco 0.0.3a1 deve proporre **Reconcile** per il vecchio hash
   `4807adda2ecaa81aff5364d0270a8e7301c35b43d4689ece8a58b2edd92da1df`.
   Conferma solo se corrisponde. Verifica Rejected. Questo passaggio
   conserva la richiesta Electrum e non pubblica invoice.
5. Solo con limite DEV verificato e compatibile, svuota il campo e premi
   di nuovo Review. Controlla 22.115 sats netti, fee zero e 7.200 secondi
   prima di confermare. Se la passphrase è errata ripeti Review.
   Dopo l’accettazione il Seller aggiorna message.list. Non ripetere
   un pagamento o una pubblicazione incerta.
6. Il recupero legacy richiede un messaggio univoco dello stesso ordine e
   trade, entro 60 secondi dalla richiesta Electrum, nelle ultime 24 ore.
   Il vecchio vault non registrava il request_id. Il riscontro sul log
   dell’operatore è essenziale. Senza prova il blocco rimane. Non cancellare
   lock, journal o vault e non ripristinare una copia precedente per ritentare.

## Verifiche senza pagamenti

1. Segui [Rocky 9](rocky9.md) sui due profili originali. Verifica SHA256,
   policy e binario separatamente. Usa AppImage 4.8.1, Testnet4 e due wallet
   standard di laboratorio. Conserva lo ZIP precedente. Per la sola lettura
   usa 0.0.2. Per i punti successivi usa 0.0.3a5.
2. Controlla una sola scheda Mostro per finestra. Salva il percorso CLI in
   Settings. Prova Refresh, filtri, timer, disabilitazione e riabilitazione.
   Riavvia con gli stessi parametri e verifica profilo, impostazioni e book.
3. Per ogni identità serve /dev/shm su tmpfs, nessuna swap attiva, scrypt
   e AES-GCM disponibili nell’AppImage. Controlla con findmnt /dev/shm e
   swapon --show. Se manca un requisito fermati. In My Trades scegli
   identity.init → Review una sola volta, usa una passphrase lunga e unica,
   diversa da quella Electrum. Annota la npub. Riavvia e usa identity.show.
   Le npub devono essere diverse tra wallet e stabili al riavvio.
4. Verifica il tunnel manuale e i canali OPEN e attivi verso la chiave LND
   DEV indicata in lightning.py. Confronta inbound e outbound con Channels.
   Non confondere capacità nominale di 200.000 sats e liquidità disponibile.
   Fermati se gli importi sono insufficienti o il peer è diverso.

## Sequenza successiva al via libera

5. Con autorizzazione dell’operatore prepara inbound sul Buyer inviando a un
   ricevente Testnet4 controllato con capacità di ricezione. Non dare per
   scontato che il Seller abbia inbound. Inizia con pochi sats, verifica
   accredito e fee, poi crea margine per il payout. Prova il ritorno di
   pochi sats verso Buyer. Registra i saldi iniziali dopo queste prove.
6. Seller seleziona order.new, sell, EUR, 10 e Cash. Verifica prezzo di
   mercato e conferma. La simulazione non comporta denaro reale. Copia UUID.
   Se è richiesto un bond prima della pubblicazione segui il punto 8 subito.
7. Buyer aggiorna il book e fa doppio clic sul SELL corretto. Controlla UUID,
   termini e importo e conferma order.take-sell. Per il percorso inverso
   Buyer pubblica buy e Seller usa order.take-buy. Sono supportati importi
   fiat fissi. Non riutilizzare un ordine dopo un errore.
8. In entrambe le finestre usa order.mine per i dati locali, order.sync
   per gli ordini mancanti, order.info e message.list con UUID per lo stato.
   Segui il next_step effettivo. Le richieste di pagamento visualizzate
   scadono nella UI dopo 60 secondi. Rileggi i messaggi prima di pagare.
   Per pay_bond_invoice verifica i sats ricavati dalla BOLT11,
   scegli Pay Bond e controlla destinatario, hash e fee massima.
9. Per pay_hold_invoice il Seller usa Pay Escrow allo stesso modo, con hash
   distinto dal bond. Attendi HTLC pending o IN_FLIGHT. Nessun secondo
   pagamento. Una hold può restare aperta fino alla release.
10. Quando richiesto, Buyer sceglie order.add-invoice, verifica il netto
    calcolato e conferma la creazione e l’invio.
    bond.add-invoice riguarda solo un eventuale payout del bond. Segui la
    sequenza del daemon se richiede prima l’invoice Buyer.
11. Verifica lo stato attivo su entrambi. Usa order.chat con campo vuoto
    per leggere o testo di prova per inviare. Il testo è visibile negli
    argomenti locali della CLI. Simula il fiat e conferma order.fiat-sent.
12. Seller verifica la conferma simulata e lo stato, poi conferma una sola
    volta order.release. Controlla nel wallet Buyer l’accredito effettivo.
    Confronta hash, sats netti, escrow, bond, commissioni, saldi finali,
    HTLC risolti e stati daemon. Solo a fine trade prova order.rate da 1 a 5.
    In test distinti usa order.cancel per annullamento o consenso cooperativo
    e dispute.open solo in uno scenario concordato con il gestore DEV.

## Riavvio e arresto sicuro

Durante il punto 9 annota UUID, hash e saldi. Chiudi normalmente solo Seller,
riaprilo subito sullo stesso profilo, verifica tunnel, connessione e canali.
Confronta il monitor con Electrum, poi identity.show, order.info e message.list.
Non reinviare il pagamento. Riprendi solo quando stato, importi e hash
coincidono. In caso di timeout, conflitto, stato Uncertain o blocco delle
scritture, conserva i dati e fermati. Un timeout senza prova conclusiva mantiene il blocco. Anche un nuovo ordine con termini identici o
una seconda invoice per lo stesso ruolo può restare bloccata.

## Backup e ripristino

A Electrum chiuso salva su supporto cifrato i file mostro-*.vault e
mostro-*.payments di ogni profilo testnet4, policy e percorso assoluto
originale del wallet. Conserva separatamente la passphrase. Il vault contiene
il database SQLite completo e la cronologia, cifrati con AES-GCM e scrypt.
Il registro pagamenti locale contiene hash, importi e UUID in chiaro con
permessi privati. La CLI apre temporaneamente SQLite in una directory privata
in RAM. Un arresto anomalo può lasciarla fino al riavvio del sistema.
Evita ibernazione e core dump. Non usare seed Electrum o mnemonic isolate.

Per il ripristino usa l’ultima coppia coerente di file, nomi invariati,
stesso wallet e percorso, senza sovrascrivere dati più recenti. Verifica npub,
indice e ordini con la CLI tramite la scheda. Riconcilia con Electrum prima
di qualsiasi azione. Non ripristinare vecchi stati dei canali. Se il wallet
è stato rinominato o spostato, fermati prima di creare una nuova identità.
