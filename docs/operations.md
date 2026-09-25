# Server operations

Read this before deploying, restarting, diagnosing, or rolling back a live bot.

## Production access

The SUSDC production bot runs on the RUVDS host below. There is no repository
SSH alias; connect with the workstation key directly:

```bash
ssh -i /Users/cvv/.ssh/id_ed25519 \
  -o BatchMode=yes -o ConnectTimeout=20 \
  root@176.119.157.58
```

The private key is workstation state, not repository content. Never print,
copy, or commit it. An SSH timeout does not prove that the bot is down; retry
the connection once with a bounded timeout before reporting the host as
unreachable.

The live service is a standalone Docker container, not a Compose service:

- container: `arbitrage-susdc`;
- persistent host directory: `/var/lib/arbitrage/susdc`;
- container mount: `/shared` (read-write).

Discover the current image and any rollback containers instead of relying on a
remembered tag. Start diagnosis with bounded, read-only checks:

```bash
date -Is
docker inspect \
  --format='status={{.State.Status}} started={{.State.StartedAt}} restarts={{.RestartCount}} image={{.Config.Image}}' \
  arbitrage-susdc
docker ps -a --filter name=arbitrage-susdc \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'
docker logs --since 30m arbitrage-susdc 2>&1 | tail -n 200
if test -s /var/lib/arbitrage/susdc/pending_action.json; then
  echo action_state=NONEMPTY
else
  echo action_state=empty
fi
```

Always bound log reads with `--since` and a final `tail`; never dump the full
log. Do not print or export the container's full environment: it contains the
wallet private key, Binance credentials, and authenticated RPC URLs. A running
container alone is not proof of health; also check recent loop activity,
restart count, unresolved action state, and trade or recovery errors.

Read-only inspection is the default. Do not stop, restart, replace, or remove a
container; edit `/var/lib/arbitrage/susdc`; resolve action state; or submit a
transaction or order unless the task explicitly authorizes that action. For
lifecycle work, continue with [Preflight](#preflight) and
[Stop, restart, and rollback](#stop-restart-and-rollback). Do not use
`docker restart` as a diagnostic shortcut: first reconcile any pending or
in-flight action.

## Safety model

The process has no interactive confirmation between an accepted plan and live
actions. With action execution enabled it may:

- sign and broadcast EVM transactions;
- place one- or two-leg Binance market orders;
- withdraw assets from Binance to the configured wallet;
- transfer wallet assets to the configured Binance deposit address;
- reconcile wallet capital toward a hot-reloaded external target.

Every tracked pair currently has `enable_action_execution=true`. Treat image
build, configuration selection, policy mounts, and process start as
capital-moving deployment steps.

SUSDC can now select either direct `SUSDC` or `SUSDT -> USDCUSDT`. The planning
log records `selected_route`, both modeled PnLs, the refreshed
`route_increment_usd`, and planning time. A routed trade requires at least USD
0.05 more expected output than the direct alternative. The second order spends
only the confirmed first-fill USDT after any USDT-charged fee and never adds an
older USDT balance. If that order is incomplete or its result is unknown, stop
and reconcile the residual USDT and durable action state; there is no automatic
USDT dust sweeper in this release.

Normal conversion rounding can also leave USDT inventory. The route result
and logs report it separately; after-cost PnL includes its accrued value at
the actual conversion VWAP and counts each fee once. It is not yet USDC cash.

`enable_action_execution=false` disables only the planned vault
`deposit -> withdraw -> sell` entry. Capital sync, orphan cleanup, gas top-up,
wrapped-native synchronization, LP unwind, spot hedge, and reserve recovery
run outside that gate and may still move capital. The production constructor
also performs an initial reset before signal handlers and the main loop start.

## Deployment assumptions

The Dockerfile is a Python 3.11 slim process running `python main.py`; it has no
health endpoint, supervisor, secret store, or volume declaration. Deployment
must supply those concerns, restart policy, logging, alerts, and rollback. A
running process is not proof that the bot is healthy or able to trade.

The default final-image build depends on a test stage that runs the complete
suite with the same pinned runtime dependencies and source. Pytest, tests and
operator scripts remain outside the final image. A failed test prevents the
image from being produced; changing the image afterward invalidates that
evidence.

## Filesystem layout

Container paths expected by default:

| Container path | Access | Purpose |
| --- | --- | --- |
| `/shared/capital_targets.json` | read by bots, written by capital manager | symbol-to-target policy |
| `/shared/deposit_ratio_checks.jsonl` | append by bots | deposit-ratio observations |
| `/shared/pending_action.json` | read/write and lock by bots | unresolved external-action identity |
| `/shared/operational_journal.sqlite3` | append by bots, read by monitoring | canonical run, plan, action, ratio, and trade history |
| `/app/trade_logs/` | write when CSV logging is enabled | per-pair execution CSV |

`CAPITAL_TARGETS_PATH` and `DEPOSIT_RATIO_CHECKS_PATH` may override their paths.
`ACTION_STATE_PATH` and `OPERATIONAL_JOURNAL_PATH` have no implicit default.
Keep all processes sharing capital on the same explicit action-state path.
Multiple pair processes may share one operational journal on the local mount.

Local `runtime/`, `trade_logs/`, `artifacts/`, `.env`, and shared mutable state
are ignored by Git. They must never be copied back into source control as part
of incident collection.

## Secrets

The live environment typically contains:

```dotenv
pair=THEUSDT
BINANCE_API_KEY=...
BINANCE_API_SECRET=...
PRIVATE_KEY=...
ACTION_STATE_PATH=/shared/pending_action.json
OPERATIONAL_JOURNAL_PATH=/shared/operational_journal.sqlite3
BSC_RPC=...
SONIC_RPC=...
BASE_RPC=...
CAPITAL_TARGETS_PATH=/shared/capital_targets.json
DEPOSIT_RATIO_CHECKS_PATH=/shared/deposit_ratio_checks.jsonl
```

Only the selected network RPC is required. Use restrictive permissions; never
bake `.env` into an image or pass secrets as build arguments. Give the Binance
key only required permissions and verify its withdrawal whitelist and network.

## Preflight

Complete all checks before starting a container with actions enabled.

### Source and image

- Deploy an identified Git commit from a clean checkout.
- The Dockerfile copies explicit runtime directories; confirm `.dockerignore`
  still excludes `.env`, credentials, runtime state and incident artifacts.
- Run focused checks from [Testing: release evidence](testing.md#release-evidence).
  The final image build runs `pytest tests/` in its mandatory test stage. A green
  offline suite alone does not validate external contracts.
- Review changes to the selected pair file, ABIs, requirements, Dockerfile, and
  capital-moving modules.
- Build an immutable image tag containing the commit identifier.
- Retain the previously known-good image tag for rollback.

### Pair configuration

- `.env` `pair` maps to exactly one existing `configs/params_{pair}.json`.
- Network and `CHAIN_ID` agree.
- Vault, pool, token, wallet, secondary, and Binance deposit addresses match
  authoritative records.
- `PRIVATE_KEY` controls `MY_ADDRESS` without printing the key.
- Deposit/paired token decimals and pricing route are correct.
- Binance symbol availability, filters, fees, deposit/withdraw status, and
  transfer network are confirmed.
- `max_deposit_amnt`, deadband, ratio gate, discrepancy threshold, PnL
  threshold, native gas reserve, and exchange reserve are reviewed.
- Current pair files bypass volatility/TWAP checks.

### Wallet and exchange

- Run `pip install -r requirements-ops.txt` then
  `python scripts/arbitrage_balance_report.py` (use `--json` for machine output,
  `--config-glob` to limit pairs).
- Read wallet native, deposit, paired, and LP balances.
- Confirm gas balance covers approve, deposit, withdraw, and recovery.
- Inspect current vault allowance.
- Read Binance deposit, paired spot, and paired futures balances.
- Confirm no unexplained orphan paired inventory.
- Confirm Binance deposit destination is active for the configured network.

The balance report is best-effort: LP tokens, assets without a live Binance USD
quote, and Binance BTC are excluded from the total. Futures positions are shown
for context but not added again because futures margin balances represent the
account-side equity. Review `Errors`, `Unsummed Assets`, and `Excluded Assets`
before using the total for a capital decision.

For read-only ICHI limit and composition diagnostics, pass pairs explicitly:

```bash
python scripts/inspect_vault_limits.py \
  --pairs THEUSDT THEUSDC \
  --amounts 0.01 0.001
```

This utility performs RPC reads and `deposit().call()` simulations; it does not
sign or broadcast transactions. `--timestamps-local "YYYY-MM-DD HH:MM:SS"`
resolves historical blocks in Asia/Yekaterinburg time and scans nearby
`Rebalance`/`DepositMax` events. Large event windows can be slow or rejected by
the RPC provider. Treat its output as live evidence, not tracked state.

### Shared policy and output

- Validate `capital_targets.json` as one JSON object with finite, non-negative
  numeric targets. The bot does not duplicate this numeric validation.
- Confirm the selected symbol key exists and review its value.
- Confirm the shared directory and trade-log directory have the intended
  owner/group and are writable by the container user. Confirm the operational
  journal can be created and locked on this local filesystem.
- Ensure only one capital-manager instance writes the policy file.
- Back up the last known-good policy before changing it.

## Action-disabled diagnostic start

There is no environment override for `enable_action_execution`; it comes from
the selected pair JSON. For a diagnostic start, use a configuration copy with
that field set to `false`. Do not edit a live shared config.

With the main entry disabled, verify the process loads the intended pair,
initializes reads, sees the expected policy target, produces plans without
entering the vault trade, and emits no repeating exceptions.

This mode is not a read-only sandbox. Use a read-only Binance key where
possible, a dedicated unfunded wallet/signing key, and policy/configuration
that cannot trigger production capital movement. If a diagnostic must use
production identities, stop before starting the runtime and use the read-only
operator utilities instead. Do not rely on sending a stop signal to prevent the
initial reset: signal handlers are installed only after bot construction.
Enabling the main trade should be a separate, reviewable deployment.

## Example Docker lifecycle

Build from the reviewed checkout:

```bash
docker build --pull -t arbitrage-bot:<git-sha> .
```

Do not use `--target runtime-base`: it deliberately bypasses the required test
stage and is not a deployable candidate. The default `runtime` target is the
release artifact.

Start one pair with explicit mounts and restart policy:

```bash
docker run -d \
  --name arbitrage-THEUSDT \
  --restart on-failure:5 \
  --dns 1.1.1.1 \
  --dns 8.8.8.8 \
  --dns-opt timeout:1 \
  --dns-opt attempts:2 \
  --dns-opt rotate \
  --env-file /srv/arbitrage/env/THEUSDT.env \
  -e ACTION_STATE_PATH=/shared/pending_action.json \
  -e OPERATIONAL_JOURNAL_PATH=/shared/operational_journal.sqlite3 \
  -e APP_REVISION=<git-sha> \
  -v /srv/arbitrage/shared:/shared \
  -v /srv/arbitrage/trade_logs:/app/trade_logs \
  arbitrage-bot:<git-sha>
```

The retry limit prevents a durable action barrier or invalid startup state from
creating an unbounded restart storm. After the fifth consecutive failure the
container remains stopped for inspection; monitoring must alert on both that
state and a non-empty action-state file. A deliberate `docker stop` is not a
failure and does not consume the retry budget.

The DNS options are part of the latency boundary: Python HTTP timeouts do not
reliably interrupt a blocked system resolver. Keep at least two reachable DNS
servers, cap resolver attempts, and verify resolution from inside the final
container. Configure `{network}_RPC_FALLBACKS`; for Sonic, the official
`https://rpc.soniclabs.com` endpoint is a suitable independent fallback when
the primary is a managed provider. The application starts that fallback after
the bounded `RPC_HEDGE_DELAY_SEC`, so a slow primary does not consume its full
read timeout on the critical path. Do not put API-bearing RPC URLs in logs.

Use a distinct name and environment per pair. Bots may share `/shared` because
ratio writes lock the file and bots only read policy. All bots sharing capital
must use the same persistent action-state file and directory mount; do not give
each pair a separate action-state file.

Inspect concise recent output rather than dumping an unbounded log:

```bash
docker logs --tail 200 arbitrage-THEUSDT
```

External monitoring must check restarts, iteration activity, repeated errors,
policy age, ratio freshness, unresolved state, and unmatched inventory. Use the
journal for structured checks and logs for diagnosis:

```bash
python scripts/operational_journal.py \
  --path /srv/arbitrage/shared/operational_journal.sqlite3 health
python scripts/operational_journal.py \
  --path /srv/arbitrage/shared/operational_journal.sqlite3 iterations --limit 20
python scripts/operational_journal.py \
  --path /srv/arbitrage/shared/operational_journal.sqlite3 trades --limit 20
python scripts/operational_journal.py \
  --path /srv/arbitrage/shared/operational_journal.sqlite3 ratios --limit 20
python scripts/operational_journal.py \
  --path /srv/arbitrage/shared/operational_journal.sqlite3 attempt '<attempt-id>'
```

`health --json` and `trades --json` are stable machine-readable forms. `health`
checks database integrity, file size, and event count, then reports the latest
run/iteration/ratio/trade, unfinished iterations, incomplete pre-submission
intents, the current `ACTION_STATE_PATH` record, and ready actions without
completion or operator resolution. A healthy database alone does not prove the
bot is live; monitor event age and storage growth.
On a large live journal in SQLite DELETE mode, `health` runs `PRAGMA quick_check`
over the whole file, and even bounded report queries may hold a read lock long
enough to fail runtime writes. Run journal inspection with the bot stopped or
against a consistent offline snapshot. For live liveness, use container state,
the action-state file, and bounded recent logs without querying the journal.

## Mutable files

- **Capital targets:** a missing/unreadable file, malformed JSON, or absent
  symbol keeps the last target. Present numeric values are trusted after
  `float` conversion, so the publisher must reject non-finite and negative
  values. Zero actively drains wallet deposit capital; stop the process for a
  no-action emergency. The
  [capital manager](../../capital-manager/docs/capital-policy-contract.md) owns
  publication and schema.
- **Deposit ratios:** logging failure warns but does not stop trading; monitor
  `vault_observation_recorded` freshness. JSONL is a temporary compatibility
  and research output; the current capital manager does not consume it.
- **Operational journal:** startup requires an accessible SQLite file on the
  persistent local mount. Runtime writes use short, fully synced transactions.
  A failed critical action-history write prevents submission or retains the
  unresolved action barrier. Use the journal for routine reports and logs for
  detailed incident diagnosis.
- **Trade CSV:** off unless `enable_trade_csv_logging=true`; metrics and the gas
  baseline still update in memory. New rows preserve the historical columns and
  append `exchange_fee_usd`, `pnl_after_costs`, `pnl_after_costs_pct`, and
  `exchange_fees`. The final value subtracts the actual per-fill Binance
  commissions, including commissions charged in BNB. A post-sale valuation or
  CSV failure is logged as observability failure and must not be treated as
  evidence that the already confirmed order failed.

## Stop, restart, and rollback

For a controlled stop, send the container its normal termination signal and
allow time for the process to leave interruptible waits:

```bash
docker stop --time 30 arbitrage-THEUSDT
```

Some transaction and vault-action waits are bounded but not stop-event-aware;
the 30-second example can therefore force termination during an external
action. Increase the grace period when an action is in flight and always
reconcile afterward.

Before restarting, determine whether the process stopped during an on-chain
transaction, vault cycle, wallet/Binance transfer, or split/delayed sell.
Reconcile receipts, wallet/LP balances, and Binance spot/futures inventory;
retry is not idempotent across a partial external action.

An unresolved submission now blocks automatic restart before initial reset;
use the recovery procedure below. Wrapped-native BNB/ETH withdrawal acceptance
remains recorded until destination balance growth is observed. If the process
dies during that wait, restart stays blocked even when Binance later completes
the transfer. A confirmed chain receipt still does not make the entire
multi-step workflow idempotent; completed partial operations need inventory
reconciliation.

For rollback, stop the new container, preserve logs outside Git, reconcile
external state, and start the previous image with compatible configuration and
reviewed policy. Code rollback cannot undo submitted external actions.

## Unresolved action recovery

`ACTION_STATE_PATH` is mandatory in this version. In the live SUSDC deployment,
`/shared/pending_action.json` maps to
`/var/lib/arbitrage/susdc/pending_action.json` on the host. A deployment using
the generic lifecycle example above maps it to
`/srv/arbitrage/shared/pending_action.json`. The directory must be persistent,
writable and shared by every bot using the same account/wallet.
Use a local filesystem supporting POSIX locks and file/directory sync; an
ephemeral container layer or a network filesystem is not this contract.

The file is written before submission, and a sibling `.lock` file protects the
complete live reset/iteration across processes so another bot cannot interleave
between two effects. Direct adapter actions take the same lock. Live peers defer
their iteration. After an error
or process death, a retained record prevents new monetary actions; the bot stops
when its step observes it. Startup also refuses an unresolved record. A corrupt
or unwritable state is a blocking error. Do not delete the pending or lock file,
switch paths, or roll back to code without the guard to resume trading.

Use the matching source checkout on the host; `scripts/` is excluded from the
production image. Inspection does not clear state:

```bash
python scripts/action_state.py --path /var/lib/arbitrage/susdc/pending_action.json status
```

Before resolving, stop **all** bots sharing the file, including their restart
loops. Reconcile the recorded operation:

- `binance_order`: query its symbol and `origClientOrderId` (the recorded
  operation ID); confirm terminal status, actual fills, fees and residual assets.
- `binance_withdrawal`: locate the withdrawal using `withdrawOrderId`, confirm
  final status and destination credit or rejection, and reconcile both balances.
  For a wrapped-native withdrawal retained after acceptance, confirm the native
  wallet increase and whether it was already wrapped before resolving.
  For the previously unrecognized `[RW00441]` pending-deposit refusal, verify
  that exact withdrawal was not accepted before resolving an old guard. New code
  records this refusal as rejected and waits 120 seconds before another request.
- `evm_transaction`: check the exact signed hash on the recorded chain, its
  receipt/status and wallet/LP effects. A missing lookup or RPC timeout is not
  evidence of failure; do not resolve while the outcome remains uncertain.

Record the verified outcome before permitting a deliberate restart:

```bash
python scripts/action_state.py --path /var/lib/arbitrage/susdc/pending_action.json resolve \
  --journal-path /var/lib/arbitrage/susdc/operational_journal.sqlite3 \
  --symbol SUSDC \
  --operation-id '<recorded-id>' --confirm-stopped \
  --note '<verified order/receipt, fills and resulting inventory>'
```

Resolution requires the exact pending ID and an explicit note, refuses a live
action lock, and preserves the latest acknowledgement in `.resolved.json` and
the operational journal before clearing the pending record. The command does
not query the exchange or chain and cannot verify the operator's note. This
conservative manual recovery is deliberate; automatic
reconciliation and replay of a complete arbitrage cycle are not implemented.

## Failure guide

| Symptom | First checks | Safe response |
| --- | --- | --- |
| config file not found | `pair` spelling and image contents | stop; correct selection |
| RPC initialization/read failures | selected network variable, endpoint, chain ID | keep actions off; fix endpoint |
| repeated simulation failure | vault address/ABI, storage layout, RPC support | do not bypass simulation |
| accepted plan but no action | `enable_action_execution` and log reason | expected in diagnostic mode |
| on-chain success, sell missing | paired Binance balance, transfer/rebalance status, sell result | stop and reconcile inventory |
| policy changes ignored | mounted path, symbol key, JSON validity, file ownership | repair publisher/mount; process keeps last valid target |
| unexpected wallet drain | target zero or capital-sync delta | stop process; reconcile before changing policy |
| ratio JSONL stale | logging flag, mount permissions, disk space | repair telemetry and alerting |
| repeated restarts | bounded recent logs and process exit status | stop restart loop before diagnosis |

The shared-file contract is owned by the
[capital manager](../../capital-manager/docs/capital-policy-contract.md).
