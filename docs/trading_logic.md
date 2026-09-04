# Trading runtime

Read this when changing loop order, gates, planning, execution, recovery, or
runtime state transitions.

The core invariant is:

> Market reads and simulations produce a `TradePlanDecision`. No capital moves
> until that decision is accepted and action execution is enabled.

## Code map

| Phase | Owner |
| --- | --- |
| startup and wiring | `main.py`, `app/runners/runner.py`, `app/composition/bot_runtime_wiring.py` |
| outer loop and delay | `app/services/run_forever_orchestrator.py`, `app/services/loop_scheduler.py` |
| one step | `app/services/trading_step_orchestrator.py` |
| pre-trade and recovery | `app/services/pre_trade_orchestrator.py` and focused recovery services |
| entry plan | `app/services/trade_plan_orchestrator.py`, `domain/planners/trade.py` |
| capital-moving action | `app/services/trade_execution_orchestrator.py`, `app/services/trade_execution_action_service.py` |

## Outer loop

`RunForeverOrchestrator` repeatedly:

1. calls `ArbBot.step()`;
2. catches unexpected exceptions escaping the step, logs them, and selects the
   minimum-delay path;
3. asks `LoopScheduler` to wait on the stop event with a timeout;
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
reader checks modification every step. A changed value reconciles immediately;
otherwise reconciliation runs at most once per 1,200 seconds. Invalid input
keeps the last target. Schema and zero-target semantics are owned by the
[capital manager](../../capital-manager/docs/capital-policy-contract.md).

The planner sends excess wallet capital to Binance above the configured
deadband, withdraws a deficit below it, and skips inside the band.
Wrapped-native pairs synchronize native/wrapped balances in this path. Any
submitted capital action marks `balance_state="changed"`.

The 3,600-second deposit-ratio wait is split into `interval` heartbeats that
continue policy checks. Regular loop sleeps do not run this heartbeat.

### 2. Pre-trade checks

`ArbBot.pre_trade_things()` runs these checks in order:

1. **Orphan spot cleanup.** Only `THEUSDT` enables it. A consumed or deferred
   cleanup stops the iteration.
2. **Volatility gate.** When enabled, warm up the in-memory window and reject
   unfavorable volatility/TWAP. Routed pairs disable the TWAP drawdown check;
   `skip_vol_check=true` bypasses the gate and warm-up.
3. **State reset.** For `balance_state` of `None` or `"changed"`, refresh state
   and run required reserve, approval, unwind, hedge, and gas recovery paths.
4. **Deposit-ratio gate.** Append telemetry when enabled. A ratio strictly above
   `deposit_ratio_thershold` (historical spelling) waits 3,600 seconds and skips.
5. **Wallet minimum.** Require `test_deposit_token_amount`; positive LP with an
   insufficient wallet forces reset, while no LP selects a long wait.
6. **Unhealthy state.** `balance_state=False` retries reserve recovery and stops
   the iteration when that workflow consumes it.

### 3. Trade planning

`TradePlanOrchestrator` reads pool spot, Binance executable price, taker fee,
and current TWAP but submits no orders or transactions.

#### Discrepancy and simulation

It calculates:

```text
net_sell_price = binance_price * (1 - taker_fee)
signed_discrepancy_pct = (net_sell_price / pool_spot_price - 1) * 100
```

The discrepancy must be strictly greater than
`discrepancy_global_threshold`; a non-positive pool price cannot pass a
positive threshold. The bot then converts `test_deposit_token_amount` to base
units and simulates the vault cycle with `eth_call`. Simulation failure rejects
the plan with `simulation_failed` and never enters actions.

The simulated return is valued at the Binance net sell price:

```text
total_back = deposit_returned + paired_returned * net_sell_price
sim_pnl_fraction = total_back / simulated_amount - 1
```

#### Scaling and PnL gate

The same PnL fraction is scaled to the current wallet deposit-token balance,
not `max_deposit_amnt` or a configured fixed execution amount:

```text
gross_pnl_usd = sim_pnl_fraction * wallet_amount * deposit_token_usd_price
after_gas_usd = gross_pnl_usd - last_observed_gas_cost_usd
```

The plan passes when `after_gas_usd >= min_expected_pnl`. Gas uses the last
realized baseline stored by `TradeLogger`, or its initial value before a trade.

### 4. Action execution

Action execution only begins when the plan is accepted and
`enable_action_execution=true`.

`plan_trade_amount()` uses the wallet balance for `"full"`, converts a numeric
value to base units, and skips a non-positive result. Tracked pairs use
`"full"`.

`TradeExecutionActionService` then:

1. calls the RPC trade flow (`deposit -> LP confirmation -> withdraw`);
2. converts the returned paired amount to a human value and rounds it to four
   decimal places;
3. reads paired spot already available on Binance;
4. builds and executes a single, split, or wait-then-single sell plan;
5. returns typed trade and sell results.

The orchestrator requires non-negative on-chain paired output and a positive
sold amount. A missing sell fails the action and marks balances changed. A
successful sell refreshes caches and sends a typed snapshot to `TradeLogger`.

Assertions are allowed to escape because they represent invariant violations.
Other action exceptions are logged, mark balances changed, and select the
minimum-delay retry path.

## Observability

`TradeLogger` always calculates realized metrics and updates its gas-cost
baseline. CSV output is off by default (`enable_trade_csv_logging`). Deposit-ratio
checks append JSONL to `/shared/deposit_ratio_checks.jsonl` with file locking;
logging failure warns but does not stop trading.

File locations, first-start checks, and rollback are in
[Server operations](operations.md).
