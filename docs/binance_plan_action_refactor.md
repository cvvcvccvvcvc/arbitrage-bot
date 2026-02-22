# Binance Plan/Action Refactor (Focused Start)

## Scope

This document captures:
- current pain points in the repository (with focus on Binance integration),
- target architecture for deeper `plan / action` separation,
- an incremental migration path with minimal production risk.

Goal: improve testability and predictability without changing trading behavior during migration.

## What Is Good Already

The repository already has a good first seam:
- pure planning math in `domain/planners/trade.py`,
- immutable plan dataclasses in `domain/models/trade_plan.py`,
- orchestration split in `ArbBot.step()` into `build_trade_plan()` and `execute_trade()`.

This is the right direction, but currently only covers entry decisioning (pre-trade), not execution planning.

## Key Pain Points (Current State)

### 1) `BinanceClient` combines multiple responsibilities

`infra/BinanceClient.py` currently includes in one class:
- transport/API calls,
- domain decisions (order side, quantity shaping, routing),
- policy logic (capital sync withdraw decisions),
- execution logic,
- cached state updates for logger.

Result: hard to unit test behavior independently from Binance API.

### 2) Hidden mutable state in getters

`get_balance()` mutates internal fields (`deposit_spot_last`, `paired_spot_last`, `paired_futures_last`).
This makes reads stateful and increases accidental coupling with `TradeLogger` and bot flow.

### 3) Plan logic is embedded in action methods

`market_sell()` and `deal_on_binance()` contain both:
- what should be done (order intent/route/amount shaping),
- doing it (calling `create_order`).

Because of that, there is no pure seam to validate order planning rules (side, qty mode, filters, fees, routing).

### 4) Dict-based contracts instead of typed result models

Execution payloads are returned as ad-hoc dicts (`sold`, `received`, `raw`, `raw1`).
These contracts are not explicit and are fragile across modules.

### 5) Orchestration still has execution planning in `ArbBot.real_trade`

`ArbBot.real_trade()` contains a substantial execution decision tree (single/split/wait/rebalance).
This should be a plan artifact, not orchestration code.

### 6) Cross-module coupling through runtime cache

`TradeLogger` depends on `binanceClient.*_last` and `rpcClient.paired_last`, creating implicit dependencies and ordering constraints.

### 7) Test coverage asymmetry

Pure plan math is tested well.
Execution planning for Binance is mostly not covered by pure tests and is entangled with runtime side effects.

## Target State (How It Should Look)

### Design principle

For each integration boundary:
- **Planner (pure):** decides what to do,
- **Executor (effectful):** performs API calls,
- **Gateway (effectful):** raw transport wrapper,
- **DTOs/value objects:** explicit typed contracts.

### Binance target split

1. **Pure planning layer** (`adapters/exchange/binance/planner.py`)
- order side determination,
- qty/quoteOrderQty shaping from filters,
- multi-leg route plan (`direct` or `main+additional`),
- policy decisions (capital sync withdraw decision object),
- hedge delta decision (sell spot if needed).

2. **Transport gateway** (`infra/binance_gateway.py`)
- thin wrapper over python-binance API:
  - `get_symbol_ticker`, `get_asset_balance`, `get_symbol_info`,
  - `create_order`, `withdraw`, `futures_position_information`, etc.

3. **Executor layer** (`infra/binance_executor.py`)
- takes planner outputs and performs action sequence,
- normalizes raw responses into typed fills.

4. **Thin facade** (`infra/BinanceClient.py`)
- composes planner + gateway + executor,
- keeps backward-compatible public interface during migration,
- gradually shrinks to an adapter/facade.

## Proposed New Contracts

### New value objects (pure)

- `SymbolMeta(base_asset, quote_asset, step_size, quote_precision, min_notional)`
- `OrderIntent(symbol, asset_to_sell, amount_to_sell)`
- `OrderRequest(symbol, side, quantity=None, quote_order_qty=None)`
- `OrderFill(sold, received, sold_asset, received_asset, raw)`
- `SellRoutePlan(legs: list[OrderIntent], fee_model)`
- `WithdrawDecision(action, reason, token_amount, usd_amount)`

These objects replace implicit dict contracts and isolate decision math for tests.

## Repository Structure Improvement (Incremental)

Without a big-bang move, add modules first:

- `domain/models/exchange.py`
- `adapters/exchange/binance/planner.py`
- `infra/binance_gateway.py`
- `infra/binance_executor.py`
- `tests/test_binance_planner.py`
- `tests/test_binance_executor.py` (mocked gateway)

Then reduce logic in:
- `infra/BinanceClient.py`,
- `infra/bot.py` (`real_trade` decision tree).

## Migration Plan (Safe, No Behavior Drift)

### Phase A: Extract pure planning with no behavior changes

- Move order-side + qty shaping + withdraw policy decision into pure planner functions.
- Keep current `BinanceClient` public methods and wire them to planner.
- Add unit tests for extracted planner.

### Phase B: Introduce gateway and executor

- Add `BinanceGateway` for raw API calls.
- Move effectful order execution to executor.
- Keep `BinanceClient` facade for compatibility.

### Phase C: Move split/wait sell planning out of `ArbBot.real_trade`

- Build explicit `SellExecutionPlan` before actions.
- `real_trade` becomes: get trade output -> build sell plan -> execute plan.

### Phase D: Remove mutable caches from getters

- Replace implicit `*_last` updates with explicit snapshots passed to logger.

### Phase E: Cleanup and strict typing

- Convert dict outputs to typed models end-to-end.
- Remove obsolete branches/comments/constants.

## First Practical Slice To Implement Next

Start with one minimal high-value extraction:

1. Extract from `BinanceClient.deal_on_binance` pure function:
- input: `SymbolMeta + OrderIntent`,
- output: `OrderRequest + expected asset mapping`.

2. Extract from `withdraw_token_for_policy_sync` pure decision function:
- input: balances/prices/thresholds,
- output: `WithdrawDecision`.

3. Add deterministic unit tests for both planners.

Why this slice:
- directly reduces Binance class complexity,
- no API behavior change,
- creates reusable plan/action seam for further refactor.

## Non-Goals For First Iteration

- No strategy logic changes,
- No threshold tuning,
- No behavior change in real trading flow,
- No renaming wave across all configs yet.

## Acceptance Criteria

- Existing tests keep passing.
- New planner tests cover side/quantity/routing/withdraw decisions.
- `BinanceClient` method bodies become thinner and mostly orchestration.
- No change in runtime external behavior.

## Current Progress

- Done: extracted pure Binance planner + typed value objects:
  - `adapters/exchange/binance/planner.py`
  - `domain/models/exchange.py`
- Done: `BinanceClient.deal_on_binance()` now builds `OrderRequest` via planner.
- Done: `BinanceClient.withdraw_token_for_policy_sync()` now uses pure `WithdrawDecision`.
- Done: `ArbBot.real_trade()` now delegates sell planning/execution to `infra/sell_executor.py` (which uses `plan_orders`).
- Done: execution action extracted to `infra/binance_executor.py` and wired into `BinanceClient`.
- Done: transport calls extracted to `infra/binance_gateway.py`; `BinanceClient` now uses gateway instead of raw client calls.
- Done: paired-sell action flow extracted from `ArbBot` into `infra/sell_executor.py`.
- Done: removed fallback path to raw `self.client` in `BinanceClient.withdraw_asset()`; gateway is the only transport path.
- Done: removed balance getter side effects:
  - `BinanceClient.get_balance()` no longer mutates `*_last` fields,
  - `rpcClient.get_balance('paired')` no longer mutates `paired_last`,
  - explicit refresh hooks are used before trade logging.
- Done: explicit logging contract introduced:
  - `BalanceSnapshot` value object in `core/types.py`,
  - `ArbBot` now passes `balance_snapshot` into `TradeLogger.log_trade(...)`.
- Done: new tests:
  - `tests/test_binance_planner.py`
  - `tests/test_binance_gateway.py`
  - `tests/test_binance_executor.py`
  - `tests/test_bot_sell_execution_plan.py`
  - `tests/test_client_balance_cache_side_effects.py`
