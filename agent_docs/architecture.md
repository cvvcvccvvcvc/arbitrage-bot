# Architecture

## Scope

The service executes one strategy: acquire paired-token exposure through an
ICHI vault `deposit -> withdraw` cycle, then sell that paired output on Binance
Spot. It also keeps deposit capital near an externally supplied target and
contains recovery workflows for operationally inconsistent balances.

The architecture is designed around one safety boundary:

> A decision can be calculated without moving capital. Moving capital requires
> a separate, explicit action path.

This guide describes current ownership and dependency rules. Runtime ordering
is in [Trading runtime](trading_logic.md); adapter details are in
[Exchange adapter](exchange.md) and [On-chain adapter](onchain.md).

## Dependency direction

```text
main.py
  -> app/runners/runner.py
       -> app/composition/
       -> app/services/ --------------------+
       -> app/bot.py                         |
                                             v
domain/models/ <----- domain/planners/   app/ports/
      ^                     ^                 ^
      |                     |                 |
      +---------------- adapters/ ------------+
```

The important rules are:

- `domain/` has no exchange, RPC, file, environment, logging, or sleep effects.
- `app/services/` owns use-case sequencing and calls dependencies through
  narrow contracts or injected callbacks.
- `app/ports/` defines what orchestration needs from exchange and RPC systems.
- `adapters/` implement those contracts and own vendor APIs, Web3 calls, files,
  streams, and logging sinks.
- composition creates concrete objects; business code does not create vendor
  clients opportunistically.

Imports are not mechanically enforced, so reviews and tests must preserve these
boundaries.

## Layer responsibilities

| Layer | Owns | Must not own |
| --- | --- | --- |
| `domain/models/` | immutable snapshots, plans, decisions, result values | IO clients, environment lookup, sleeps |
| `domain/planners/` | deterministic calculations and branching | logging as control flow, network calls, mutations outside return values |
| `app/ports/` | exchange/RPC read and action protocols, RPC result DTOs | concrete Binance or Web3 behavior |
| `app/services/` | workflow ordering, error mapping, action services | low-level transport details |
| `app/models/` | runtime DTOs shared across app and adapters | vendor response objects |
| `app/composition/` | construction and wiring | trading decisions |
| `adapters/` | external systems and translations to internal contracts | cross-use-case orchestration |
| `app/runners/` | process startup, signals, loop entry | strategy rules |
| `app/bot.py` | runtime state, compatibility facade, delegation | new planner logic when an existing layer can own it |

Use [Module placement](module_placement.md) for concrete placement examples.

## Runtime composition

`main.py` calls `app.runners.runner.run_bot()`. The runner:

1. loads one `BotConfig` selected by `.env`;
2. constructs the in-memory price window and Binance price stream;
3. constructs volatility and loop-scheduling services;
4. constructs the Binance facade (`ExchangeTradingService`);
5. constructs the EVM facade (`rpcClient`);
6. constructs `TradeLogger` and `ArbBot`;
7. installs `SIGINT`/`SIGTERM` handlers;
8. enters `ArbBot.run_forever()`.

`ArbBot` is a composition host and stateful shell. Its `step()` delegates to
`TradingStepOrchestrator`; its loop delegates to `RunForeverOrchestrator`.
Dedicated orchestrators own pre-trade checks, planning, trade execution,
capital sync, reset/recovery, gas top-up, hedging, and LP unwind.

`app/composition/bot_runtime_wiring.py` eagerly attaches the normal runtime
services. Several `_get_*` methods in `ArbBot` also lazily repair or replace
dependencies to support older tests and scripts. That compatibility behavior is
not the preferred pattern for new code.

## Plan and action separation

Pure planners return typed intent:

```text
snapshot/input -> domain planner -> plan/decision
                                      |
                                      v
                         orchestrator chooses whether
                                      |
                                      v
                         action service / adapter effect
```

Representative planners:

- entry math and PnL gates: `domain/planners/trade.py`;
- capital reconciliation: `domain/planners/capital_sync.py`;
- pre-trade guards: `domain/planners/pre_trade.py`;
- sell mode selection: `adapters/exchange/binance/planner.py`;
- transaction/recovery choices: `domain/planners/*` and
  `adapters/chain/evm/planner.py`.

Representative action paths:

- Binance orders and withdrawals:
  `adapters/exchange/binance/binance_action_service.py`;
- on-chain deposit/withdraw: `adapters/chain/evm/rpc_trade_executor.py`;
- transaction build/sign/send: `adapters/chain/evm/tx_sender.py`;
- use-case effects and logging: `app/services/*_action_service.py`.

A planner may decide *what* should happen but cannot call a client, wait for a
receipt, sleep, write a file, or modify runtime state.

## Ports and adapter facades

`app/ports/exchange.py` separates exchange reads from exchange actions.
`app/ports/rpc.py` does the same for chain reads and chain actions. The composed
`ExchangePort` and `RpcPort` protocols describe the runtime dependency surface.

The concrete facades are deliberately thin composition points:

- `BinanceTradingService` composes Binance read and action services;
- `ExchangeTradingService` is the canonical import path for that facade;
- `rpcClient` composes `RpcReadService` and `RpcActionService`.

Vendor objects should be translated at the adapter boundary. App and domain
code should receive internal dataclasses or primitive values with documented
units, not raw python-binance/Web3 responses.

## Typed contracts and units

Contracts are grouped by purpose:

- `domain/models/` — planner inputs and outputs;
- `domain/models/exchange.py` — sell plans and execution results;
- `app/ports/rpc_models.py` — RPC action results;
- `app/models/trade_runtime.py` — execution and balance snapshots;
- `app/models/deposit_ratio.py` — deposit-ratio observations.

On-chain amounts remain integers in token base units at the RPC boundary.
Human-readable token amounts are floats only after explicit decimal conversion.
USD values and percentages must be named with `_usd`, `_pct`, or an equally
clear suffix. Do not infer units from context.

## Mutable state

The main process keeps a small amount of mutable runtime state:

- loop flags: `no_wait`, `short_wait`, `long_wait`;
- `balance_state`, used to trigger reset/recovery;
- latest volatility and TWAP values;
- discovered ICHI storage slots for simulation;
- last measured gas cost in `TradeLogger`;
- the hot-reloaded maximum deposit target.

Persistent mutable files are operational state, not source:

- capital policy JSON;
- deposit-ratio JSONL;
- optional trade CSVs;
- local logs and generated artifacts.

Their locations and failure behavior are documented in
[Server operations](../docs/operations.md).

## Compatibility surface

Legacy names remain because tests and operator scripts historically imported
them:

- `BinanceClient` aliases `BinanceTradingService`;
- `rpcClient` retains its historical class/module spelling;
- `ArbBot` exposes forwarding methods and lazy `_get_*` helpers.

Compatibility is explicit debt, not a model to copy. New code should import
`ExchangeTradingService`, target `ExchangePort`/`RpcPort`, and place workflow
logic in a dedicated service. Remove a shim only after searching scripts and
tests for consumers and providing a focused migration.

## Known architectural constraints

- `RpcReadService.get_price()` supports the current Algebra-style pool ABI by
  calling `globalState()[0]`; it is not a generic AMM price reader.
- The volatility stack exists, but every tracked pair currently bypasses it.
- The Dockerfile is a minimal Python 3.11 process image, not a complete
  production platform: supervision, secret injection, mounts, health checks,
  and rollback are deployment responsibilities.
- Capital allocation policy belongs to a separate service. The bot is only a
  consumer and executor of the JSON target contract.
