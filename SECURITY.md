# Security boundaries

Development only. Use an isolated Linux account and disposable Testnet4 wallet.
Electrum plugins have full process privileges. Review the source and verify
the ZIP before authorizing. Verify the ZIP digest independently. Protect the local DEV policy and all profile files. An attacker with account write access can replace
trusted configuration. A subprocess is not a sandbox.

The 0.0.2 reader allows version, schema and pending orders. 0.0.3a1
adds the explicit command builders and schema pins in protocol.py. The verified
descriptor is executed with a minimal environment and no shell. The shared
output cap is 2 MiB per command, with 25 seconds for public reads and 45
seconds per private call. Invoices and outgoing chat bodies use anonymous stdin. Public trade and peer keys enter the child environment. Never send credentials. Relay operators can see
IP addresses. Only fixed diagnostics appear in the plugin.

Read docs/trade.md before using private actions. The encrypted archive does
not protect against compromise of the running account, process memory,
hibernation, crash dumps or rollback of the entire profile. Use an isolated
lab account and encrypted storage. The public payment journal contains amounts,
order IDs and hashes. Never delete it to retry a payment. The plugin has no
means to revoke a submitted HTLC. Electrum remains responsible for settlement.

Electrum and its selected chain must agree. Public nodes must sign compatible network and Lightning metadata. The historical Testnet4 DEV profile requires its pinned local policy. Nostr
does not authenticate a Bitcoin network. Never trust a relay to establish
the chain, completeness, price, payment terms or freshness of an order.
The tb invoice prefix is shared with other test chains. Check the DEV peer and network independently.

Report security issues privately to maintainers without wallet data, private
keys, invoices, secrets or logs containing identifying information.
