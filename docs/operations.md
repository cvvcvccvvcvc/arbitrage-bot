# Server operations

Read this before deploying, restarting, diagnosing, or rolling back a live bot.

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

The Dockerfile is a Python 3.11 slim process running `python main.py`; it has no
health endpoint, supervisor, secret store, or volume declaration. Deployment
must supply those concerns, restart policy, logging, alerts, and rollback. A
running process is not proof that the bot is healthy or able to trade.

## Filesystem layout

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

Only the selected network RPC is required. Use restrictive permissions; never
bake `.env` into an image or pass secrets as build arguments. Give the Binance
key only required permissions and verify its withdrawal whitelist and network.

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

The balance report is best-effort: LP tokens and assets without a live Binance
USD quote are listed but excluded from the total. Review `Errors`, `Unsummed
Assets`, and `Excluded Assets` before using the total for a capital decision.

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
the selected pair JSON. For a diagnostic start, use a configuration copy with
that field set to `false`. Do not edit a live shared config.

With actions disabled, verify the process loads the intended pair, initializes
reads, sees the expected policy target, produces plans without entering
execution, and emits no repeating exceptions.

Action-disabled mode is not a general read-only sandbox. Use accounts and
configuration that cannot move unintended capital during diagnostics. Enabling
actions should be a separate, reviewable deployment.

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

Use a distinct name and environment per pair. Bots may share `/shared` because
ratio writes lock the file and bots only read policy.

Inspect concise recent output rather than dumping an unbounded log:

```bash
docker logs --tail 200 arbitrage-THEUSDT
```

External monitoring must check restarts, iteration activity, repeated errors,
policy age, ratio freshness, unresolved state, and unmatched inventory.

## Mutable files

- **Capital targets:** bad policy keeps the last target. Zero actively drains
  wallet deposit capital; stop the process for a no-action emergency. The
  [capital manager](../../capital-manager/docs/capital-policy-contract.md) owns
  publication and schema.
- **Deposit ratios:** logging failure warns but does not stop trading; monitor
  file freshness externally.
- **Trade CSV:** off unless `enable_trade_csv_logging=true`; metrics and the gas
  baseline still update in memory.

## Stop, restart, and rollback

For a controlled stop, send the container its normal termination signal and
allow time for the process to leave interruptible waits:

```bash
docker stop --time 30 arbitrage-THEUSDT
```

Before restarting, determine whether the process stopped during an on-chain
transaction, vault cycle, wallet/Binance transfer, or split/delayed sell.
Reconcile receipts, wallet/LP balances, and Binance spot/futures inventory;
retry is not idempotent across a partial external action.

For rollback, stop the new container, preserve logs outside Git, reconcile
external state, and start the previous image with compatible configuration and
reviewed policy. Code rollback cannot undo submitted external actions.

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
