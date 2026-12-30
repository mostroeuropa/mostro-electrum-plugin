# Mostro for Electrum 0.0.4b3

Local candidate for manual testing on Linux x86-64. Start with disposable Testnet4 wallets. Mainnet support has only been checked offline. No verified MostroEuropa default key is bundled.

[Release notes and two-profile upgrade procedure](docs/beta-b3.md) · [Security](SECURITY.md)

Verify the ZIP against a trusted independent checksum. In Electrum Qt 4.8.1 or 4.9.0 use **Tools → Plugins → Add**, select the ZIP and complete Electrum authorization. Confirm the network in Mostro settings, enter a verified npub or hex key, check the relays and save. Public nodes require signed compatible network and Lightning metadata. Existing DEV profiles retain their local policy. Use a separate vault passphrase. Review every financial action before confirming.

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
