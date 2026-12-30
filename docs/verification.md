# Verification and compatibility

## Original public reader

- [Electrum 4.9.0](https://github.com/spesmilo/electrum/tree/4.9.0), commit
  397b390d. Checked plugin.py, zip_importer.py, constants.py, contrib/make_plugin,
  plugins_dialog.py and the NWC Qt integration. Electrum supplies authorization,
  the Settings button and lifecycle callbacks. NWC's wallet access and server
  are unnecessary. The real manifest loader rejected 0.0.1-dev. It accepted
  0.0.1a2 and the single mostro/ ZIP directory.
- [Mostro CLI v0.17.1](https://github.com/MostroP2P/mostro-cli/tree/v0.17.1)
  pins mostro-core 0.17.3. Checked PublicReadConfig, order/list.rs,
  outcome/order.rs, order_list_process.rs and the executable's JSON schema.
  [CLI book](https://github.com/MostroP2P/mostro-cli-book) e6e6ad8 wrapper
  examples informed the subprocess boundary. The executable determines the contract.
- [Mostro Core](https://github.com/MostroP2P/mostro-core) 5a421d1 transport.rs
  maps Nip44Direct to protocol 2. [Mostro](https://github.com/MostroP2P/mostro)
  033a685 util.rs stamps that version on messages. The plugin only reads public
  events. It does not perform a protocol handshake or determine the LND version.
- The CLI book website, joinstr.xyz and plugins.electrum.org returned HTTP 403.
  The [historical Joinstr implementation](https://github.com/vladimirfomene/joinstr)
  6430e0b polls Nostr and uses Bitcoin Core RPC for PSBT coordination.
  Only the separation of polling and wallet operations is relevant here.
  Current Joinstr plugin details could not be verified. No code was copied.

## Dependencies and license scope

GPL-3.0-only plugin. Runtime uses the Python standard library (3.12.14 tested,
PSF), Electrum 4.8.1 and 4.9.0 (MIT), PyQt6 6.9.1 or 6.12.2 (GPL-3.0-only) with Qt 6.9.2 or 6.12.1
and the separate GPL-3.0-only CLI executable. Compatible for this source
distribution. The ZIP includes the plugin and its license only. No wallet,
Qt libraries, Rust dependencies or binary are redistributed. See
tests/requirements.txt for the exact Linux test environment. Rust dependencies
are locked by the referenced CLI commit. Rust 1.101.0 stable used instead of
upstream's 1.97.0 development override (manifest minimum 1.94).

## Evidence boundaries

- tests/fixtures/schema.json is the real JSON schema response reduced to the
  order.list descriptor. Its canonical compact, sorted JSON SHA256 is pinned
  in model.py. Any descriptor change requires manual review.
- tests/fixtures/orders.json is the unmodified CLI response to two synthetic
  signed events served on loopback. test_cli.py regenerates equivalent data
  with ephemeral keys, checks the real version/schema and verifies no publication.
  Only the test calls the low-level runner with plain loopback WS. The production
  path requires WSS and lab policy approval. Invalid variants and executable
  stubs in test_book.py are synthetic.
- test_electrum.py uses real Electrum and Qt offscreen, a temporary data root,
  simulated system public-key lookup, real ZIP authorization and import, a
  fixture-fed dialog, filtering, deactivation and removal. No system plugin
  key is written. A desktop install with the real OS authorization prompt,
  automatic refresh against lab WSS, and Testnet4/LND remain manual checks.

## Rocky 9 compatibility update

[Electrum 4.8.1](https://github.com/spesmilo/electrum/tree/4.8.1) at
1bfee7d1 uses a dict manifest, copies the archive before authorization,
and signs using the filename. 4.9.0 uses PluginMetadata and copies during
authorization. Both managers expose requires_settings and settings_dialog.
The tests drive PluginsDialog.add_plugin_dialog and PluginDialog.do_authorize
with simulated file selection, temporary authorization key and confirmation.
They rescan the installed ZIP to exercise version checks and exercise the
real dialog with a stubbed async read. Only the two endpoints of the manifest
range were tested. The 4.8.1 AppImage recipe uses Python 3.12.13. The isolated
4.8.1 test venv uses its source requirements plus tests/requirements-481.txt.

[Mostro 0.20.5](https://github.com/MostroP2P/mostro/tree/v0.20.5) at eadb2b69
locks mostro-core 0.17.5. Its src/nip33.rs publishes order tags including
network and expires_at. The CLI 0.17.1 order.list projection does not retain
those two fields. The loopback test includes them in synthetic events.
The server's Lightning invoice currency mapping does not recognize the literal
testnet4 (src/lightning/invoice.rs). This plugin never processes invoices.
Live WSS and server versions were not verified. The cloud proxy denied CONNECT
to the DEV host with HTTP 403. No fallback was attempted.

## Native builds

Both pinned Qt source trees use load_wallet, close_wallet and on_close_window.
Tests authorize and discover the actual ZIP and dispatch hooks with simulated
wallet windows. They reload SimpleConfig, not an AppImage process. No claim
about the historical first refresh failure or an Electrum persistence bug.

The alpha uses cryptography AESGCM and hashlib.scrypt. The public fixture is
still the order.list subset. Trading hashes in protocol.py come from the full
CLI 0.17.1 schema at 0665895f, canonical JSON with sorted keys and compact
separators. Every vault call verifies them. The real identity test uses a
temporary store, then simulates network writes and timeouts. BOLT11 tests sign
local invoices. Lightning state and wallet requests are simulated. No DEV traffic.

## 0.0.3a2 — Testnet4 CantDo

[Mostro 0.20.5](https://github.com/MostroP2P/mostro/tree/eadb2b69434c46acd013edac90517ef0a8aeb38c)
calls validate_invoice at src/app/add_invoice.rs:130. In src/util.rs:2483
all invoice validation failures collapse to invalid_invoice. Two checks matter
in [src/lightning/invoice.rs](https://github.com/MostroP2P/mostro/blob/eadb2b69434c46acd013edac90517ef0a8aeb38c/src/lightning/invoice.rs#L176).

* Lines 60–80 check chain, final CLTV and expiry first. Testnet4 invoices
  carry lntb. The literal network name testnet4 is unmapped at lines 14–30,
  so the plugin also enforces Electrum Testnet4. The daemon CLTV ceiling
  defaults to 144 (src/config/types.rs:859). Electrum 4.8.1 generates 144+3
  at electrum/lnworker.py:2695,2735 and lnutil.py:519–523. 4.9.0 does the
  same at lnworker.py:2720,2760. At default settings this alone rejects
  the invoice before the time check. The actual DEV ceiling is unconfirmed.
  Never lower Electrum’s safety delta to bypass it.
* Lines 216–225 require expiry at least daemon time plus 3,600 seconds.
  Version 0.0.3a1 requested exactly 3,600. With BOLT11 timestamp 1798448180
  and validation at 1798448181 only 3,599 remain. The observed Electrum
  request timestamp and log timestamp are proxies for these two times.
  Electrum signs at invoice generation (4.8.1 lnworker.py:2683,2706).
  The log alone cannot identify which check fired. The hotfix requests
  the window plus one hour and verifies at least two minutes of headroom.
  The 300-second hold window is independent.

At src/util.rs:95,2144–2168 the per-side fee is half the total rate times
gross sats rounded to nearest sat, ties up. The signed AddInvoice already
contains the net amount. order.info returns gross via src/app/orders.rs
and mostro-core 0.17.5 order.rs From<Order>. Seller pays gross plus one
fee (src/util.rs:1814,1890). No second fee subtraction is applied. The
observed 22115000 msat matches 22115 sats with fee zero.

[CLI 0.17.1](https://github.com/MostroP2P/mostro-cli/tree/0665895f0a9806756252bd34a0572416f7c13e61)
reads the BOLT11 via stdin. src/outcome/invoice.rs:177 builds
PaymentRequest(None, invoice, None). src/commands/order/invoice.rs:136–161
includes the order UUID and a fresh request ID. src/util/reply.rs checks
correlation. A matched CantDo becomes node_refused with error.reason,
published/rejected/not_attempted (invoice.rs:199). The 0.0.3a1 backend
discarded that JSON on exit 1 and left the pending reservation. No evidence
of a serialization defect. The hotfix allowlists codes and reasons, ignores
free text, and keeps uncertain writes locked. order.info alone cannot prove
a rejection. Legacy recovery requires the operator log ID and matching
authenticated message, trade key, amount, timestamp and unpaid wallet request.

## 0.0.4a9

The patched discovery fixture in the Rust diff comes from
`target/debug/mostro-cli schema` on 0665895f0a9806756252bd34a0572416f7c13e61.
SHA-256 of docs/schemas/discovery-v1.json is
`f710af7b6d2eee8da12b3e662b781b30a28596f8f3b401daba050fbd2024b8e7`.
The two additional read commands are node.info and node.watch. Embedded
notifications use a dedicated subprocess environment. Standard command JSON
and the Python order.list fixture remain unchanged. The full Rust suite checks
the discovery document, command inventory and transport call boundaries.
See [a9 validation](realtime-a9.md) for what the simulations measure.
