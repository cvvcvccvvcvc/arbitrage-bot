# Repository guidance for coding agents

## Purpose and safety

This repository runs a capital-moving cryptocurrency arbitrage bot. It obtains
paired exposure through an ICHI vault `deposit -> withdraw` cycle and sells the
paired token on Binance Spot. Entry uses exact-amount vault simulation and a
post-cost PnL gate; direct pairs include executable depth and account fees.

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
- Treat `enable_action_execution` as the main vault-trade gate, not a global
  read-only switch; capital sync and recovery actions run before that gate.
- Every capital submission must use the durable action guard. Preserve an
  unresolved identity across retries/restarts; never bypass or auto-clear it.

## Engineering method

1. Read the current code and only the task-map document before changing it.
2. Choose the smallest complete change; simplify an owner instead of adding a
   parallel path or flag.
3. Fail with a concrete message on invalid input, mismatched contracts, or
   invalid empty output. Never turn wiring failure into partial success.
4. For runtime, configuration, or dependency changes, first read
   [Testing](docs/testing.md#choosing-evidence-for-a-change). Identify the
   failure being prevented and the test boundary that can observe it. Add the
   narrowest realistic evidence, run the focused checks, then `pytest tests/`.
   Report missing evidence; a passing unit suite alone is not release approval.
5. Documentation is part of the same change. For every significant
   architecture or workflow/process change, update the owning document before
   moving on; never defer it to a later cleanup. Also update the owner for any
   changed interface, configuration, or operator action.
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
| entry quote, latency risk, and PnL | `domain/planners/trade.py`, `domain/planners/market_sell_quote.py`, `domain/planners/volatility_metrics.py`, `app/services/trade_plan_orchestrator.py` | `docs/trading_logic.md`, `docs/exchange.md` | `test_plan_logic.py`, `test_market_sell_quote_planner.py`, `test_volatility_metrics_planner.py`, `test_trade_plan_orchestrator.py` |
| trade execution | `domain/planners/trade_execution.py`, `app/services/trade_execution_orchestrator.py`, `app/services/trade_execution_action_service.py` | `docs/trading_logic.md` | `test_trade_execution_planner.py`, `test_trade_execution_orchestrator.py`, `test_trade_execution_action_service.py` |
| pre-trade and recovery | `app/services/pre_trade_orchestrator.py`, `app/services/reset_state_action_service.py`, focused `reserve_*`, `lp_unwind_*`, `spot_hedge_*`, `orphan_spot_*`, `gas_topup_*` services | `docs/trading_logic.md` | matching focused service/planner tests |
| capital policy and sync | `adapters/config/file_capital_policy.py`, `domain/planners/capital_*`, `app/services/capital_sync_*` | `docs/trading_logic.md`, `../capital-manager/docs/capital-policy-contract.md` | `test_capital_*`, `test_file_capital_policy_reader.py` |
| volatility and price window | `adapters/market_data/`, `domain/planners/volatility_*`, `app/services/volatility_gate_orchestrator.py` | `docs/trading_logic.md` | `test_volatility_*`, `test_volatility_gate_orchestrator.py` |
| Binance reads and actions | `adapters/exchange/binance/` | `docs/exchange.md` | `test_binance_*`, `test_bot_sell_execution_plan.py` |
| EVM reads and actions | `adapters/chain/evm/` | `docs/onchain.md` | `test_rpc_*`, `test_tx_sender.py`, `test_nonce_retry.py`, `test_vault_simulation_orchestrator.py` |
| configuration | `settings/bot_config.py`, `configs/params_*.json` | `docs/configuration.md` | `test_bot_config.py`, `test_bot_init_wiring.py`, `test_bot_runtime_wiring.py`, `test_bot_amount_handling.py`, then `pytest tests/` |
| logging and operator tools | `adapters/observability/`, `scripts/arbitrage_balance_report.py`, `scripts/inspect_vault_limits.py` | `docs/operations.md` | `test_trade_logger.py`, `test_deposit_ratio_check_logger.py`, `test_arbitrage_balance_report.py` |
| test design | `tests/`, nearest production owner | `docs/testing.md` | the affected focused test, then `pytest tests/` |
| unresolved actions and restart barrier | `adapters/persistence/action_guard.py`, `app/ports/action_guard.py`, effectful adapter owner | `docs/architecture.md#durable-action-barrier`, `docs/operations.md#unresolved-action-recovery` | `test_action_guard.py`, `test_vault_workflow.py`, `test_runtime_startup.py`, `test_run_forever_orchestrator.py` |
| documentation routing | `README.md`, `AGENTS.md`, owning `docs/*.md`, then referenced code/tests | `docs/testing.md` | local links/anchors, referenced paths/symbols, `git diff --check` |

Product scope and local setup are in `README.md`. `docs/operations.md` owns live
deployment and rollback. The capital manager owns the shared-file contract in
`../capital-manager/docs/capital-policy-contract.md`. Code and tests override
documentation; correct the owning document in the same change.

For live RUVDS access, the current Docker/filesystem layout, and bounded
read-only diagnosis, start with
[`Production access`](docs/operations.md#production-access).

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
