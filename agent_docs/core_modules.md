# Core Modules

This document covers shared primitives in `core/` and the adjacent pure-planning modules in `domain/`.

## `core/calculators.py`

Deterministic helper functions.

### `calculate_discrepancy(pool_price, binance_price, taker_fee)`

- Computes **signed** discrepancy in percent using net Binance price.
- Positive discrepancy means exchange sell is better than on-chain buy price.

### `evaluate_volatility_conditions(...)`

- Returns `VolatilityCheck(should_skip, reason, ...)`.
- Gate reasons: `no_data`, `high_vol`, `downtrend`, `ok`.

### `calculate_expected_pnl(...)`

- Legacy pure PnL helper retained for compatibility/tests.

### `plan_orders(...)`

- Pure sell execution planning helper.
- Produces `OrderPlan` with `order_type` in:
  - `single`
  - `split`
  - `wait_then_single`

Used by `ExchangeSellPlanExecutor`.

## `core/types.py`

Shared immutable dataclasses:

- `TradeInfo` — on-chain trade outputs + receipts
- `DiscrepancyResult` — signed discrepancy and tradeability flag
- `VolatilityCheck` — pre-trade guard result
- `PnLResult` — legacy PnL result type
- `OrderPlan` — sell execution plan result
- `BalanceSnapshot` — explicit trade-time balances for `TradeLogger`

## `core/price_stream.py`

### `PriceWindow`

- Thread-safe deque of `(timestamp, price)` ticks.
- `snapshot()` returns safe copy for calculations.

### `BinancePriceStream`

- Uses python-binance aggTrade websocket.
- Pushes messages to queue, consumes in dedicated thread, stores normalized price ticks.
- Supports `start()`, `stop()`, `ensure_running()`.

## `core/volatility.py`

`VolatilityService.compute(window_seconds, twap_period, interval=1)`:

1. Reads tick snapshot
2. Interpolates onto regular time grid
3. Computes log-return volatility (annualized)
4. Computes TWAP for requested period
5. Returns `(volatility, twap)`

Returns `(0.0, 0.0)` on insufficient data.

## `core/scheduler.py`

- `sleep_steped(seconds, stop_event)` — interruptible sleep in small chunks.
- `regular_delay(no_wait, long_wait, short_wait, stop_event)` — selects delay branch from bot state flags.

## `core/capital_policy.py`

`CapitalPolicyReader` hot-reloads per-pair capital limits from JSON.

- Supports dynamic runtime updates without bot restart.
- Immediate apply when target is `0`.
- Applies non-zero updates only when change exceeds threshold (10%).

## Why `core/` Is Small

`core/` is intentionally a narrow shared-utility layer:

- reusable math helpers
- shared runtime types
- stream/scheduler/policy utilities

Use-case decision logic should live in `domain/planners/*`, not in `core/`.

## Domain Pure Planning Modules (Primary Decision Layer)

Although outside `core/`, these modules are the main pure logic surface for testability.

### Strategy Entry

- `domain/planners/trade.py`
- `domain/models/trade_plan.py`

### Pre-Trade and Runtime Guards

- `domain/planners/pre_trade.py`
- `domain/planners/volatility_gate.py`
- `domain/planners/vault_slots.py`
- `domain/models/pre_trade.py`
- `domain/models/volatility_gate.py`
- `domain/models/vault_slots.py`

### Capital and Maintenance Operations

- `domain/planners/capital_sync.py`
- `domain/planners/gas_topup.py`
- `domain/planners/rebalance.py`
- `domain/planners/reset_state.py`
- `domain/planners/reserve_recovery.py`
- `domain/planners/lp_unwind.py`
- `domain/planners/spot_hedge.py`
- `domain/planners/trade_execution.py`
- matching contracts in `domain/models/*.py`

### Exchange/RPC Adapter Pure Planning

- Exchange pure planner: `adapters/exchange/binance/planner.py`
- RPC pure planner: `adapters/chain/evm/planner.py`
- RPC planner models: `adapters/chain/evm/models.py`

## Ports (Application Contracts)

`app/ports` defines dependency inversion boundaries used by orchestrators and tests:

- `app/ports/exchange.py` (`ExchangeReadPort`, `ExchangeActionPort`, `ExchangePort`)
- `app/ports/rpc.py` (`RpcReadPort`, `RpcActionPort`, `RpcPort`)
- `app/ports/rpc_models.py` (typed RPC action results)

These contracts keep orchestration testable with mocks and adapters swappable.
