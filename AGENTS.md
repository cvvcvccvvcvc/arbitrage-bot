# Repository guidance for coding agents

## System purpose

This repository runs a capital-moving cryptocurrency arbitrage bot. It obtains
paired exposure through an ICHI vault `deposit -> withdraw` cycle and sells the
paired token on Binance Spot. Entry decisions use simulated, scaled PnL after
gas.

Treat transaction construction, order execution, withdrawals, capital sync,
addressing, units, and token routing as safety-critical code.

## Canonical documentation

Read [docs/README.md](docs/README.md) first, then only the guide relevant to the
change. Current behavior is documented in `README.md`, `agent_docs/`,
`docs/operations.md`, and `docs/capital-manager.md`. Files explicitly marked
historical or research are context, not architectural authority.

When code and documentation disagree, verify behavior in code and tests, then
update the canonical document in the same change. Do not add a second account
of the same subsystem.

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

See [Architecture](agent_docs/architecture.md) and
[Trading runtime](agent_docs/trading_logic.md) for the actual dependency and
execution flow.

## Change discipline

1. Identify the owning layer and existing typed contract.
2. Prefer simplifying an existing path over adding a parallel path or flag.
3. Preserve amounts in base units at chain boundaries and make conversions
   explicit.
4. Keep waits bounded and stop-aware; long waits must continue capital-policy
   checks when appropriate.
5. Add or update the narrowest relevant tests, then run the complete suite for
   changes that can affect runtime behavior.
6. Never commit `.env`, keys, runtime logs, shared policy state, generated
   datasets, reports, charts, or notebook outputs.

Do not casually generalize `RpcReadService.get_price()`: the current
implementation expects an Algebra-style pool exposing `globalState()`.

## Commands

```bash
pip install -r requirements.txt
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
