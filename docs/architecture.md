# Architecture

Read this when placing modules, changing dependencies, ports, composition, or
typed boundaries.

The service executes one strategy: acquire paired-token exposure through an
ICHI vault `deposit -> withdraw` cycle, then sell that paired output on Binance
Spot. It also keeps deposit capital near an externally supplied target and
contains recovery workflows for operationally inconsistent balances.

The architecture is designed around one safety boundary:

> A decision can be calculated without moving capital. Moving capital requires
> a separate, explicit action path.

Runtime ordering is in [Trading runtime](trading_logic.md); adapter details are in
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

## Runtime composition

`main.py` enters `app.runners.runner.run_bot()`. The runner loads one
`BotConfig`, constructs the market-data, scheduling, Binance, EVM, logging, and
bot objects, installs signal handlers, and enters `ArbBot.run_forever()`.

`ArbBot` is the stateful shell. `app/composition/bot_runtime_wiring.py` attaches
normal services; `TradingStepOrchestrator` and `RunForeverOrchestrator` own the
step and loop. Lazy `_get_*` repair remains only for compatibility with older
tests and scripts.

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

Planner inputs and outputs live in `domain/models/`; decisions live in
`domain/planners/` and adapter-specific planners. Effects live in
`app/services/*_action_service.py` or an adapter executor. A planner cannot call
a client, wait, write a file, or mutate runtime state.

## Ports and adapter facades

`app/ports/exchange.py` and `app/ports/rpc.py` separate read and action
capabilities. The composed `ExchangePort` and `RpcPort` define the runtime
surface. `ExchangeTradingService` is the canonical Binance facade import;
`rpcClient` is the historical EVM facade name. Translate vendor objects at the
adapter boundary into internal dataclasses or primitives with explicit units.

## Typed contracts and units

Contracts are grouped by purpose: planner models in `domain/models/`, RPC
action results in `app/ports/rpc_models.py`, and runtime/observation DTOs in
`app/models/`.

On-chain amounts remain integers in token base units at the RPC boundary.
Human-readable token amounts are floats only after explicit decimal conversion.
USD values and percentages must be named with `_usd`, `_pct`, or an equally
clear suffix. Do not infer units from context.

## Mutable state

The process retains loop flags, `balance_state`, volatility/TWAP values,
discovered simulation slots, the last gas baseline, and the hot-reloaded capital
target. Policy JSON, ratio JSONL, optional trade CSVs, logs, and artifacts are
operational state, not source; see [Server operations](operations.md).

## Module placement

Use this section when adding behavior or untangling legacy code. The goal is
to keep one clear owner for each kind of responsibility.

| New behavior | Preferred location | Example |
| --- | --- | --- |
| Deterministic decision and its contract | `domain/planners/`, `domain/models/` | capital deadband decision |
| External capability needed by orchestration | `app/ports/exchange.py`, `app/ports/rpc.py` | read balance, submit trade |
| Use-case ordering | `app/services/*_orchestrator.py` | pre-trade checks, reset sequence |
| Use-case side effects spanning one adapter | `app/services/*_action_service.py` | collect balances after execution |
| Vendor translation or IO | `adapters/exchange/binance/`, `adapters/chain/evm/` | order placement, transaction send |
| Environment/file-backed policy | `adapters/config/` | capital target reader |
| Metrics or append-only operational output | `adapters/observability/` | trade CSV, deposit-ratio JSONL |
| Process startup or signal handling | `app/runners/` | production runner |
| Concrete dependency construction | `app/composition/` | bot runtime wiring |
| Manual read-only operator utility | `scripts/` | consolidated balance report |

Before adding a module, ask:

1. Can its result be computed only from explicit inputs? Put it in a planner.
2. Does it contact a network, read the environment, touch a file, sleep, or move
   capital? It belongs in an adapter or action service.
3. Is it coordinating several already-defined operations? It is an
   orchestrator.
4. Does an existing module already own the concept? Extend or simplify that
   owner rather than adding a parallel abstraction.

`app/bot.py` accepts only shell responsibilities: stable delegation,
process-lifetime state, or legacy adaptation. Keep helpers beside their owner;
do not create a generic `core/` or `utils/` dumping ground. `scripts/` may import
production code, but production code must not import scripts.

## Compatibility surface

`BinanceClient`, `rpcClient`, and `ArbBot` forwarding/lazy helpers remain for
older consumers. New code imports `ExchangeTradingService`, targets
`ExchangePort`/`RpcPort`, and places workflow logic in a dedicated service.

Compatibility RPC action names remain on the adapter, but are not required by
`RpcPort`; application code calls the explicit `execute_*` methods.

## Known architectural constraints

- `RpcReadService.get_price()` supports the current Algebra-style pool ABI by
  calling `globalState()[0]`; it is not a generic AMM price reader.
- The volatility stack exists, but every tracked pair currently bypasses it.
- The Dockerfile is a minimal Python 3.11 process image, not a complete
  production platform: supervision, secret injection, mounts, health checks,
  and rollback are deployment responsibilities.
- Capital allocation policy belongs to a separate service. The bot is only a
  consumer and executor of the JSON target contract.
