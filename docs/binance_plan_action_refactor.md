# Binance plan/action refactor (historical)

> Archived implementation record. It explains how the current split was
> reached, but it is not the source of truth for present behavior. Use
> [Exchange adapter](../agent_docs/exchange.md) and
> [Architecture](../agent_docs/architecture.md) for current guidance.

## Goal

Separate decision logic from side effects in exchange integration to improve testability and reduce monolithic client complexity.

## Final Implemented Shape

### Entry Points

- Runtime exchange service: `adapters/exchange/binance/BinanceClient.py`
  - class `BinanceTradingService`
  - legacy alias `BinanceClient`
- Runtime import alias: `adapters/exchange/binance/exchange_trading_service.py`

### Read / Action Split

- Read side: `binance_read_service.py`
- Action side: `binance_action_service.py`

### Planner / Executor / Gateway Split

- Pure planner: `planner.py`
- Effectful order executor: `binance_executor.py`
- Transport wrapper: `binance_gateway.py`

### Sell Plan Executor (bot-side action path)

- `sell_executor.py` (`ExchangeSellPlanExecutor`)
- Called from `ArbBot.real_trade()`
- Supports `single`, `split`, `wait_then_single`
- Includes bounded wait timeout for balance top-up

## What Was Moved to Pure Planning

From mixed action code into deterministic planners:

- Market order request shaping
  - side selection
  - quantity vs `quoteOrderQty`
  - step/precision rounding
- Sell route planning (direct vs additional pair)
- Rebalance withdraw decision
- Policy-sync withdraw decision
- Spot hedge decision

## What Remains Effectful

- API calls (`create_order`, `withdraw`, `get_symbol_ticker`, balances)
- Multi-leg order execution
- Retry/logging behavior around exchange operations

## Typed Contracts Introduced

`domain/models/exchange.py` now provides typed DTOs used across planner/executor layers:

- `SymbolMeta`, `OrderRequest`, `OrderFill`
- `SellRoutePlan`, `SellRouteLeg`
- `SellExecutionResult`
- `WithdrawDecision`, `RebalanceWithdrawDecision`
- `RebalanceWithdrawExecutionResult`, `SpotHedgeSellExecutionResult`

## Behavior Safeguards Added During Refactor

- Non-stable deposit token USD resolution uses fallback chain:
  - `{TOKEN}USDT` -> `{TOKEN}USDC`
- Spot hedge notional is evaluated in USD (not raw deposit units)
- Balance-wait loop in sell executor is bounded by timeout
- Read methods no longer hide cache mutation side effects; explicit refresh methods are used

## Test Coverage Added/Aligned

- `tests/test_binance_planner.py`
- `tests/test_binance_executor.py`
- `tests/test_binance_gateway.py`
- `tests/test_binance_market_sell_route.py`
- `tests/test_binance_spot_hedge_flow.py`
- `tests/test_bot_sell_execution_plan.py`
- `tests/test_client_balance_cache_side_effects.py`

## Compatibility Layer

Legacy import paths/names intentionally preserved:

- `BinanceClient` alias in `BinanceClient.py`
- `binance_trading_service.py` shim
- `exchange_trading_service.py` shim
- `binance_sell_plan_executor.py` shim

This keeps old tests/scripts working while canonical names are used in new code.

## Remaining Work (Optional, Not Required for Current Runtime)

1. Remove compatibility shims after all call sites move to canonical modules.
2. Continue splitting large orchestrator logic in `app/bot.py` into smaller app services.
3. Introduce exchange-agnostic adapter implementation behind `ExchangePort` (Binance is current concrete).
