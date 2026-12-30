# My Trades 0.0.4a10 · Testnet4 DEV

## Contratto e limiti

Confronto statico fra [CLI 0.17.1](https://github.com/MostroP2P/mostro-cli/tree/0665895f0a9806756252bd34a0572416f7c13e61/src) (msg/chat.rs, commands/order/chat.rs, outcome/chat.rs) e [app](https://github.com/MostroP2P/app/tree/3f615074dd584d70805eeb9875302a5e08fd1c3b/rust/src) (api/messages.rs, crypto/chat_keys.rs). Le versioni di mostro-core differiscono (0.17.3 e 0.18.0). Il percorso testo usa derive_chat_keys sulle chiavi del trade via ECDH, K_conv per NIP-44 e destinatario p, K_sign per la firma esterna kind 14 e un evento interno kind 1 firmato con la chiave del trade. La CLI verifica gli eventi e identifica il mittente. Nessuna chiave Bitcoin entra nel protocollo. La compatibilità dal vivo è stata verificata su Testnet4 con Electrum ed Electrum e con Mostro WebApp 2.1.5 nella 0.0.4a2.

Il plugin usa order chat --order UUID in JSON, aggiungendo --message-stdin --yes, senza conferma aggiuntiva. Verifica ordine e controparte, conserva nel vault la cronologia per ordine, deduplica tramite message_id interno e rifiuta conflitti. Testo semplice, massimo 500 caratteri stampabili. Niente allegati. La CLI limita lo storico remoto (7 giorni, 200 messaggi di default). Troncamento o assenza su relay possono lasciare lacune. Un ACK indica accettazione da un relay. Solo la controparte può confermare la lettura. Un invio incerto blocca altri invii per quel trade fino al riscontro del proprio evento. Senza ID verificabile serve diagnosi manuale. Non ripetere alla cieca.

**Privacy** Il plugin passa il testo tramite memoria anonima Linux (memfd) e stdin, senza inserirlo negli argomenti del processo. La CLI applica un limite di 4096 byte UTF-8. La patch Rust è inclusa nel repository. Il polling rivela ai relay IP e tempi di attività. La cache cifrata cresce con lo storico. Bloccare prima di lasciare il PC. Non utilizzare dati personali durante i test.

## Sincronizzazione

Per la [a10](realtime-a10.md) il flusso privato trasporta direttamente la chat verificata. Gli intervalli seguenti descrivono il recupero periodico.

Confronto statico aggiuntivo con MostroP2P/mobile 1.5.0+1184 (f3ad8d2, lib/shared/utils/chat_keys.dart), MostroP2P/protocol (7be5a59, src/chat.md) e mostro-core 0.17.3. Coincidono il kind 14 e i domini delle chiavi di firma e cifratura della chat. Resta necessario il test incrociato reale.

Unlock apre una sessione di 15 minuti senza rinnovo automatico. Sync forza order.sync per recuperare ordini mancanti. Il ciclo privato lo esegue anche ogni dieci giri, legge order.mine e aggiorna con order.info fino a dieci ordini per ciclo. Confronta le chiavi del trade con buyer e seller. Una chat per ciclo, privilegiando la selezione e alternando gli altri ordini. Intervallo normale 30 secondi dopo il completamento, maggiore in caso di errori. Le notifiche locali possono quindi tardare. La frequenza del book è indipendente. Il lock del wallet serializza gli accessi. Lock vault interrompe il polling e scarta risultati tardivi, senza revocare operazioni già inviate.

## Collaudo manuale

1. Seguire [installazione a10](realtime-a10.md) e [precauzioni](trade.md). Usare due profili isolati e lo stesso DEV. Aggiornare lo ZIP a wallet chiuso durante il backup. Verificare identità, ordini, journal e policy. Salvare Settings una volta per attivare la copia delle preferenze pubbliche esterna alla configurazione del plugin. Ripristinare manualmente eventuali valori già persi prima di questo aggiornamento.
2. Con autorizzazione per il test finanziario, creare un SELL fisso da New order. Verificare termini e commissioni prima di confermare. Selezionarlo dal book nell'altro profilo e controllare UUID e importo. Gli intervalli restano consultabili. Verificare anche BUY e due creazioni identiche con conferme distinte.
3. Dopo l'abbinamento scambiare testo in entrambe le direzioni con l'app ufficiale sullo stesso ambiente. Controllare mittente, ora, testo letterale, avviso a chat chiusa, isolamento su un secondo ordine e assenza di duplicati dopo Sync, disconnessione e riapertura. Ripetere con CLI. Verificare blocco dopo 15 minuti anche durante il polling.
4. Seguire [trade](trade.md) con i pulsanti contestuali. Controllare bond, fee, invoice netta, escrow e conferme separate. Verificare la ricezione fiat fuori banda prima del rilascio. Controllare storico e rating. Su trade distinti provare annullamento e disputa. Verificare che le invoice annullate restino nel journal senza attesa di payout. Fermarsi a ogni esito incerto.

I test Python usano risposte simulate, CLI locale e installazione Qt offscreen. I test Rust order_chat_process usano relay locali. Nessuno di questi certifica l'app ufficiale, l'AppImage o il regolamento Lightning dal vivo.
