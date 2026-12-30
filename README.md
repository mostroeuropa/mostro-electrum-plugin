# Mostro for Electrum 0.0.4b3 — Public Beta

Non-custodial Bitcoin P2P trading directly inside Electrum.

## Features

- Native Lightning wallet integration.
- BUY and SELL orders.
- Real-time private trade chat.
- Embedded Rust backend.
- Mainnet and Testnet4 support.
- MostroEuropa as the default Mainnet node.
- Support for other compatible Mostro nodes.
- Automatic CLTV handling.

## Download

[Download the latest public beta](https://github.com/mostroeuropa/mostro-electrum-plugin/releases)

## Requirements

- Linux x86-64.
- Electrum Qt 4.8.1 or 4.9.0.
- memfd sealing support and /dev/shm on tmpfs.
- Swap disabled while using the plugin.
- Sufficient Lightning liquidity.

## Installation

1. Download the ZIP and its SHA256 checksum.
2. Verify the package against a trusted checksum.
3. In Electrum, open Tools → Plugins → Add.
4. Select the ZIP and complete plugin authorization.
5. Open Mostro settings and verify the wallet network.
6. Use MostroEuropa or enter another verified node npub.
7. Check the relays and save the settings.
8. Use a separate vault passphrase.

## Node compatibility

MostroEuropa is preconfigured for new Mainnet profiles.
Other compatible Mostro protocol 2 nodes can be selected.
The plugin requires signed network and Lightning metadata.
CLTV handling is automatic. No manual CLTV configuration is required.
Some nodes may reject native Electrum invoices.

## Beta limitations

BUY and SELL have been successfully tested on Testnet4.
Automated tests and CI passed.
Live Mainnet trades and invoice rejection recovery
have not yet been fully validated.

Start with disposable Testnet4 wallets.
Review every financial action before confirming.
Never delete payment journals to bypass recovery checks.

## Updates

Installation and updates are currently manual.
An integrated automatic update mechanism is planned
for a future release.

## Documentation

- [Beta notes and developer upgrade procedure](docs/beta-b3.md)
- [Security](SECURITY.md)
- [Community](https://mostroeuropa.github.io/)

## Development

Python 3.12 on Linux x86-64 with Git, make, a C/C++ compiler, Qt runtime libraries (including libegl1, libgl1 and libxkbcommon0 on Ubuntu) and rustup stable.
From the repository root, with an empty private development directory outside it:

```sh
export MOSTRO_DEV="$HOME/.local/share/mostro-electrum-dev"
scripts/setup-linux.sh
scripts/link-linux-234.sh
scripts/check.sh
```

The scripts use pinned checkouts, a venv and a local libsecp256k1 build.
The check runs Ruff, Bandit (medium and above), unit and offline integration
tests, packaging and checksum verification. After building the backend, for only the standard-library tests,
run `python3 -m unittest discover -s tests` without TEST_ELECTRUM or MOSTRO_CLI.
The integration tests then skip. See [verification](docs/verification.md)
and [security](SECURITY.md). GPL-3.0-only.
