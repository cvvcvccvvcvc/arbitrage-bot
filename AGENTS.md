# Repository guidance for coding agents

## Purpose and safety

This repository runs a capital-moving cryptocurrency arbitrage bot. It obtains
paired exposure through an ICHI vault `deposit -> withdraw` cycle and sells the
paired token on Binance Spot. Entry uses simulated, scaled PnL after gas.

Treat transactions, orders, withdrawals, capital sync, addresses, units, and
token routing as safety-critical.

## Architecture invariants

- Keep deterministic decisions in `domain/planners/` and their typed contracts
  in `domain/models/`.
- Keep workflow order in `app/services/*_orchestrator.py`; effects spanning a
  use case belong in `*_action_service.py`.
- Orchestration depends on `app/ports/`; Binance, Web3, files, streams, and logs
  belong in `adapters/`.
- A planner never submits an order, transaction, transfer, or withdrawal.
- Keep `app/bot.py` as the runtime shell and compatibility surface.
- Use `ExchangeTradingService`, `BinanceTradingService`, `ExchangePort`, and
  `RpcPort`; do not extend legacy aliases.
- Keep chain-boundary amounts in integer base units and conversions explicit.
- Keep waits bounded and stop-aware; long waits continue capital-policy checks
  where required.

## Engineering method

1. Read the current code and only the task-map document before changing it.
2. Choose the smallest complete change; simplify an owner instead of adding a
   parallel path or flag.
3. Fail with a concrete message on invalid input, mismatched contracts, or
   invalid empty output. Never turn wiring failure into partial success.
4. Add the narrowest realistic tests, then run `pytest tests/` for runtime
   behavior changes.
5. Update the owning document when an interface, workflow, configuration, or
   operator action changes.
6. Review the final diff for duplicate logic, stale docs, unnecessary branches,
   and unrelated files.
7. Keep generated files, logs, runtime state, datasets, and reports out of Git.

## Task map

Read one row first. Use exact symbols from these files with `rg`; do not rely on
documented line numbers.

| Work | Start in | Read | Focused tests |
| --- | --- | --- | --- |
| placement, ports, wiring | `app/ports/`, `app/composition/bot_runtime_wiring.py`, `app/bot.py` | `docs/architecture.md` | `test_bot_init_wiring.py`, `test_bot_runtime_wiring.py`, `test_bot_characterization.py` |
| loop and step order | `app/services/run_forever_orchestrator.py`, `app/services/trading_step_orchestrator.py` | `docs/trading_logic.md` | `test_run_forever_orchestrator.py`, `test_trading_step_orchestrator.py` |
| entry price and PnL | `domain/planners/trade.py`, `app/services/trade_plan_orchestrator.py` | `docs/trading_logic.md` | `test_plan_logic.py`, `test_trade_plan_orchestrator.py` |
| trade execution | `domain/planners/trade_execution.py`, `app/services/trade_execution_orchestrator.py`, `app/services/trade_execution_action_service.py` | `docs/trading_logic.md` | `test_trade_execution_planner.py`, `test_trade_execution_orchestrator.py`, `test_trade_execution_action_service.py` |
| pre-trade and recovery | `app/services/pre_trade_orchestrator.py`, `reset_state_*`, `reserve_*`, `orphan_spot_*` | `docs/trading_logic.md` | matching `test_pre_trade_*`, `test_reset_state_*`, `test_reserve_*`, `test_orphan_spot_*` |
| capital policy and sync | `adapters/config/file_capital_policy.py`, `domain/planners/capital_*`, `app/services/capital_sync_*` | `docs/trading_logic.md`, `../capital-manager/docs/capital-policy-contract.md` | `test_capital_*`, `test_file_capital_policy_reader.py` |
| Binance reads and actions | `adapters/exchange/binance/` | `docs/exchange.md` | `test_binance_*`, `test_bot_sell_execution_plan.py` |
| EVM reads and actions | `adapters/chain/evm/` | `docs/onchain.md` | `test_rpc_*`, `test_tx_sender.py`, `test_nonce_retry.py`, `test_vault_simulation_orchestrator.py` |
| configuration | `settings/bot_config.py`, `configs/params_*.json` | `docs/configuration.md` | `test_bot_init_wiring.py`, `test_bot_runtime_wiring.py`, `test_bot_amount_handling.py`, then `pytest tests/` |
| logging and operator tools | `adapters/observability/`, `scripts/` | `docs/operations.md` | `test_trade_logger.py`, `test_deposit_ratio_check_logger.py`, `test_arbitrage_balance_report.py` |
| test design | `tests/`, nearest production owner | `docs/testing.md` | the affected focused test, then `pytest tests/` |

Product scope and local setup are in `README.md`. `docs/operations.md` owns live
deployment and rollback. The capital manager owns the shared-file contract in
`../capital-manager/docs/capital-policy-contract.md`. Code and tests override
documentation; correct the owning document in the same change.

## Commands

```bash
pip install -r requirements-dev.txt
python main.py
pytest tests/
```

## Commits

- Commit one finished, verified purpose; stage only its files and check
  `git status` immediately before committing.
- Push the verified current branch directly to origin; do not create a pull
  request for this single-maintainer repository.
- Do not auto-commit broad exploration or partially validated work.
- Never commit secrets or mutable operational state, and never run destructive
  Git operations without explicit written approval.
