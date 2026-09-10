# Trading runtime

Read this when changing loop order, gates, planning, execution, recovery, or
runtime state transitions.

The main-entry invariant is:

> Market reads and simulations produce a `TradePlanDecision`. The main ICHI
> `deposit -> withdraw -> sell` action does not start until that decision is
> accepted and `enable_action_execution` is enabled.

This is not a process-wide read-only gate. Capital reconciliation, orphan
cleanup, gas top-up, LP unwind, spot hedge, reserve recovery, and wrapped-native
synchronization can run before the entry plan. See
[Server operations](operations.md#action-disabled-diagnostic-start) before a
diagnostic launch.

## Code map

| Phase | Owner |
| --- | --- |
| startup and wiring | `main.py`, `app/runners/runner.py`, `app/composition/bot_runtime_wiring.py` |
| outer loop and delay | `app/services/run_forever_orchestrator.py`, `app/services/loop_scheduler.py` |
| one step | `app/services/trading_step_orchestrator.py` |
| pre-trade and recovery | `app/services/pre_trade_orchestrator.py` and focused recovery services |
| entry plan | `app/services/trade_plan_orchestrator.py`, `domain/planners/trade.py` |
| capital-moving action | `app/services/trade_execution_orchestrator.py`, `app/services/trade_execution_action_service.py` |

## Startup

The production runner first checks the
[durable action barrier](architecture.md#durable-action-barrier), then constructs adapters and `ArbBot` with
`initial_reset=True`. Bot construction discovers the vault simulation slots and
immediately runs the reset sequence before signal handlers are installed and
before `run_forever()` begins. That reset may synchronize wrapped native funds,
top up gas, unwind LP, hedge paired inventory, or rebalance reserves. It is not
gated by `enable_action_execution`.

`ArbBot` checks the injected barrier before reset and around every step. The
concrete adapters also guard each monetary submission, so catching an error
inside capital control or recovery cannot bypass an unresolved action.

## Outer loop

`RunForeverOrchestrator` repeatedly:

1. calls `ArbBot.step()`;
2. catches unexpected exceptions escaping the step, logs them, and selects the
   minimum-delay path;
3. asks `LoopScheduler` to wait on the stop event with a timeout;
4. stops the price stream when the stop event ends the loop.

A live action owned by a peer produces `ActionBusyError`: this iteration waits
through the scheduler. Unresolved or unreadable state produces
`ActionBlockedError`: the loop sets stop, raises an error and cleans up the
stream. It does not use the ordinary fast-retry path for this condition.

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
| `plan_rejected` | expected gate rejection | regular delay for economic misses; long wait for read/model failures |
| `action_disabled` | plan accepted, but the main vault trade is disabled | no long wait; earlier control/recovery work may already have run |
| `trade_executed` | action path was invoked | no long wait; execution sets detailed state |

### 1. Capital control

`FileCapitalPolicyReader` reads the target for the configured symbol from
`/shared/capital_targets.json`, or `CAPITAL_TARGETS_PATH` when set. Capital
control invokes it every step, and the runtime constructs it with
`check_interval=0`, so each invocation may stat/read the file. A detected
change reconciles in that step; otherwise reconciliation runs no more
frequently than once per 1,200 seconds. A missing file, malformed JSON,
unreadable value, or absent symbol keeps the last target. The bot casts a
present value to `float` but does not independently enforce finiteness or
non-negativity; publisher validation is therefore part of the safety boundary.
Capital-control exceptions are logged and the trading step continues. Schema
and zero-target semantics are owned by the
[capital manager](../../capital-manager/docs/capital-policy-contract.md).

The planner sends excess wallet capital to Binance above the configured
deadband, withdraws a deficit below it, and skips inside the band.
Wrapped-native pairs synchronize native/wrapped balances in this path. Any
submitted excess-send or exchange-withdraw reconciliation marks
`balance_state="changed"`.

An accepted BNB/ETH withdrawal remains in the durable action state while the
RPC owner waits for native balance growth. Observed arrival clears that exact
withdrawal identity before wrapping; timeout or process death leaves it blocked
for operator reconciliation instead of allowing another funding/withdrawal.

### 2. Pre-trade checks

`ArbBot.pre_trade_things()` runs these checks in order:

1. **Orphan spot cleanup.** `THEUSDT` is the single cleanup owner for shared
   THE spot across all THE pairs on the same Binance account. It subtracts
   wallet and futures offsets, observes a stable residual for 59 seconds, then
   sells it through `THEUSDT`. A consumed or deferred cleanup stops the
   iteration. The other THE bots must not independently sell the same shared
   inventory.
2. **State reset.** For `balance_state` of `None` or `"changed"`, run the
   applicable wrapped-native sync, gas top-up, LP unwind, spot hedge, and
   reserve-recovery paths in that order. A reset result other than `"ok"`
   consumes the iteration: planning and a new vault trade cannot begin while
   recovery remains incomplete. Reset runs before the volatility gate so an
   outstanding exposure is not delayed by market-entry checks.
3. **Volatility gate.** When enabled, warm up the in-memory window and reject
   unfavorable volatility/TWAP. Routed pairs disable the TWAP drawdown check;
   `skip_vol_check=true` bypasses the gate and warm-up.
4. **Deposit-ratio observation.** Read the vault token totals, calculate the
   ratio, append telemetry when enabled, and retain the same snapshot for
   optimal sizing. The ratio does not reject a trade or introduce a separate
   sleep. A vault with non-positive computed total value is recorded as
   ratio `1.0`.
5. **Wallet minimum.** Require `test_deposit_token_amount`; positive LP with an
   insufficient wallet forces reset, while no LP selects a long wait.
6. **Unhealthy state.** `balance_state=False` retries reserve recovery and stops
   the iteration when that workflow consumes it.

### 3. Trade planning

`TradePlanOrchestrator` reads pool spot, Binance market data, account
commissions, recent one-second prices, and current TWAP but submits no orders
or transactions.

#### Discrepancy and simulation

For a direct pair, the first gate is deliberately cheap. It compares the pool
spot with the current gross best bid. SUSDC reads the three required top-of-book
quotes in one request and uses the better of `SUSDC` and
`SUSDT / USDCUSDT ask`:

```text
prefilter_discrepancy_pct = (best_bid / pool_spot_price - 1) * 100
```

The discrepancy must be strictly greater than
`discrepancy_global_threshold`; a non-positive pool price cannot pass a
positive threshold. This gate only avoids expensive simulations for clearly
bad candidates; it is not a profitability decision and does not estimate a
fee. Statically routed pairs retain their two-ticker, configured-fee prefilter.

The bot resolves the execution amount from `deposit_token_amount`.
`"full"` leaves one indivisible deposit-token base unit in the wallet.
For the validated Sonic USDC→S vault, `"optimal"` jointly evaluates direct
`SUSDC` and `SUSDT -> USDCUSDT` exits at both books' depth levels, wallet,
free Spot S, and exchange-filter boundaries. It
uses the current vault inventory approximation
`paired(x)=Q*x/(D+p*Q+x)`, walks the saved book locally, and chooses the
highest PnL after gas and latency reserve. A routed result must improve modeled
PnL by at least `route_min_increment_usd`; otherwise the direct result wins.
This selection performs no network I/O. Here `p` is the Vault's
contract-rounded maximum of integer-tick spot,
1,200-second TWAP, and 60-second auxiliary TWAP from the pinned chain snapshot;
the Binance price and the bot's volatility TWAP are not substituted for it.

The selected integer amount is then simulated exactly once with `eth_call`.
The accepted plan retains that exact amount and execution cannot replace it
with a later balance read. Simulation failure rejects the plan with
`simulation_failed` and never enters actions.

#### Executable market exit and risk

Optimal planning reads free Spot S before simulation so an ordinary accepted
trade fits the existing single-sell path including its inventory buffer.
Account commissions, one account-balance snapshot, and the direct, routed,
conversion, and BNB books are fetched concurrently. Commissions are fixed for
the short lifetime of that plan. After exact simulation it refreshes balances
and up to 100 levels per book,
then normalizes the actual returned quantity with the same four-decimal and
Binance quantity rules used by execution. A reserve drop rejects the candidate
before the deposit. Unexpected changes after deposit still use the existing
split/recovery path.

The final quote walks the current bids and, for the routed option, the
`USDCUSDT` asks funded with the first fill. It calculates proceeds, VWAP and
depth cost in USDC for both alternatives and reapplies the USD 0.05 route
increment before accepting the selected route. The account-specific standard,
special, tax, buyer, seller, and taker components come from Binance's
account-commission endpoint for every symbol. The standard BNB discount is used
only when enabled for both account and symbol and the observed BNB balance
covers 120% of the estimated total commission after that discount. If exact
commission data or sufficient order-book depth is unavailable, the plan fails
closed with `market_quote_failed`.

When `latency_risk_sigma_multiplier` is positive, the planner also reads recent
one-second closes. It forward-fills them to a one-second grid and calculates
the sample standard deviation of overlapping returns separated by
`latency_horizon_seconds`. The configured multiplier turns that standard
deviation into a basis-point estimate; the applied reserve is the greater of
that estimate and `latency_risk_floor_bps`. Missing or malformed history fails
closed with `market_risk_failed`; a constant valid window therefore uses the
configured floor instead of silently producing zero risk.

The final market-exit economics are:

```text
gross_pnl_usd =
  (deposit_returned + orderbook_gross_quote - expected_commission - trade_amount)
  * deposit_token_usd_price
latency_risk_usd =
  orderbook_gross_quote * deposit_token_usd_price * latency_risk_bps / 10_000
expected_pnl_after_costs_usd = gross_pnl_usd - gas_usd - latency_risk_usd
```

The plan passes only when
`expected_pnl_after_costs_usd >= min_expected_pnl`. Gas uses the last realized
baseline stored by `TradeLogger`, or its initial value before a trade. There is
no small-simulation scaling in this path. The selected immutable route is
carried into execution. Other statically routed pair configurations retain
their existing fee-adjusted price calculation and are rejected at startup if
latency risk is enabled for them.

### 4. Action execution

The main vault-trade action only begins when the plan is accepted and
`enable_action_execution=true`. This flag does not govern the capital-control
or recovery effects listed above.

`plan_trade_amount()` uses the wallet balance minus one base unit for `"full"`,
converts a numeric value to base units, and skips a non-positive result. SUSDC
uses `"optimal"`; the other tracked pairs retain `"full"`.

`TradeExecutionActionService` then:

1. calls the RPC trade flow (`deposit -> LP confirmation -> withdraw`);
2. converts the returned paired amount to a human value and rounds it to four
   decimal places;
3. reads paired spot already available on Binance;
4. builds and executes a single, split, or wait-then-single sell plan;
5. returns typed trade and sell results.

The orchestrator requires non-negative on-chain paired output and a typed sell
result with finite positive `sold`, `executed=true`, and no skip/failure reason.
A missing or incomplete sell marks balances changed and skips success logging.
A missing/incomplete sell also selects the minimum-delay path so the next
iteration enters recovery after the two-second hot-loop guard instead of the
regular interval. A successful sell refreshes caches and sends a typed snapshot
to `TradeLogger`.
Confirmed amounts and partial/unknown outcomes are owned by the
[exchange contract](exchange.md#incomplete-and-unknown-execution).

A negative paired output raises an assertion past the action-level mapper, so
that path does not update `balance_state`; the outer loop still catches it and
selects the minimum-delay path. Other action exceptions are mapped to
`balance_state="changed"` and the same minimum-delay retry path.

## Observability

The SQLite operational journal is the authoritative source for monitoring and
analysis. Each loop has a run and iteration identity. Each evaluated opportunity
has an attempt identity linking its plan, guarded external actions, execution
result, actual accounting, and forecast error. Rejected plans are retained, so
analysis can distinguish no opportunity from a stalled process.

`TradeLogger` calculates gross realized P&L, P&L after the vault deposit/withdraw
gas receipts, actual confirmed Binance commission in USD, and the final
`pnl_after_costs`. Commission is valued in the asset Binance charged rather than
reusing the planner's taker-fee estimate. The CSV appends the USD fee, final P&L,
final percentage, and auditable per-asset fee list. A failure to price or log a
commission after a confirmed sell is an observability failure: the sale remains
successful and the bot moves immediately to balance recovery instead of
misclassifying it as a failed monetary action.

CSV output is off by default (`enable_trade_csv_logging`) and remains a
compatibility export. Each deposit-ratio check appends the same timestamped
observation to SQLite and to the existing locked JSONL at
`/shared/deposit_ratio_checks.jsonl`. The capital manager continues reading
JSONL during migration. A ratio persistence failure warns but does not change a
trade decision; journal health and ratio freshness must therefore be monitored.

Planning assigns an `attempt_id` and records total planning time plus local
size-selection time. A completed action records chain-and-sell and
observability durations. The same attempt logs modeled paired output, exact
expected economic PnL, risk-adjusted score, actual paired output, actual PnL after
costs, and forecast error. These metrics add no network request to the sale
path.

For a two-leg exit, economic PnL includes the separately reported USDT residual
inventory. The diagnostic field `expected_cash_pnl_usd` retains its original
name but includes that accrued value; it must not be interpreted as USDC cash.

File locations, first-start checks, and rollback are in
[Server operations](operations.md).
