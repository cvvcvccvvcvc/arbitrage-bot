# Architecture

## Layered Structure

The project is organized into four practical layers plus config:

1. **`domain/`**
- Pure decision logic (`domain/planners/*`) and immutable contracts (`domain/models/*`).
- No API clients, no network calls, no runtime wiring.

2. **`app/`**
- Runtime shell (`app/bot.py`), composition helpers (`app/composition/*`), ports (`app/ports/*`), and use-case orchestration (`app/services/*`).
- Decides *when* to invoke planners/actions, not how Binance/Web3 internals work.

3. **`adapters/`**
- Integrations and side effects (Binance, EVM RPC, logging).
- Split into read/action/planner/executor modules.
  - Includes market-data adapters (`adapters/market_data/*`)
  - Includes config adapters (`adapters/config/*`)

4. **`settings/` + `configs/`**
- Runtime configuration loading and per-pair parameter files.

## Dependency Direction (Current Contract)

- `domain` does not import `app` or `adapters`.
- `app` imports `domain` and `app/ports`.
- `adapters` implement `app/ports` contracts and can depend on `domain`.
- `settings` and `configs` are consumed at wiring time (`app/runners/runner.py`).

`ArbBot` is typed against:

- `RpcPort` from `app/ports/rpc.py`
- `ExchangePort` from `app/ports/exchange.py`

This is the main inversion seam for testability and future exchange/RPC replacement.

## Runtime Wiring

`main.py` -> `app/runners/runner.py`:

- load `BotConfig`
- create market-data services (`PriceWindow`, `BinancePriceStream`, `VolatilityService`)
- create `LoopScheduler`
- create `ExchangeTradingService` (currently aliases Binance implementation)
- create `rpcClient`
- create `TradeLogger`
- construct `ArbBot`
- `ArbBot` delegates startup wiring to `app/composition/bot_runtime_wiring.py`
- enter `run_forever()`

## Trading Loop

`ArbBot.run_forever()` repeatedly calls `step()`:

1. `RunForeverOrchestrator` controls loop, exception handling, and delay policy.
2. `TradingStepOrchestrator` runs one trading step.
3. `PreTradeOrchestrator` runs operational guards.
4. `TradePlanOrchestrator` builds deterministic entry decision.
5. `TradeExecutionOrchestrator` executes action phase only when enabled and accepted.
6. Delay scheduling goes through `LoopScheduler.regular_delay(...)`.

## Plan / Action Matrix

### Trade Entry (core strategy)

- Pure planning:
  - `domain/planners/trade.py`
  - wrapped by `app/services/trade_plan_orchestrator.py`
- Action:
  - `app/services/trade_execution_action_service.py`
  - Binance sell execution via `ExchangeSellPlanExecutor`
  - On-chain trade via RPC action executors

### Pre-Trade and State Recovery

- Pure planners:
  - `domain/planners/pre_trade.py`
  - `domain/planners/volatility_gate.py`
  - `domain/planners/reset_state.py`
  - `domain/planners/reserve_recovery.py`
  - `domain/planners/lp_unwind.py`
  - `domain/planners/spot_hedge.py`
- Action/orchestration:
  - `app/services/pre_trade_orchestrator.py`
  - `app/services/reset_state_action_service.py`
  - `app/services/reserve_state_orchestrator.py`
  - `app/services/lp_unwind_orchestrator.py`
  - `app/services/spot_hedge_orchestrator.py`
  - paired action services in `app/services/*_action_service.py`

### Capital and Gas Operations

- Pure planners:
  - `domain/planners/capital_sync.py`
  - `domain/planners/gas_topup.py`
  - `domain/planners/rebalance.py`
- Action/orchestration:
  - `app/services/capital_sync_orchestrator.py` + `app/services/capital_sync_action_service.py`
  - `app/services/gas_topup_orchestrator.py` + `app/services/gas_topup_action_service.py`
  - `app/services/rebalance_action_service.py`

### Exchange Adapter

- Pure planners: `adapters/exchange/binance/planner.py`
- Effectful execution:
  - `adapters/exchange/binance/binance_executor.py` (market order call)
  - `adapters/exchange/binance/binance_action_service.py` (orchestrates exchange actions)
  - `adapters/exchange/binance/binance_gateway.py` (raw python-binance transport)
- Facade entrypoint: `BinanceTradingService` in `adapters/exchange/binance/BinanceClient.py`

### RPC Adapter

- Pure planners: `adapters/chain/evm/planner.py`
- Effectful execution:
  - `adapters/chain/evm/rpc_trade_executor.py` (deposit/withdraw trade)
  - `adapters/chain/evm/rpc_wallet_transfer_executor.py` (wallet->Binance transfers)
  - `adapters/chain/evm/rpc_approval_executor.py` (approval)
  - `adapters/chain/evm/tx_sender.py` (nonce retry + inclusion wait + tx send)
- Read side: `adapters/chain/evm/rpc_read_service.py`
- Simulation side: `adapters/chain/evm/rpc_simulation_service.py`
- Composition root: `adapters/chain/evm/rpcClient.py`

## Observability Flow

`TradeLogger` (`adapters/observability/TradeLogger.py`) receives:

- `TradeInfo` from RPC trade executor
- `SellExecutionResult` from exchange execution
- `BalanceSnapshot` explicitly collected in `ArbBot`

It computes realized PnL/gas and writes CSV rows.

## Compatibility Aliases (Intentional)

Several modules keep alias paths/classes for legacy tests/imports:

- `BinanceClient` alias -> `BinanceTradingService`
- `adapters/exchange/binance/exchange_trading_service.py` alias -> Binance implementation
- `adapters/exchange/binance/binance_sell_plan_executor.py` alias exports legacy names
- `ArbBot` keeps `BinanceClient`/`binance` property aliases

Canonical new code should use non-legacy names/paths; aliases remain for compatibility only.

## Current Architectural Strengths

- Decision math is isolated in pure planners and covered by focused tests.
- Workflow orchestration is split by use-case into small app services.
- Bot orchestration depends on ports, not concrete client internals.
- Exchange and RPC adapters are split into read/planner/action/executor layers.
- Removed catch-all `core` layer; modules are now placed by responsibility.
- Typed DTOs replaced fragile dict-heavy flows in critical paths.

## Known Remaining Coupling Points

- `app/bot.py` still contains compatibility aliases and lazy getter wiring branches.
- Some adapter methods return legacy dict-shaped payloads for compatibility.
- Shims still exist under Binance module import aliases.
