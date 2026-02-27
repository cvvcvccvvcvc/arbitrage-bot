# CLAUDE.md

## What

Cryptocurrency arbitrage bot. It buys paired token exposure on-chain through an ICHI vault cycle (`deposit -> withdraw`) and sells the paired token on Binance spot. Entry decisions are simulation-driven and use scaled expected PnL after gas.

**Stack:** Python 3, web3.py, python-binance, numpy, loguru, pytest

## Core Principles

### 1) Plan / Action Separation

The codebase is organized around explicit decision/execution boundaries.

- **Pure planning (deterministic, side-effect free):**
  - Trade entry and scaling: `domain/planners/trade.py`
  - Pre-trade/ops planners: `domain/planners/pre_trade.py`, `domain/planners/capital_sync.py`, `domain/planners/gas_topup.py`, `domain/planners/rebalance.py`, `domain/planners/reset_state.py`, `domain/planners/reserve_recovery.py`, `domain/planners/spot_hedge.py`, `domain/planners/lp_unwind.py`, `domain/planners/trade_execution.py`, `domain/planners/volatility_gate.py`, `domain/planners/vault_slots.py`
  - Exchange and RPC adapter planners: `adapters/exchange/binance/planner.py`, `adapters/chain/evm/planner.py`
- **Effectful execution (capital-moving or IO):**
  - Exchange actions: `adapters/exchange/binance/binance_action_service.py`, `adapters/exchange/binance/sell_executor.py`
  - RPC actions: `adapters/chain/evm/rpc_trade_executor.py`, `adapters/chain/evm/rpc_wallet_transfer_executor.py`, `adapters/chain/evm/rpc_approval_executor.py`, `adapters/chain/evm/tx_sender.py`
  - App action services: `app/services/*_action_service.py`
- **Orchestration (workflow wiring):**
  - `app/bot.py` is a runtime shell/composition host
  - Workflow modules live in `app/services/*_orchestrator.py`
  - `step()` delegates to `TradingStepOrchestrator` (`pre-trade -> plan -> optional action`)

### 2) Dependency Inversion via Ports

`ArbBot` depends on protocols, not concrete clients:

- Exchange ports (read/action split): `app/ports/exchange.py`
- RPC ports (read/action split): `app/ports/rpc.py`
- Typed RPC action results: `app/ports/rpc_models.py`

Concrete adapters (`BinanceTradingService`, `rpcClient`) implement these contracts.

### 3) Explicit Typed Contracts

Data transfer between planners/orchestrators/services uses dataclasses instead of ad-hoc dicts where possible.

- Domain models: `domain/models/*.py`
- Exchange models/results: `domain/models/exchange.py`
- RPC action DTOs: `app/ports/rpc_models.py`
- Runtime trade DTOs: `app/models/trade_runtime.py`

### 4) Compatibility Is Explicit and Temporary

Legacy aliases/shims are kept only to avoid breaking older tests and scripts. Canonical runtime interfaces should prefer:

- `ExchangeTradingService` import path (`adapters/exchange/binance/exchange_trading_service.py`)
- `BinanceTradingService` class (instead of `BinanceClient`)
- Strict `ExchangePort` / `RpcPort` usage in app orchestration

## Project Structure

```text
main.py                                  # Entry point
settings/bot_config.py                   # BotConfig + params loader

app/
  bot.py                                 # ArbBot runtime shell and compatibility layer
  composition/bot_runtime_wiring.py      # ArbBot init helpers and service wiring
  models/                                # Runtime DTOs shared by app/adapters
  ports/                                 # Exchange/RPC protocols (dependency inversion)
  services/                              # Orchestrators and action services by use-case
  runners/                               # run_bot, discrepancy checker, fast test runner

domain/
  planners/                              # Pure decision logic by use-case
  models/                                # Immutable dataclasses for planner I/O

adapters/
  config/
    file_capital_policy.py               # File-based runtime capital policy adapter
  market_data/
    price_window.py                      # Thread-safe in-memory tick storage
    binance_price_stream.py              # Binance websocket stream adapter
    volatility_service.py                # Volatility/TWAP service over price window
  exchange/binance/
    BinanceClient.py                     # BinanceTradingService facade (+ alias)
    binance_read_service.py              # Read side (prices/balances/meta)
    binance_action_service.py            # Action side (sell/withdraw/hedge)
    planner.py                           # Pure Binance planners
    binance_executor.py                  # Effectful order execution
    binance_gateway.py                   # Thin python-binance transport wrapper
    sell_executor.py                     # Sell-plan action executor (single/split/wait_then_single)
  chain/evm/
    rpcClient.py                         # Facade/composition root for RPC adapter
    rpc_read_service.py                  # Read side (balances/prices/events)
    rpc_action_service.py                # Composes action executors
    rpc_trade_executor.py                # deposit/withdraw trade flow
    rpc_wallet_transfer_executor.py      # wallet->Binance transfers + policy sync
    rpc_approval_executor.py             # ERC20 approve flow
    rpc_simulation_service.py            # eth_call simulation + vault slot discovery
    planner.py                           # Pure RPC planners
    tx_sender.py                         # nonce retry + inclusion wait + build/sign/send
  observability/
    TradeLogger.py                       # CSV execution metrics and realized PnL

configs/params_{PAIR}.json               # Per-pair runtime parameters
tests/                                   # Unit tests (planner, bot orchestration, adapters, logger)
```

## Runtime Flow (High Level)

1. `app/runners/runner.py` wires config, adapters, stream, scheduler, logger, bot.
2. Market-data stack is built from `adapters/market_data/*`.
3. Runtime capital policy reader is `adapters/config/file_capital_policy.py`.
4. Loop delays are handled by `app/services/loop_scheduler.py`.
5. `ArbBot.run_forever()` delegates loop mechanics to `RunForeverOrchestrator`.
6. `ArbBot.step()` delegates to `TradingStepOrchestrator`.
7. Pre-trade path is handled by `PreTradeOrchestrator` (+ dedicated ops orchestrators/services).
8. Plan path is handled by `TradePlanOrchestrator` (pure decision building + simulation integration).
9. Action path is handled by `TradeExecutionOrchestrator` and `TradeExecutionActionService`.
10. `TradeLogger.log_trade()` writes CSV row and updates gas baseline cache.

## Commands

```bash
pip install -r requirements.txt
python main.py
pytest tests/
pytest tests/test_plan_logic.py tests/test_binance_planner.py tests/test_rpc_planner.py
pytest tests/test_trading_step_orchestrator.py tests/test_trade_plan_orchestrator.py tests/test_trade_execution_orchestrator.py
```

## Configuration

- `.env`: `pair`, API keys/secrets, private key, `{NETWORK}_RPC`, optional `CAPITAL_TARGETS_PATH`
- Pair file: `configs/params_{pair}.json`
- Runtime capital limits can be hot-updated through capital policy JSON

## Detailed Documentation

- [agent_docs/architecture.md](agent_docs/architecture.md) — layers, dependency rules, execution flow
- [agent_docs/trading_logic.md](agent_docs/trading_logic.md) — `ArbBot` shell, orchestrators, and state flow
- [agent_docs/exchange.md](agent_docs/exchange.md) — Binance adapter split (read/action/planner/executor)
- [agent_docs/onchain.md](agent_docs/onchain.md) — RPC adapter split (read/action/planner/simulation/tx)
- [agent_docs/core_modules.md](agent_docs/core_modules.md) — shared modules after `core` removal
- [agent_docs/configuration.md](agent_docs/configuration.md) — runtime config fields and semantics
- [agent_docs/testing.md](agent_docs/testing.md) — test map and execution guidance
- [docs/binance_plan_action_refactor.md](docs/binance_plan_action_refactor.md) — Binance refactor status and final shape
- [docs/rpc_plan_action_refactor.md](docs/rpc_plan_action_refactor.md) — RPC refactor status and final shape
