# Core Modules

## core/calculators.py — Pure Functions

Four stateless, side-effect-free functions used by bot.py:

### calculate_discrepancy(pool_price, binance_price, taker_fee) → DiscrepancyResult
```
net_binance = binance_price * (1 - taker_fee)
tradeable = net_binance > pool_price
discrepancy = (net_binance / pool_price - 1) * 100
```

### evaluate_volatility_conditions(volatility, vol_threshold, price, twap, twap_drawdown_limit) → VolatilityCheck
- Skip if `volatility == 0` (no data)
- Skip if `volatility >= vol_threshold` (too volatile)
- Skip if `(price - twap) / price < twap_drawdown_limit` (downtrend)
- Otherwise: ok to trade

### calculate_expected_pnl(deposit_amount, deposit_returned, paired_returned, binance_price, taker_fee, gas_cost, total_value_in_bot) → PnLResult
- Computes pnl, pnl_with_gas, pnl_pct, realized_discrepancy_pct

### plan_orders(paired_needed, paired_available, taker_fee, min_notional, price) → OrderPlan
- `single`: enough Binance inventory
- `split`: partial inventory, two orders
- `wait_then_single`: rebalance first, then single order

## core/types.py — Data Classes

Frozen (immutable) dataclasses:

| Class | Fields | Used By |
|-------|--------|---------|
| `TradeInfo` | deposit_returned, paired_returned, realized_price, receipts | bot.py, TradeLogger |
| `DiscrepancyResult` | is_tradeable, discrepancy_pct | bot.py pre-trade checks |
| `VolatilityCheck` | should_skip, volatility, twap, reason | bot.py pre-trade checks |
| `PnLResult` | pnl, pnl_with_gas, pnl_pct, realized_discrepancy_pct | bot.py simulation |
| `OrderPlan` | order_type, quantities, needs_rebalance_first | bot.py real_trade |

## core/price_stream.py — WebSocket Feed

### PriceWindow
- Thread-safe deque (max 5000 ticks)
- Stores `(timestamp, price)` tuples
- `snapshot()` returns list copy for safe iteration

### BinancePriceStream
- Subscribes to Binance aggTrade WebSocket stream
- Architecture: WebSocket callback → queue → consumer thread → PriceWindow
- `ensure_running()` health-checks and restarts if needed
- Note: Low-volume pairs (e.g., THEUSDT) may have 30-70s between trades

## core/volatility.py — Market Analysis

### VolatilityService.compute(window_seconds, twap_period, interval=1)
1. Gets price window snapshot
2. Filters to recent `window_seconds`
3. Interpolates to 1-second grid (forward-fill gaps)
4. Computes log returns: `diff(log(prices))`
5. Annualized volatility: `std(logrets) * sqrt(365 * 24 * 3600)`
6. TWAP over `twap_period` seconds
7. Returns `(volatility, twap)` or `(0, 0)` if insufficient data

## core/scheduler.py — Delay Management

### Scheduler.regular_delay(no_wait, long_wait, short_wait, stop_event)
| Flag | Delay | When |
|------|-------|------|
| `no_wait` | 2s | After profitable trade |
| `long_wait` | `config.long_interval` (600s) | Bad conditions (high vol, no discrepancy) |
| `short_wait` | `config.short_interval` (50s) | Moderate conditions |
| normal | `config.interval` (60s) | Default |

`sleep_steped()` chunks sleep into 0.1s steps, exits early on `stop_event`.

## core/capital_policy.py — Runtime Limits

### CapitalPolicyReader
- Reads `/shared/capital_targets.json` (or `CAPITAL_TARGETS_PATH` env var)
- Format: `{"THEUSDC": 1500, "THEUSDT": 1000, "SUSDC": 0}`
- Checks file every 60s for changes
- Target = 0: immediate disable (trading halted)
- Target > 0: only update if change > 10%
- `max_deposit_amnt` property reflects current limit

## infra/TradeLogger.py — PnL & Logging

### TradeLogger.log_trade() → no_wait: bool

Calculates comprehensive trade metrics:
- Gas cost: `(gasUsed * gasPrice) / 10^18 * gas_token_price_usd`
- Realized buy/sell prices
- Expected vs realized discrepancy
- PnL with and without gas, in USD and percentage
- Total portfolio value across wallet + Binance

Writes to `trade_logs/trades_{pair}.csv` (20 columns).

`last_gas_total_cost` is cached and used by simulate_trade() to predict next trade's gas impact.
