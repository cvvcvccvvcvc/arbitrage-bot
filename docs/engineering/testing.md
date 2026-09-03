# Testing

## Baseline

Pytest configuration lives in `pytest.ini`:

```ini
[pytest]
testpaths = tests
python_files = test_*.py
```

The current suite is intentionally fast and isolated from live Binance/RPC
systems. As of 2026-09-03 it contains 69 test modules and collects 387 tests.
The count is a maintenance snapshot, not an acceptance condition; exit status
and behavior assertions are what matter.

Run the complete suite with:

```bash
pytest tests/
```

## Test layers

### Pure planners

Planner tests are the cheapest and most precise. They pass immutable inputs and
assert the exact plan, reason, quantities, thresholds, and boundary behavior.

Representative modules:

- `test_plan_logic.py` — entry price/PnL calculations and gates;
- `test_capital_sync_planner.py`, `test_capital_policy_planner.py` — capital
  decisions and policy changes;
- `test_pre_trade_planner.py`, `test_loop_delay_planner.py` — runtime branches;
- `test_trade_execution_planner.py`, `test_binance_planner.py` — submitted
  amount and Binance action intent;
- `test_*_planner.py` — gas, hedge, reset, recovery, LP, vault-slot, volatility,
  and orphan-cleanup decisions.

For a new boundary, test equality and both sides. Examples include discrepancy
strictly greater than threshold, PnL greater-than-or-equal, deposit ratio
strictly greater, capital deadband edges, zero target, and Binance minimum
notional.

### Orchestrators

Orchestrator tests inject callbacks/fakes and verify order, short-circuiting,
state transitions, and mapping of expected failures.

Main workflow coverage:

- `test_trading_step_orchestrator.py`;
- `test_pre_trade_orchestrator.py`;
- `test_trade_plan_orchestrator.py`;
- `test_trade_execution_orchestrator.py`;
- `test_run_forever_orchestrator.py`;
- `test_capital_sync_orchestrator.py`;
- `test_*_orchestrator.py` for reset, recovery, gas, hedging, LP unwind,
  volatility, vault simulation, and orphan cleanup.

An orchestrator test should establish that an action was or was not reached. Do
not duplicate planner arithmetic in orchestration fixtures.

### Action services and adapters

These tests use fake gateways, contracts, clients, senders, and result objects
to verify side-effect sequencing and failure semantics without contacting live
systems.

Important groups:

- Binance transport/orders/routes: `test_binance_gateway.py`,
  `test_binance_executor.py`, `test_binance_market_sell_route.py`;
- exchange sell/rebalance behavior: `test_bot_sell_execution_plan.py`,
  `test_binance_spot_hedge_flow.py`;
- RPC amounts/results/safety: `test_rpc_amount_conversion.py`,
  `test_rpc_action_results.py`, `test_rpc_trade_executor_safety.py`;
- transaction retries: `test_tx_sender.py`, `test_nonce_retry.py`;
- simulation: `test_rpc_simulation_service.py`,
  `test_vault_simulation_orchestrator.py`;
- capital movement: `test_capital_sync_action_service.py`,
  `test_rebalance_action_service.py`, `test_wrapped_native_deposit.py`;
- observability: `test_trade_logger.py`,
  `test_deposit_ratio_check_logger.py`.

The test double should fail if an unexpected effect occurs. A permissive mock
can make a plan/action boundary regression look green.

### Compatibility and characterization

`test_bot_characterization.py`, `test_bot_amount_handling.py`,
`test_bot_init_wiring.py`, `test_bot_runtime_wiring.py`, and
`test_client_balance_cache_side_effects.py` preserve intentional behavior at
legacy seams. They are especially important before shrinking `ArbBot` or
removing aliases.

Characterization tests describe current behavior; they are not proof that the
behavior is ideal. If a deliberate change invalidates one, update the canonical
documentation and replace the assertion with the desired contract rather than
silently weakening it.

## Targeted commands

Entry and adapter planning:

```bash
pytest tests/test_plan_logic.py tests/test_binance_planner.py tests/test_rpc_planner.py
```

Main plan/action orchestration:

```bash
pytest tests/test_trading_step_orchestrator.py tests/test_trade_plan_orchestrator.py tests/test_trade_execution_orchestrator.py
```

Capital policy and reconciliation:

```bash
pytest tests/test_capital_policy_planner.py tests/test_file_capital_policy_reader.py tests/test_capital_sync_planner.py tests/test_capital_sync_orchestrator.py tests/test_capital_sync_action_service.py
```

Transaction and simulation safety:

```bash
pytest tests/test_tx_sender.py tests/test_nonce_retry.py tests/test_rpc_trade_executor_safety.py tests/test_rpc_simulation_service.py tests/test_vault_simulation_orchestrator.py
```

Pre-trade recovery paths:

```bash
pytest tests/test_pre_trade_planner.py tests/test_pre_trade_orchestrator.py tests/test_reset_state_planner.py tests/test_reserve_state_orchestrator.py tests/test_orphan_spot_cleanup_orchestrator.py
```

These groups are navigation aids. A change that can affect live behavior still
requires `pytest tests/` before deployment.

## What to test for each change

| Change | Minimum focused evidence |
| --- | --- |
| planner rule | accept/skip action, exact reason, equality boundary, invalid/zero input |
| orchestrator order | call sequence, early return, action not reached, state flags |
| Binance order logic | side, route legs, step-size flooring, minimum notional, typed fill |
| withdrawal/transfer | address/network/amount, reserve retained, no-op branch, failure result |
| EVM transaction | base units, nonce retry, revert behavior, receipt status, timeout |
| vault simulation | slot readiness, simulation failure rejection, decoded outputs |
| config field/default | loader behavior plus every tracked pair affected |
| logging | exact schema, disabled mode, concurrent append behavior, failure isolation |
| compatibility removal | repository search for consumers plus focused characterization tests |

## Test conventions

- Prefer small explicit fakes over patching deep vendor internals.
- Use typed production models in fixtures so contract changes fail loudly.
- Assert action and reason, not only truthiness.
- Keep real waits out of tests by injecting scheduler/time callbacks.
- Do not require `.env`, network access, real keys, a funded wallet, or a Binance
  account for the normal suite.
- Do not make a live-capital script part of the default pytest run.
- Use integer base units in RPC-facing fixtures and document human conversions.

## Before deployment

Automated tests cannot validate live addresses, RPC chain identity, Binance
deposit routing, balances, or allowances. After a green suite, follow the
read-only and action-disabled preflight in
[Server operations](../docs/operations.md). A passing test suite is necessary,
not sufficient, for enabling capital-moving actions.
