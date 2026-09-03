# Repository guidance for coding agents

## System purpose

This repository runs a capital-moving cryptocurrency arbitrage bot. It obtains
paired exposure through an ICHI vault `deposit -> withdraw` cycle and sells the
paired token on Binance Spot. Entry decisions use simulated, scaled PnL after
gas.

Treat transaction construction, order execution, withdrawals, capital sync,
addressing, units, and token routing as safety-critical code.

## Architectural constraints

- Keep decisions deterministic and side-effect free in `domain/planners/`.
- Keep external IO and capital-moving behavior in adapters or app action
  services.
- Keep workflow ordering in `app/services/*_orchestrator.py`.
- Keep `app/bot.py` as the runtime shell and compatibility surface, not the
  default home for new business logic.
- Depend on `app/ports/` protocols from orchestration; concrete Binance and EVM
  clients belong in `adapters/`.
- Pass typed dataclasses across planner/orchestrator boundaries rather than
  introducing ad-hoc dictionaries.
- Preserve explicit plan/action separation. A planner must never submit an
  order, transaction, transfer, or withdrawal.
- Compatibility aliases are temporary. New code must use
  `ExchangeTradingService`, `BinanceTradingService`, `ExchangePort`, and
  `RpcPort` rather than extending legacy names.

See [Architecture](docs/engineering/architecture.md) and
[Trading runtime](docs/engineering/trading_logic.md) for the actual dependency and
execution flow.

## Engineering method

1. Read the current code and only the relevant document before proposing a
   change. Distinguish measured current behavior from assumptions.
2. Choose the smallest complete change that satisfies the current use case.
   Prefer simplifying an existing path over adding a parallel path or flag.
3. Preserve amounts in base units at chain boundaries and make conversions
   explicit.
4. Fail with a concrete message on invalid inputs, mismatched contracts, or
   empty results. Never convert a wiring error into a smaller successful
   dataset or a silent no-op.
5. Keep waits bounded and stop-aware; long waits must continue capital-policy
   checks when appropriate.
6. Add or update the narrowest relevant tests, then run the complete suite for
   changes that can affect runtime behavior.
7. Review the final diff for unnecessary branching, duplicated data, stale
   documentation, and unrelated changes.
8. Keep the repository root clean. Generated files, logs, and runtime state
   belong in ignored directories.

## Commits

- Commit a finished, narrow, verified change with one coherent purpose.
  Stage only its files and name the user-facing outcome.
- Check `git status` before every commit and never include unrelated changes.
- This is a single-maintainer repository. After a verified commit, push the
  current branch directly to origin. Do not create pull requests.
- Do not auto-commit broad exploration or partially validated cross-cutting
  work; report its state instead.
- Never commit `.env`, keys, runtime logs, shared policy state, generated
  datasets, reports, charts, or notebook outputs.
- Never run destructive Git operations without explicit written approval.

## Canonical documentation

Read [docs/README.md](docs/README.md) first, then only the guide relevant to the
change. Current behavior is documented in `README.md` and `docs/`.

When code and documentation disagree, verify behavior in code and tests, then
update the canonical document in the same change. Do not add a second account
of the same subsystem.

## Commands

```bash
pip install -r requirements-dev.txt
python main.py
pytest tests/
pytest tests/test_plan_logic.py tests/test_binance_planner.py tests/test_rpc_planner.py
pytest tests/test_trading_step_orchestrator.py tests/test_trade_plan_orchestrator.py tests/test_trade_execution_orchestrator.py
```

## Main paths

```text
main.py
settings/bot_config.py
app/bot.py
app/composition/bot_runtime_wiring.py
app/ports/
app/services/
domain/models/
domain/planners/
adapters/exchange/binance/
adapters/chain/evm/
adapters/market_data/
adapters/observability/
configs/params_{PAIR}.json
tests/
```

## Progressive disclosure

- `README.md` — product scope, first run, safety warnings.
- `docs/README.md` — documentation index and sources of truth.
- `docs/operations.md` — live deployment, preflight, rollback.
- `../capital-manager/docs/capital-policy-contract.md` — manager-owned shared-file contract.
- `docs/engineering/architecture.md` — layers, dependencies, module placement.
- `docs/engineering/trading_logic.md` — runtime ordering and state transitions.
- `docs/engineering/configuration.md` — environment variables and pair JSON fields.
- `docs/engineering/exchange.md` — Binance adapter contract and sell routes.
- `docs/engineering/onchain.md` — EVM adapter, transactions, and simulation.
- `docs/engineering/testing.md` — verification strategy and targeted commands.
