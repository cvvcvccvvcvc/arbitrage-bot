# Testing

## Prerequisites

Install dependencies before running tests:

```bash
pip install -r requirements.txt
```

Without dependencies (`loguru`, `web3`, `python-binance`, `eth_abi`), pytest collection fails.

## Run Commands

```bash
pytest tests/
pytest tests/test_plan_logic.py tests/test_binance_planner.py tests/test_rpc_planner.py
pytest tests/test_trading_step_orchestrator.py tests/test_trade_plan_orchestrator.py tests/test_trade_execution_orchestrator.py
pytest tests/test_pre_trade_orchestrator.py tests/test_capital_sync_orchestrator.py tests/test_gas_topup_orchestrator.py
pytest tests/test_trade_execution_action_service.py tests/test_trade_logger.py tests/test_tx_sender.py
```

## Coverage Map

Current `tests/` focuses on pure planners first, then orchestrator/action behavior with mocks.

### Pure Planning / Math

- `tests/test_plan_logic.py`
  - domain trade planner formulas and gates
- `tests/test_binance_planner.py`
  - Binance pure planner decisions (order request, route, withdraw/hedge plans)
- `tests/test_rpc_planner.py`
  - RPC pure planner decisions (amount normalization, transfer plans, withdraw resolution, metrics)
- `tests/test_pre_trade_planner.py`
- `tests/test_capital_sync_planner.py`
- `tests/test_gas_topup_planner.py`
- `tests/test_rebalance_planner.py`
- `tests/test_reset_state_planner.py`
- `tests/test_reserve_recovery_planner.py`
- `tests/test_lp_unwind_planner.py`
- `tests/test_spot_hedge_planner.py`
- `tests/test_trade_execution_planner.py`
- `tests/test_vault_slots_planner.py`
- `tests/test_volatility_gate_planner.py`
- `tests/test_calculators.py`
  - deterministic planner helpers (`trade` discrepancy math, volatility conditions, `sell_execution.plan_orders`)
- `tests/test_capital_policy_planner.py`
- `tests/test_loop_delay_planner.py`
- `tests/test_volatility_metrics_planner.py`

### App Orchestrators / Action Services

- `tests/test_trading_step_orchestrator.py`
- `tests/test_trade_plan_orchestrator.py`
- `tests/test_trade_execution_orchestrator.py`
- `tests/test_pre_trade_orchestrator.py`
- `tests/test_capital_sync_orchestrator.py`
- `tests/test_gas_topup_orchestrator.py`
- `tests/test_reserve_state_orchestrator.py`
- `tests/test_lp_unwind_orchestrator.py`
- `tests/test_spot_hedge_orchestrator.py`
- `tests/test_run_forever_orchestrator.py`
- `tests/test_vault_simulation_orchestrator.py`
- `tests/test_trade_execution_action_service.py`
- `tests/test_capital_sync_action_service.py`
- `tests/test_gas_topup_action_service.py`
- `tests/test_rebalance_action_service.py`
- `tests/test_reset_state_action_service.py`
- `tests/test_lp_unwind_action_service.py`
- `tests/test_spot_hedge_action_service.py`
- `tests/test_unhealthy_balance_recovery_action_service.py`
- `tests/test_reserve_recovery_action_service.py`
- `tests/test_wallet_minimum_action_service.py`

### Bot Integration Surface (Port-Oriented)

- `tests/test_bot_init_wiring.py`
- `tests/test_bot_runtime_wiring.py`
- `tests/test_bot_characterization.py`
- `tests/test_bot_pretrade_and_simulation_guards.py`
- `tests/test_bot_amount_handling.py`
- `tests/test_bot_sell_execution_plan.py`
- `tests/test_bot_rpc_port_actions.py`
- `tests/test_capital_sync.py`

### Adapter-Level Action/Transport

- `tests/test_binance_executor.py`
- `tests/test_binance_gateway.py`
- `tests/test_binance_market_sell_route.py`
- `tests/test_binance_spot_hedge_flow.py`
- `tests/test_rpc_action_results.py`
- `tests/test_rpc_amount_conversion.py`
- `tests/test_rpc_simulation_service.py`
- `tests/test_rpc_trade_executor_safety.py`
- `tests/test_tx_sender.py`
- `tests/test_nonce_retry.py`

### Observability / Side Effects

- `tests/test_trade_logger.py`
- `tests/test_client_balance_cache_side_effects.py`
- `tests/test_token_price_resolver.py`
- `tests/test_volatility_gate_orchestrator.py`
- `tests/test_file_capital_policy_reader.py`
- `tests/test_loop_scheduler.py`

## Testing Strategy by Boundary

1. **Pure planners** must stay deterministic and be tested with numeric edge cases.
2. **Orchestrators/action services** should be tested with callable mocks and typed plans/results.
3. **Executors/gateways** should be tested with transport mocks.
4. **`ArbBot` tests** should depend on ports/mocks, not real Binance/Web3 clients.
5. **Runtime scripts** are separate from unit tests and must not break pytest collection.

## Manual Utilities (Not Unit Tests)

- `scripts/simulate_price.py`
- `scripts/simulate_price_v2.py`
- `scripts/test_predictions.py`
- `scripts/test_volume_dep.py`
- `scripts/capital_manager.py`
- `app/runners/discrepancy_checker_runner.py`
- `app/runners/fast_test.py`

Use these manually in controlled environments; they are not part of CI-style deterministic unit coverage.

## Notes

- Current full suite passes with 300+ tests.
- Plan/action split covers entry planning, pre-trade guards, capital sync, gas top-up, reset/recovery, and loop-delay control.
- Remaining high-risk behavior still depends on external Binance API and EVM RPC execution environments.
