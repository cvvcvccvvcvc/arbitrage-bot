# Server operations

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

## Deployment assumptions

The repository provides a minimal Dockerfile:

- base image: Python 3.11 slim;
- runtime dependencies: `requirements.txt`;
- entrypoint: `python main.py`;
- no built-in health endpoint, supervisor, secret store, or volume declaration.

The operator must supply process supervision, restart policy, secrets, writable
mounts, log collection, alerting, and image rollback. The absence of a crash is
not proof that a bot is healthy or able to trade.

## Filesystem layout

Recommended host paths for one deployment group:

```text
/srv/arbitrage/
  env/
    THEUSDT.env
  shared/
    capital_targets.json
    deposit_ratio_checks.jsonl
  trade_logs/
  backups/
```

Container paths expected by default:

| Container path | Access | Purpose |
| --- | --- | --- |
| `/shared/capital_targets.json` | read by bots, written by capital manager | symbol-to-target policy |
| `/shared/deposit_ratio_checks.jsonl` | append by bots | deposit-ratio observations |
| `/app/trade_logs/` | write when CSV logging is enabled | per-pair execution CSV |

`CAPITAL_TARGETS_PATH` and `DEPOSIT_RATIO_CHECKS_PATH` may override the first two
paths. Keep all processes in a deployment group on the same explicit paths.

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
BSC_RPC=...
SONIC_RPC=...
BASE_RPC=...
CAPITAL_TARGETS_PATH=/shared/capital_targets.json
DEPOSIT_RATIO_CHECKS_PATH=/shared/deposit_ratio_checks.jsonl
```

Only the RPC variable for the selected network is required, but keeping
per-pair environment files reduces ambiguity. Set restrictive host permissions
and never pass secrets as Docker build arguments or bake `.env` into the image.
`.dockerignore` excludes `.env*` except `.env.example`.

The Binance key needs only the permissions used by the selected runtime. Verify
withdrawal permission, address whitelist, and network deliberately; do not
enable broad permissions by habit.

## Preflight

Complete all checks before starting a container with actions enabled.

### Source and image

- Deploy an identified Git commit from a clean checkout.
- Run `pytest tests/` in the source checkout.
- Review changes to the selected pair file, ABIs, requirements, Dockerfile, and
  capital-moving modules.
- Build an immutable image tag containing the commit identifier.
- Retain the previously known-good image tag for rollback.

### Pair configuration

- Confirm `.env` `pair` maps to exactly one existing
  `configs/params_{pair}.json`.
- Confirm network and `CHAIN_ID` agree.
- Verify vault, pool, token, wallet, secondary, and Binance deposit addresses
  against authoritative records.
- Confirm `PRIVATE_KEY` controls `MY_ADDRESS` without printing the key.
- Confirm deposit/paired token decimals and pricing route.
- Confirm current Binance symbol availability, filters, fees, deposit/withdraw
  status, and selected transfer network.
- Review `max_deposit_amnt`, deadband, ratio gate, discrepancy threshold, PnL
  threshold, native gas reserve, and exchange reserve.
- Remember that current pair files bypass volatility/TWAP checks.

### Wallet and exchange

- Install operator-only dependencies with
  `pip install -r requirements-ops.txt`, then run
  `python scripts/arbitrage_balance_report.py`. Use `--json` for machine-readable
  output and `--config-glob` to limit the selected pair files.
- Read wallet native, deposit, paired, and LP balances.
- Confirm gas balance is sufficient for approve, deposit, withdraw, and recovery
  transactions.
- Inspect current allowance for the vault.
- Read Binance deposit, paired spot, and paired futures balances.
- Confirm there is no unexplained orphan paired inventory.
- Confirm the Binance deposit destination is active for the configured network.

The balance report is best-effort: LP tokens and assets without a live Binance
USD quote are listed but excluded from the total. Review its `Errors`,
`Unsummed Assets`, and `Excluded Assets` sections before using the total for a
capital decision.

### Shared policy and output

- Validate `capital_targets.json` as one JSON object with non-negative numeric
  targets.
- Confirm the selected symbol key exists and review its value.
- Confirm the shared directory and trade-log directory have the intended
  owner/group and are writable by the container user.
- Ensure only one capital-manager instance writes the policy file.
- Back up the last known-good policy before changing it.

## Action-disabled first start

There is no environment override for `enable_action_execution`; it comes from
the selected pair JSON. For a diagnostic start, build or bind-mount a reviewed
configuration copy with that field set to `false`. Do not accidentally edit a
live shared config underneath another bot.

With actions disabled, verify that the process:

- loads the intended pair and network;
- initializes Binance and RPC reads;
- sees the expected policy target;
- reads plausible wallet, exchange, pool, and deposit-ratio values;
- can produce accepted/rejected plans without entering execution;
- emits no unexpected repeating exceptions.

Action-disabled mode prevents the accepted trade plan from executing. It is not
a general read-only sandbox for every startup/recovery path, so use accounts and
configuration that cannot move unintended capital during diagnostics. Review
logs and adapter behavior before relying on it as a safety boundary.

Enabling actions should be a separate, reviewable deployment with the final pair
file and image digest recorded.

## Example Docker lifecycle

Build from the reviewed checkout:

```bash
docker build --pull -t arbitrage-bot:<git-sha> .
```

Start one pair with explicit mounts and restart policy:

```bash
docker run -d \
  --name arbitrage-THEUSDT \
  --restart unless-stopped \
  --env-file /srv/arbitrage/env/THEUSDT.env \
  -v /srv/arbitrage/shared:/shared \
  -v /srv/arbitrage/trade_logs:/app/trade_logs \
  arbitrage-bot:<git-sha>
```

Use a distinct container name and environment file per pair. Multiple bots may
share `/shared` because deposit-ratio writes use file locking and the capital
policy is read-only from the bot side.

Inspect concise recent output rather than dumping an unbounded log:

```bash
docker logs --tail 200 arbitrage-THEUSDT
```

The application has no formal readiness probe. External monitoring should
check process restarts, recent iteration activity, repeated planning/action
errors, policy age, ratio-log freshness, unresolved balance state, and unmatched
wallet/Binance inventory.

## Mutable-file semantics

### Capital targets

Bots keep the last valid target in memory. Missing, malformed, or partially
written policy does not replace that target. The manager must publish with an
atomic replace so readers see the old complete file or the new complete file,
never an intermediate write.

Any changed value is applied. Setting a target to zero is **not only a trading
pause**: capital reconciliation attempts to send positive wallet deposit
balance back to Binance. Stop the process when the intended emergency action is
“do nothing”. Use zero only when draining wallet capital is intended.

### Deposit-ratio observations

Each bot appends JSONL records. A logging failure warns and does not stop the
trading loop. Therefore file freshness needs external monitoring; a running bot
can continue while this telemetry is unavailable.

### Trade CSV

CSV output is disabled by default unless the pair explicitly sets
`enable_trade_csv_logging=true`. `TradeLogger` still calculates realized metrics
and updates the in-memory gas baseline even when no CSV file is written.

## Stop, restart, and rollback

For a controlled stop, send the container its normal termination signal and
allow time for the process to leave interruptible waits:

```bash
docker stop --time 30 arbitrage-THEUSDT
```

Before restarting, inspect whether the previous process stopped during:

- an on-chain transaction awaiting inclusion;
- a deposit-to-withdraw vault cycle;
- a wallet/Binance transfer;
- a split or delayed exchange sell.

Reconcile transaction receipts, wallet balances, LP balance, Binance paired
spot, deposit spot, and futures position. Do not assume retrying the process is
idempotent across a partially completed external action.

Rollback uses the previous image and its compatible configuration. Stop the
new container, preserve incident logs outside Git, reconcile external state,
then start the known-good image with the reviewed policy. A code rollback does
not undo orders, withdrawals, or transactions already submitted.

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

The external policy-service design is documented in
[Capital manager boundary](capital-manager.md).
