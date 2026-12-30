## 0.0.4b3 · Manual test candidate

- Publish scoped chat independently during order synchronization and merge encrypted conversation updates.
- Select the Electrum network, verify signed node terms and isolate new wallet profiles by network and node.
- Add relay checks, npub conversion and sanitized invoice diagnostics. See [upgrade notes](docs/beta-b3.md).

## 0.0.4b1 · Testnet4

- Wake Qt immediately on private frames and completed work. Let Send interrupt an optional chat read.
- Show verified local orders before the full recovery pass after unlock.
- Keep one cancellable, order-bound confirmation for escrow, bond, fiat and release.
- Add localized sync status and aggregate timings. Reuse the a11 embedded binary and vault format.

## 0.0.4a7

- Decouple chat composition from background verification.
- Preserve per-order drafts in memory until vault lock.
- Preserve payment requests during chat operations.
- Add signed percentage premium for fixed fiat orders.
- Add DEV plugin update helper with native Electrum authorization.

## 0.0.4a6

- Prioritize chat loading on selection.
- Allow composing while chat initializes.
- Queue rating review during background reads.
- Preserve peer verification and financial safeguards.

## 0.0.4a5

- Keep navigation available during background reads.
- Queue manual sync requests.
- Immediate visual unread counter update.
- Preserve financial action safeguards.

## 0.0.4a4

- Independent chat polling.
- Priority message queue during background refresh.
- Reduced unnecessary UI redraws.
- Faster Qt result processing.
- Financial confirmation safeguards preserved.

# Changelog

## 0.0.4a3

- Send private messages without a redundant confirmation dialog.
- Send messages with Enter or the Send button.
- Pass outgoing chat text through anonymous memory and stdin.
- Improve chat readability.
- Use adaptive polling during active conversations.
- Preserve financial confirmations and strict order validation.

## 0.0.4a2 - 2026-12-28

### Fixed

- Isolate failed personal order lookups during synchronization.
- Fall back to individual order queries when a batch fails.
- Preserve verified orders and disable actions on unverified snapshots.
- Apply batch updates atomically.
- Add regression coverage for backend warnings.

## 0.0.4a1

- Add encrypted per-order text history, unread indicators and bounded CLI chat polling.
- Split active and historical trades, guide verified actions and prefill fixed book terms.
- Reconcile terminal states and cancelled payout labels while retaining the payment journal.
- Separate explicitly confirmed new orders from retries. Keep uncertain writes blocked.
- Preserve public settings on save across upgrades and check the installed ZIP on both Electrum versions.

## 0.0.3a5 - 2026-12-28

- Fix escrow and bond invoice selection from complementary messages.
- Reject conflicting payment requests.
- Prevent reuse of older payment payloads.
- Add six regression tests.
- Retain legacy invoice recovery and vault session improvements.


## 0.0.3a4

- Decouple legacy invoice reconciliation from remote order availability.
- Verify historical payout amount against authenticated trade evidence.
- Preserve strict remote validation for new invoices.
- Add regression coverage for unavailable remote orders.

## 0.0.3a3

- Improve backend JSON diagnostics without relaxing validation.
- Support verified legacy invoice recovery for canceled orders.
- Make legacy recovery repeatable after interrupted persistence.
- Persist the CLI database during successful reconciliation.
- Unlock trading UI after verified reconciliation.
- Add per-wallet in-memory vault sessions.
- Add manual vault locking and a 15-minute idle timeout.
- Preserve explicit financial confirmations.
- Add recovery and session regression tests.

## 0.0.3a2

Check the daemon fee, net AddInvoice amount, BOLT11 lifetime and CLTV before
submission. Show sanitized CLI refusals, preserve failed invoice hashes and
reconcile a legacy lock only with matching remote and local evidence.
See [upgrade steps](docs/trade.md) and [source analysis](docs/verification.md).

## 0.0.3a1

Testnet4 lab alpha. Adds per-wallet encrypted CLI stores, explicit Mostro JSON
actions, payment reservations, BOLT11 checks, HTLC monitoring and payout checks.
Live trade and Rocky AppImage validation remain outstanding.

## 0.0.2

Native Mostro tab per Testnet4 wallet window, Market Price, persistent settings, 30-second default refresh and bounded backend diagnostics.

## 0.0.1-dev

- Support Electrum 4.8.1 and 4.9.0 via the same ZIP (manifest 0.0.1a2), with DEV defaults and Rocky 9 setup.
- Added external Electrum Qt plugin for a pinned Testnet4 lab.
- Added read-only Mostro CLI adapter, order filters and refresh controls.
- Added offline integration tests and reproducible Linux ZIP packaging.
