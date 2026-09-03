# Module placement

Use this guide when adding behavior or untangling legacy code. The goal is not
to create a file for every function; it is to keep one clear owner for each
kind of responsibility.

## Placement table

| New behavior | Preferred location | Example |
| --- | --- | --- |
| Deterministic calculation or branch | `domain/planners/` | decide whether a capital delta crosses the deadband |
| Immutable input/output contract for a planner | `domain/models/` | `CapitalSyncSnapshot`, `TradePlanDecision` |
| Exchange capability needed by orchestration | `app/ports/exchange.py` | read balance, execute sell plan |
| RPC capability needed by orchestration | `app/ports/rpc.py` | read token balance, submit trade |
| Use-case ordering | `app/services/*_orchestrator.py` | pre-trade checks, reset sequence |
| Use-case side effects spanning one adapter | `app/services/*_action_service.py` | collect balances after execution |
| python-binance translation or exchange IO | `adapters/exchange/binance/` | order placement, filters, withdrawal |
| Web3 translation or chain IO | `adapters/chain/evm/` | simulation, transaction send, receipt parsing |
| Environment/file-backed policy | `adapters/config/` | capital target reader |
| Metrics or append-only operational output | `adapters/observability/` | trade CSV, deposit-ratio JSONL |
| Process startup or signal handling | `app/runners/` | production runner |
| Concrete dependency construction | `app/composition/` | bot runtime wiring |
| Manual operator/research utility | `scripts/` | balance report, vault discovery |

## Decision checklist

Before adding a module, ask:

1. Can its result be computed only from explicit inputs? Put it in a planner.
2. Does it contact a network, read the environment, touch a file, sleep, or move
   capital? It belongs in an adapter or action service.
3. Is it coordinating several already-defined operations? It is an
   orchestrator.
4. Is a vendor response leaking upward? Translate it to an internal model at
   the adapter boundary.
5. Does an existing module already own the concept? Extend or simplify that
   owner rather than adding a parallel abstraction.

## `app/bot.py`

`ArbBot` still contains compatibility methods and runtime state from earlier
versions. That does not make it the default destination for new logic.

Add to `ArbBot` only when the behavior is genuinely part of the shell:

- exposing a stable delegation point;
- holding process-lifetime state;
- adapting a legacy caller to a canonical service.

Put new calculations, IO, and multi-step workflows in their owning layers and
wire them through composition.

## Shared utility rule

There is no generic `core/` or `utils/` dumping ground. A helper should live
next to its owner until at least two real consumers require a neutral home.
Then choose a name that describes the concept, not its generic shape. For
example, decimal token conversion belongs near chain/runtime models; a Binance
quantity normalizer belongs in the Binance adapter.

## Scripts are outside the runtime

Files in `scripts/` may import production modules, but production modules must
not import scripts. A script that becomes scheduled, stateful, or operationally
critical should become a separately owned service or an app runner with tests.
The `capital_manager` has crossed that boundary and is intentionally being
separated; see [Capital manager boundary](../docs/capital-manager.md).
