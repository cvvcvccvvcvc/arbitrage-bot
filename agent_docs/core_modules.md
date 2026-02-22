# Core Modules

## core/calculators.py — Pure Utility Calculations

Stateless helper functions used across bot components.

### calculate_discrepancy(pool_price, binance_price, taker_fee) -> DiscrepancyResult

```python
net_binance = binance_price * (1 - taker_fee)
discrepancy = (net_binance / pool_price - 1) * 100  # signed
is_tradeable = discrepancy > 0
```

Notes:
- `discrepancy_pct` is signed (`<0`, `=0`, `>0`), not clamped.
- If `pool_price <= 0`, returns non-tradeable with `0.0` discrepancy.

### evaluate_volatility_conditions(...)
- Skip on no data (`volatility == 0`)
- Skip on high volatility (`volatility >= threshold`)
- Skip on downtrend (`(price - twap) / price < twap_drawdown_limit`)
- Otherwise OK

### calculate_expected_pnl(...)
Legacy pure PnL helper kept for compatibility/tests.

### plan_orders(...)
Order execution planning helper (`single`, `split`, `wait_then_single`).

## domain/planners/trade.py — Plan Math (Pure)

Dedicated pure functions for plan-phase decisioning:
- `compute_net_sell_price(binance_price, taker_fee)`
- `compute_signed_discrepancy(base_price, compare_price)`
- `compute_sim_pnl_pct(deposit_returned, paired_returned, sim_amount, net_sell_price)`
- `scale_pnl_usd(pnl_pct, target_amount, deposit_price_usd, gas_usd)`
- `passes_discrepancy_gate(discrepancy, threshold)`
- `passes_pnl_gate(pnl_usd_after_gas, min_expected_pnl)`

All functions are deterministic and side-effect-free.

## domain/models/trade_plan.py — Plan Data Contracts

Immutable dataclasses used by `ArbBot.build_trade_plan()`:

| Class | Purpose |
|-------|---------|
| `MarketSnapshot` | Captures plan-time market metrics (spot, twap, binance raw/net, signed discrepancy, threshold) |
| `SimulationResult` | Captures simulation outputs and scaled PnL metrics |
| `TradePlanDecision` | Final plan decision (`accepted`, `skip_reason`, market/simulation payload) |

## core/types.py — Shared Value Objects

Frozen dataclasses used across infra/core:

| Class | Fields | Used By |
|-------|--------|---------|
| `TradeInfo` | deposit_returned, paired_returned, realized_price, receipts | `rpcClient`, `bot`, `TradeLogger` |
| `DiscrepancyResult` | is_tradeable, discrepancy_pct (signed) | discrepancy checks |
| `VolatilityCheck` | should_skip, volatility, twap, reason | pre-trade volatility gate |
| `PnLResult` | pnl, pnl_with_gas, pnl_pct, realized_discrepancy_pct | legacy pure pnl flow |
| `OrderPlan` | order_type, quantities, needs_rebalance_first | order split planning |

## core/price_stream.py — Binance WebSocket Feed

### PriceWindow
- Thread-safe deque of `(timestamp, price)`
- `snapshot()` returns a safe copy for calculations

### BinancePriceStream
- aggTrade WebSocket consumer with restart/health checks
- queue -> consumer thread -> `PriceWindow`

## core/volatility.py — Volatility/TWAP Service

`VolatilityService.compute(window_seconds, twap_period, interval=1)`:
1. Read recent ticks
2. Interpolate to 1-second grid
3. Compute log returns
4. Annualize volatility
5. Compute TWAP
6. Return `(volatility, twap)` or `(0, 0)` if insufficient data

## core/scheduler.py — Delay Management

`Scheduler.regular_delay(no_wait, long_wait, short_wait, stop_event)`:
- `no_wait`: 2s
- `long_wait`: `config.long_interval`
- `short_wait`: `config.short_interval`
- default: `config.interval`

`sleep_steped()` chunks sleep and exits early on `stop_event`.

## core/capital_policy.py — Runtime Capital Limits

`CapitalPolicyReader` loads pair targets from JSON and updates `max_deposit_amnt` dynamically:
- target `0` -> trading disabled
- non-zero updates applied when materially changed
- file checked on a timer during bot runtime

## infra/TradeLogger.py — Execution Metrics & CSV

`TradeLogger.log_trade(...)` calculates realized execution metrics and writes CSV logs:
- gas cost in USD
- realized buy/sell prices
- expected vs realized discrepancy
- pnl before/after gas

`last_gas_total_cost` is cached and reused by plan-phase scaling as gas baseline.
