# Testnet4 laboratory checklist
For the configured Mostro DEV instance follow [Rocky Linux 9](rocky9.md). The standalone CLI remains 0.17.1. Use the supplied public DEV identity and the locally verified executable digest.

## Backend

Obtain Git, a C toolchain and rustup from trusted sources. Verify the release
and commit independently with the upstream maintainer. The tested build was
Rust stable 1.101.0 with Cargo.lock, outside any wallet directory.

```sh
set -eu
git clone --depth 1 --branch v0.17.1 https://github.com/MostroP2P/mostro-cli.git
cd mostro-cli
test "$(git rev-parse HEAD)" = 0665895f0a9806756252bd34a0572416f7c13e61
CARGO_PROFILE_DEV_DEBUG=0 cargo +stable build --locked -j4
bin="$PWD/target/debug/mostro-cli"
"$bin" --version
"$bin" --output json schema > /dev/null
sha256sum "$bin"
```

Expect mostro-cli 0.17.1. Keep the binary and its parent directories under
trusted ownership. If using a prebuilt release instead, verify the publisher's
signature and checksum independently before executing anything. Never paste
a secret, wallet seed or private key into the dialog or configuration.

## Configure

Obtain explicit confirmation from the lab operator that the instance runs
Testnet4, Mostro Protocol 2 and the intended LND 0.22 lab. Verify its **public**
key and relay list out of band. Stop if any binding is unknown. Public order
events and CLI 0.17.1 do not attest the underlying Bitcoin chain. NIP-44
transport configuration alone cannot establish it. There is no fallback node.

Create `mostro-testnet4.json` with mode 0600 inside the Testnet4 data directory
(`~/.electrum/testnet4/` by default, or the Testnet4 directory under the chosen
data root). Replace every placeholder. The example deliberately cannot run.

```json
{
  "network": "testnet4",
  "pubkey": "<64 lowercase hex characters>",
  "relays": "wss://lab.example.invalid",
  "sha256": "<64 lowercase hex characters of verified local mostro-cli>"
}
```

Enter the same pubkey and identical ordered relay string in Settings. Use
1–8 distinct lowercase WSS hosts with optional port and simple path, no spaces,
credentials, query parameters or tokens. The plugin checks this policy on each
refresh. Use only a dedicated lab instance. Never point it at production.

## Manual acceptance

- Verify the expected network in Electrum and operator confirmation before any read.
- With a valid policy, compare pending orders, IDs, limits, payment method,
  sats, creation time and premium with the operator's known book. Check currency,
  side, fiat amount (inclusive) and payment substring filters.
- Refresh after the operator removes or expires an order. Confirm it disappears
  when the relay snapshot no longer reports it as pending. A seven-day limited
  snapshot can omit data. No definitive expiry time is exposed.
- Test a 30-second interval and last update time. Disconnect the laboratory
  relay, confirm an error and empty display, then reconnect and retry.
- Verify wrong policy, unknown executable and non-Testnet4 network block reads.
  Close, disable, re-enable and remove the plugin. Never create or take an order.
- Record versions and results without secrets. Actual lab and LND validation
  remain pending. Do not proceed if endpoint provenance cannot be established.
