# Rapporto 0.0.4b3

Base 60afa91, Linux x86-64, Python 3.12, Rust 1.97.0, mostro-cli 0.17.1 con patch locale. Build con dipendenze Cargo bloccate e collegamento tramite lo script per GLIBC 2.34 usando il toolchain 1.97.0. Verificato il requisito dei simboli ELF. Nessun avvio su Rocky 9 fisico.

| Prova | Risultato |
|---|---|
| Python con Electrum 4.9.0 | 128 superati |
| Integrazione Electrum 4.8.1 | 7 superati |
| Rust | 1.192 superati più un test mirato aggiunto separatamente |
| Ruff, formattazione, Bandit livello medio e superiore | Superati |
| ZIP, integrità backend, avvio plugin Qt offscreen, aggiornamento e rollback su profili temporanei | Superati |
| Invio simulato con order.info bloccato | 41,3 ms nell'ultimo run, 96,3 e 129,8 ms nei precedenti |
| Rust con relay loopback, tre tentativi con scope errato, invio corretto e rilettura | 68,9 ms in un run |
| Latenza reale tra due utenti durante sync | Non misurata |

La suite include cambio peer, nodo e tentativo, concorrenza, blocco e scadenza, duplicati e incertezza, chat dopo Success, separazione dei percorsi, invoice sintetiche sulle due reti, validazione npub e relay, BUY, SELL, escrow, bond e release. Le prove usano fixture, wallet temporanei o relay locali. Nessun pagamento reale. Il test di migrazione verifica il percorso storico e l'aggiornamento simulato. Non sono disponibili i due profili reali.

Esame di 34 commit fino alla b2, sorgenti e 24 elementi ZIP. Nessun token GitHub, chiave privata PEM, nsec o WIF nei formati cercati. La corrispondenza password è una credenziale effimera di test in test_hotfix.py. Due indirizzi degli autori fuori da GitHub noreply sono presenti nei metadati storici. Non è stato riscritto lo storico. Il controllo a pattern non esclude ogni possibile dato privato.

Il via libera pubblico rimane sospeso fino a verifica della chiave ufficiale, riesame privacy e collaudo con i due profili. Vedere beta-b3.md per aggiornamento e vincoli di rete.
