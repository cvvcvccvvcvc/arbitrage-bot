# Shared Modules (After `core` Removal)

The legacy `core/` folder is removed. Shared logic is now split by responsibility into `domain/`, `app/`, and `adapters/`.

## Where Former `core/*` Code Lives

### Runtime Trade DTOs

- `app/models/trade_runtime.py`
  - `TradeInfo`
  - `BalanceSnapshot`

These DTOs are used by orchestration, RPC trade execution, and `TradeLogger`.

### Sell Execution Planning (Pure)

- `domain/planners/sell_execution.py`
- `domain/models/sell_execution.py`

`plan_orders(...)` now lives in domain planner layer and returns typed `OrderPlan`.

### Volatility Gate Conditions (Pure)

- `domain/planners/volatility_conditions.py`
- `domain/models/volatility_gate.py`

`evaluate_volatility_conditions(...)` is now a domain planner decision.

### Volatility/TWAP Metrics (Pure + Service Wrapper)

- Pure math: `domain/planners/volatility_metrics.py`
- Runtime wrapper: `adapters/market_data/volatility_service.py`

`VolatilityService.compute(...)` now delegates to pure metric planner.

### Market Data Stream/Window (Effectful Adapter Layer)

- `adapters/market_data/price_window.py` (`PriceWindow`)
- `adapters/market_data/binance_price_stream.py` (`BinancePriceStream`)

Binance websocket handling is adapter-specific and no longer sits in a generic core layer.

### Loop Delay Selection and Sleep

- Pure planner: `domain/planners/loop_delay.py`
- Typed plan: `domain/models/loop_delay.py`
- Action service: `app/services/loop_scheduler.py`

Delay strategy and sleeping are separated into plan/action parts.

### Runtime Capital Policy

- Pure decision planner: `domain/planners/capital_policy.py`
- Typed decision model: `domain/models/capital_policy.py`
- File adapter: `adapters/config/file_capital_policy.py`

This replaces `core/capital_policy.py` and keeps file IO in adapter layer.

## Domain Pure Modules (Main Testability Surface)

- Strategy entry: `domain/planners/trade.py`, `domain/models/trade_plan.py`
- Pre-trade ops: `domain/planners/pre_trade.py`, `domain/planners/volatility_gate.py`, `domain/planners/vault_slots.py`
- Operational planners: `domain/planners/capital_sync.py`, `domain/planners/gas_topup.py`, `domain/planners/rebalance.py`, `domain/planners/reset_state.py`, `domain/planners/reserve_recovery.py`, `domain/planners/lp_unwind.py`, `domain/planners/spot_hedge.py`, `domain/planners/trade_execution.py`

## Ports (App Contracts)

- `app/ports/exchange.py`
- `app/ports/rpc.py`
- `app/ports/rpc_models.py`

These boundaries keep orchestrators testable with mocks and adapters swappable.

