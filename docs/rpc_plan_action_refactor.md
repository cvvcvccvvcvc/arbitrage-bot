# RPC Plan/Action Refactor (Incremental)

## Goal

Separate on-chain planning from execution to improve testability and reduce coupling in orchestration (`ArbBot`).

## Current Problems (before split)

- `rpcClient` mixed read concerns, plan logic, and effectful transaction execution.
- TX transport concerns (nonce retries, inclusion wait, gas fallback) were embedded in the client.
- Trade result derivation (event parsing fallback, outcome metrics) was not isolated as pure logic.
- `ArbBot` depended on concrete RPC implementation details instead of an explicit RPC contract.

## Implemented Structure

### Pure plan layer

- `adapters/chain/evm/models.py`
  - `ExcessDepositTransferPlan`
  - `WithdrawAmountsResolution`
  - `TradeOutcomeMetrics`
  - `WalletTokenTransferPlan`
  - `NativeTokenTransferPlan`
- `app/ports/rpc_models.py`
  - `ExcessDepositTransferExecutionResult`
  - `DepositToBinanceExecutionResult`
  - `ApproveDepositTokenExecutionResult`
- `adapters/chain/evm/planner.py`
  - `normalize_trade_deposit_amount(...)`
  - `plan_excess_deposit_transfer(...)`
  - `plan_wallet_token_transfer_to_exchange(...)`
  - `plan_native_token_transfer_to_exchange(...)`
  - `resolve_withdraw_amounts(...)`
  - `compute_trade_outcome_metrics(...)`

### Effectful execution layer

- `adapters/chain/evm/tx_sender.py`
  - `EvmTxSender`: nonce retry, TX inclusion wait, build+sign+send.
- `adapters/chain/evm/rpc_read_service.py`
  - read-only concerns: balances, price, withdraw output parsing, vault totals.
  - explicit read helpers for bot orchestration:
    - `get_secondary_paired_balance()`
    - `get_native_gas_balance()`
    - `is_wrapped_native_paired_token()`
- `adapters/chain/evm/rpc_trade_executor.py`
  - trade flow + tx transport helpers.
- `adapters/chain/evm/rpc_wallet_transfer_executor.py`
  - wallet->exchange transfer flows.
  - typed execution entrypoints:
    - `execute_deposit_to_binance(...) -> DepositToBinanceExecutionResult`
    - `execute_excess_deposit_transfer(...) -> ExcessDepositTransferExecutionResult`
- `adapters/chain/evm/rpc_approval_executor.py`
  - token approval flow:
    - `execute_approve_deposit_token(...) -> ApproveDepositTokenExecutionResult`
- `adapters/chain/evm/rpc_action_service.py`
  - thin composition facade over focused action modules.
- `adapters/chain/evm/rpc_simulation_service.py`
  - simulation concerns: vault slot discovery + dry-run `deposit->withdraw` via `eth_call`.

### Facade compatibility

- `adapters/chain/evm/rpcClient.py`
  - now acts as thin facade that initializes contracts/state and composes read/action services via inheritance.
  - public legacy API remains intact for existing bot/tests.

### Contracts for dependency inversion

- `app/ports/rpc.py`
  - `RpcReadPort`
  - `RpcActionPort`
  - `RpcPort`
- `app/bot.py` now type-binds `rpcClient` dependency to `RpcPort`.

## Test Coverage Added

- `tests/test_rpc_planner.py`
  - amount normalization
  - excess transfer decisions
  - withdraw amount resolution (events/balance fallback)
  - trade outcome metrics
- `tests/test_tx_sender.py`
  - nonce conflict handling
  - gas estimation fallback and revert handling
  - inclusion timeout behavior
- `tests/test_rpc_simulation_service.py`
  - simulation output correctness for both `t0_deposit` layouts
  - slot precondition validation
- `tests/test_client_balance_cache_side_effects.py`
  - new RPC read-helper methods
- `tests/test_rpc_action_results.py`
  - typed DTO results for `deposit_to_binance` and `approve_deposit_token`
- `tests/test_bot_rpc_port_actions.py`
  - targeted tests for `reset_state()` and `get_more_gas_if_needed()` via RPC port mocks

## Current Status

- Full test suite passes: `138 passed`.
- Plan/action separation on RPC now includes pure planners, focused effectful executors, dedicated simulation service, and strict `RpcPort` usage in `ArbBot`.

## Latest Increment

- `ArbBot` simulation internals were moved out to `RpcSimulationService`.
- `ArbBot` keeps compatibility wrappers (`_discover_vault_slots`, `_ensure_vault_slots_ready`, `simulate_trade`) while delegating heavy logic to the service.
- Direct `ArbBot` reads of RPC internals were reduced by using RPC read methods for:
  - second-wallet paired balance checks,
  - native gas balance checks,
  - wrapped-native paired-token special-case detection.
- `ArbBot` switched from fallback branches to strict RPC-port calls for those helpers.
- `ArbBot._run_hourly_capital_sync()` now uses typed capital-sync execution (`execute_excess_deposit_transfer`) directly via `RpcPort` (no legacy fallback branch).
- Full test suite now passes: `138 passed`.

## Recommended Next Steps

1. Add protocol-conformance tests for `RpcPort` across real and mocked adapters.
2. Consider moving gas-topup decision math from `ArbBot.get_more_gas_if_needed()` into pure planners.
3. Translate remaining mixed-language logs/comments in RPC action modules for consistency.
