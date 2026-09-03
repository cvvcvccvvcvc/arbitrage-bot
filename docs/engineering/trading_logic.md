# Trading runtime

## Purpose

This document follows the production path from process startup through one
iteration. It distinguishes a rejected plan from a failed action and records
the pair-specific exceptions that matter during operation.

The core invariant is:

> Market reads and simulations produce a `TradePlanDecision`. No capital moves
> until that decision is accepted and action execution is enabled.

## Process startup

`main.py` calls `app.runners.runner.run_bot()`. The runner loads configuration,
constructs the market-data, Binance, EVM, scheduler, logger, and bot objects,
installs signal handlers, and calls `ArbBot.run_forever()`.

The Binance price stream is part of the volatility stack. When
`skip_vol_check=true`, the gate skips its initial warm-up and records volatility
and TWAP as zero. This is the current setting for every tracked pair.

## Outer loop

`RunForeverOrchestrator` repeatedly:

1. calls `ArbBot.step()`;
2. catches unexpected exceptions escaping the step, logs them, and selects the
   minimum-delay path;
3. asks `LoopScheduler` to sleep;
4. stops the price stream when the stop event ends the loop.

Delay priority is `no_wait`, then `long_wait`, then `short_wait`, then the
regular interval. `no_wait` still sleeps for two seconds to avoid a hot failure
loop. Other durations come from `short_interval`, `interval`, and
`long_interval`. Sleeps are interruptible by the process stop event.

## One trading step

`TradingStepOrchestrator` owns the top-level sequence:

```text
capital control
  -> pre-trade checks
  -> wallet deposit balance
  -> trade plan
  -> optional action execution
```

Its outcomes are deliberately explicit:

| Outcome | Meaning | Loop effect |
| --- | --- | --- |
| `stopped_in_pretrade` | a guard or recovery path consumed the iteration | set by that path |
| `planning_failed` | a read/calculation unexpectedly raised | long wait |
| `plan_rejected` | expected gate rejection | long wait |
| `action_disabled` | plan accepted, but `enable_action_execution=false` | no long wait |
| `trade_executed` | action path was invoked | no long wait; execution sets detailed state |

### 1. Capital control

`FileCapitalPolicyReader` reads the target for the configured symbol from
`/shared/capital_targets.json`, or `CAPITAL_TARGETS_PATH` when set. The runtime
reader is constructed with no internal polling delay, so every step can notice
a file modification.

The expected file is a JSON object keyed by exact trading symbol:

```json
{
  "THEUSDT": 1083,
  "THEBNB": 4000
}
```

Any changed numeric target is applied immediately; there is no percentage
threshold. A target of zero is valid and means drain deposit capital from the
wallet back to Binance. Missing, malformed, unreadable, non-object, or invalid
symbol data leaves the last valid target in memory.

Capital reconciliation runs immediately after a policy change. Without a
change it runs no more often than once every 1,200 seconds (20 minutes), despite
the legacy method name `_run_hourly_capital_sync`.

The planner compares wallet deposit-token value with the target:

- at least `capital_sync_deadband_usd` above target: send excess to Binance;
- at least the deadband below target: withdraw the deficit from Binance;
- inside the deadband: do nothing;
- target zero with a positive wallet balance: send the remaining balance.

Wrapped-native deposit pairs run their native/wrapped synchronization as part
of this path. If a submitted capital action changes balances, `balance_state`
is marked `"changed"` so the next pre-trade phase resets its view.

The one-hour deposit-ratio wait uses `_sleep_with_capital_control()`. It splits
the wait into `interval`-sized chunks and continues checking policy, so a target
change does not have to wait for the gate sleep to end. Regular loop sleeps do
not run this heartbeat.

### 2. Pre-trade checks

`ArbBot.pre_trade_things()` runs the following checks in order.

#### Orphan spot cleanup

Only `THEUSDT` enables this path (`ORPHAN_SPOT_CLEANUP_SYMBOLS`). It tries to
resolve paired spot left on Binance without a matching current trade. If the
cleanup consumes or defers the iteration, later pre-trade checks do not run.

#### Volatility gate

When enabled, the first iteration waits for the larger of the volatility window
and TWAP period, then calculates both values from the in-memory price window.
It skips an iteration when the volatility/TWAP conditions are unfavorable.

When `additional_pair` is configured, the TWAP drawdown check is disabled
because the direct stream price is not the final routed deposit-token price.
When `skip_vol_check=true`, the entire gate and warm-up are bypassed.

#### State reset

When `balance_state` is `None` or `"changed"`, the reset workflow refreshes the
capital/balance state and runs the required reserve, approval, unwind, hedge,
and gas-related recovery decisions through dedicated planners and action
services. Its resulting state is stored for subsequent checks.

#### Deposit-ratio gate

The bot measures the vault deposit ratio and, when enabled, appends a JSONL
observation. If the ratio is strictly greater than
`deposit_ratio_thershold`, it sleeps for 3,600 seconds and skips the iteration.
The field name contains the historical `thershold` typo and must be spelled that
way in pair JSON.

#### Wallet minimum and unhealthy-state recovery

The wallet must hold at least `test_deposit_token_amount`:

- enough wallet balance: continue;
- insufficient wallet balance but positive LP balance: force reset and retry;
- insufficient balance and no LP balance: select a long wait.

If the previous reserve recovery left `balance_state=False`, the bot retries
the rebalance path and stops the current iteration as appropriate.

### 3. Trade planning

`TradePlanOrchestrator` performs reads and pure calculations but submits no
orders or transactions.

#### Market snapshot and discrepancy gate

The planner reads:

- pool spot price from `rpc.get_price()`;
- Binance price from `exchange.get_price()`;
- the cached Binance taker fee;
- latest TWAP from runtime state.

It calculates:

```text
net_sell_price = binance_price * (1 - taker_fee)
signed_discrepancy_pct = (net_sell_price / pool_spot_price - 1) * 100
```

Planning continues only when `signed_discrepancy_pct` is strictly greater than
`discrepancy_global_threshold`. A non-positive pool price produces a zero
discrepancy and therefore does not pass a positive threshold.

#### Vault simulation

The bot converts `test_deposit_token_amount` to base units and simulates the
vault `deposit -> withdraw` flow with `eth_call`. The simulation returns:

- realized price;
- deposit token returned;
- paired token returned.

A simulation error is a normal plan rejection with reason
`simulation_failed`; it does not enter the action path.

The simulated return is valued at the Binance net sell price:

```text
total_back = deposit_returned + paired_returned * net_sell_price
sim_pnl_fraction = total_back / simulated_amount - 1
```

#### Scaling and PnL gate

The same PnL fraction is scaled to the current wallet deposit-token balance,
not to `max_deposit_amnt` and not necessarily to the eventual configured fixed
execution amount:

```text
gross_pnl_usd = sim_pnl_fraction * wallet_amount * deposit_token_usd_price
after_gas_usd = gross_pnl_usd - last_observed_gas_cost_usd
```

The plan is accepted when `after_gas_usd >= min_expected_pnl`. The gas value is
the last realized trade baseline stored by `TradeLogger`; before one is
available it starts from the logger's initial value.

### 4. Action execution

Action execution only begins when the plan is accepted and
`enable_action_execution=true`.

`plan_trade_amount()` selects the submitted deposit amount:

- `deposit_token_amount: "full"` uses the current wallet balance;
- a numeric value is converted to base units;
- a non-positive result is skipped.

The current tracked configurations use `"full"`.

`TradeExecutionActionService` then:

1. calls the RPC trade flow (`deposit -> LP confirmation -> withdraw`);
2. converts the returned paired amount to a human value and rounds it to four
   decimal places;
3. reads paired spot already available on Binance;
4. builds and executes a single, split, or wait-then-single sell plan;
5. returns typed trade and sell results.

The orchestrator requires a non-negative on-chain paired return and a positive
sold amount. A missing sell marks the action failed and balances changed. After
a successful sell, it refreshes exchange/RPC balance caches, creates a
`BalanceSnapshot`, and passes explicit execution data to `TradeLogger`.

Assertions are allowed to escape because they represent invariant violations.
Other action exceptions are logged, mark balances changed, and select the
minimum-delay retry path.

## Observability

`TradeLogger` always calculates realized metrics and updates its gas-cost
baseline when `log_trade()` runs. It writes the per-pair CSV only when
`enable_trade_csv_logging=true`; this flag is absent from current pair files and
therefore defaults to `false`.

Deposit-ratio checks are enabled by default and append to
`/shared/deposit_ratio_checks.jsonl`, overridable with
`DEPOSIT_RATIO_CHECKS_PATH`. Records include timestamp, symbol, measured ratio,
threshold, vault amounts, relevant price, and current capital target. File
locking protects concurrent writers. Logging failure produces a warning and
does not stop trading.

Operational file locations, first-start checks, and rollback are covered in
[Server operations](../docs/operations.md).
