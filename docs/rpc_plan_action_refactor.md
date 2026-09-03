# RPC plan/action refactor (historical)

> Archived implementation record. It explains how the current split was
> reached, but it is not the source of truth for present behavior. Use
> [On-chain adapter](../agent_docs/onchain.md) and
> [Architecture](../agent_docs/architecture.md) for current guidance.

## Goal

Separate on-chain decision math from tx execution and transport concerns, and make orchestrator depend on explicit RPC contracts.

## Final Implemented Shape

### Facade / Composition Root

- `adapters/chain/evm/rpcClient.py`
  - class `rpcClient`
  - initializes contracts and composes read/action mixins

### Read Side

- `rpc_read_service.py`
  - balances, pool price, event decoding, vault totals
  - explicit helper methods used by `ArbBot` (`get_native_gas_balance`, etc.)

### Pure Planner Layer

- `planner.py`
  - amount normalization
  - excess transfer plan
  - wallet/native transfer plans
  - withdraw output resolution
  - trade outcome metrics
- `models.py`
  - planner value objects

### Action Layer Split

- `rpc_trade_executor.py`
  - deposit/withdraw trade flow
- `rpc_wallet_transfer_executor.py`
  - wallet->Binance transfers and policy-sync excess transfer
- `rpc_approval_executor.py`
  - approval flow
- `rpc_action_service.py`
  - composition facade over executors

### Tx Transport Split

- `tx_sender.py`
  - nonce retry handling
  - duplicate broadcast safety
  - gas estimate fallback
  - inclusion wait timeout

### Simulation Split

- `rpc_simulation_service.py`
  - vault slot discovery
  - `eth_call`-based deposit/withdraw simulation

## Port Contracts and DTOs

### RPC Ports

- `app/ports/rpc.py`
  - `RpcReadPort`
  - `RpcActionPort`
  - `RpcPort`

`ArbBot` is typed against `RpcPort`, not concrete `rpcClient` internals.

### Typed Action Results

- `app/ports/rpc_models.py`
  - `DepositToBinanceExecutionResult`
  - `ExcessDepositTransferExecutionResult`
  - `ApproveDepositTokenExecutionResult`

## What Was Moved to Pure Planning

- amount normalization for trade input
- excess transfer decisioning
- wallet/native transfer threshold decisioning
- withdraw amount resolution (events first, balances fallback)
- trade outcome metric computation

## What Remains Effectful

- contract function transaction submission
- nonce retry and tx inclusion waiting
- wrapped-native unwrap + native transfer flow
- approval and transfer txs

## Behavior Safeguards Added During Refactor

- Non-stable deposit-token operations require positive USD price input for threshold conversion.
- `execute_deposit_to_binance` for non-stable deposits uses USD-based threshold conversion instead of raw token-unit threshold.
- Transfer price fallback for non-stable tokens relies on caller-provided USD price to avoid false skips.
- Trade executor raises when LP or withdraw outputs cannot be resolved after retries.
- Tx sender does not blindly retry on duplicate-broadcast situations.

## Test Coverage Added/Aligned

- `tests/test_rpc_planner.py`
- `tests/test_rpc_action_results.py`
- `tests/test_rpc_amount_conversion.py`
- `tests/test_rpc_trade_executor_safety.py`
- `tests/test_rpc_simulation_service.py`
- `tests/test_tx_sender.py`
- `tests/test_nonce_retry.py`
- `tests/test_bot_rpc_port_actions.py`
- `tests/test_client_balance_cache_side_effects.py`
- `tests/test_capital_sync.py`

## Remaining Work (Optional)

1. Remove residual legacy compatibility branches once all callers are strict-port based.
2. Continue extracting large operational blocks from `ArbBot` into app services.
3. Add protocol-conformance tests that validate a concrete adapter against `RpcPort` contract semantics.
