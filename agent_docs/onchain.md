# On-Chain Integration (`adapters/chain/evm`)

The EVM adapter is split into read, planning, and action executors while preserving legacy `rpcClient` entrypoint compatibility.

## Module Map

- `rpcClient.py`
  - Composition root / facade (`class rpcClient`)
  - Initializes Web3, contracts, ABIs, token decimals, addresses
  - Mixes in read + action services
- `rpc_read_service.py`
  - Read-only RPC calls (balances, pool price, event decoding, vault totals)
- `planner.py`
  - Pure planning and amount-resolution helpers
- `models.py`
  - RPC planner value objects
- `rpc_trade_executor.py`
  - Deposit/withdraw trade flow (effectful)
- `rpc_wallet_transfer_executor.py`
  - Wallet->exchange transfer flows (effectful)
- `rpc_approval_executor.py`
  - ERC20 approve flow (effectful)
- `tx_sender.py`
  - Generic EVM tx send flow (nonce retry, inclusion wait, gas handling)
- `rpc_simulation_service.py`
  - `eth_call` simulation and vault storage-slot discovery
- `rpc_action_service.py`
  - Thin composition class combining executors

## Read Side (`RpcReadService`)

### Key methods

- `get_balance(deposit_or_paired)` for `deposit`, `paired`, `lp`, `gas`
- `refresh_paired_cache()`
- `get_secondary_paired_balance()`
- `get_native_gas_balance()`
- `is_wrapped_native_paired_token()`
- `get_price()` from pool `globalState()`
- `fetch_output(receipt)` transfer event decoding
- `get_total_amounts_in_vault()`

## Pure Planning (`planner.py`)

### Amount normalization and transfer plans

- `normalize_trade_deposit_amount(...)`
- `plan_excess_deposit_transfer(...)`
- `plan_wallet_token_transfer_to_exchange(...)`
- `plan_native_token_transfer_to_exchange(...)`

### Withdraw output and metrics

- `resolve_withdraw_amounts(...)`
  - prefers event outputs
  - falls back to post-withdraw balance deltas
- `compute_trade_outcome_metrics(...)`
  - realized buy price
  - paired return share

## Action Side

### Trade Execution (`RpcTradeExecutor`)

`trade(deposit_token_amount, with_decimal=False)`:

1. Normalize amount to base units (pure planner)
2. Submit deposit tx
3. Wait for LP receipt/balance availability
4. Submit withdraw tx
5. Resolve returned amounts (`events` -> `balance deltas` fallback)
6. Compute metrics via planner
7. Return typed `TradeInfo`

Safety checks:

- Raises if LP remains zero after retries
- Raises if withdraw outputs cannot be resolved

### Wallet Transfer Execution (`RpcWalletTransferExecutor`)

#### `execute_deposit_to_binance(...)`

- Supports `deposit` and `paired` paths.
- Special wrapped-native flow for Sonic wS:
  - unwrap wS -> S
  - keep reserve
  - transfer native token
- Uses pure transfer planners and returns typed `DepositToBinanceExecutionResult`.

#### Non-stable deposit threshold handling

For non-stable deposit token, `deposit_token_price_usd` is required and used to convert USD threshold to deposit-token units.

#### `execute_excess_deposit_transfer(...)`

- Applies pure capital transfer plan
- Sends only when plan action is `send`
- Returns typed `ExcessDepositTransferExecutionResult`

### Approval Execution (`RpcApprovalExecutor`)

- `execute_approve_deposit_token(amount=None)`
- Approves vault spender and returns `ApproveDepositTokenExecutionResult`

## Transaction Transport (`EvmTxSender`)

`tx_sender.py` centralizes tx transport behavior:

- Build tx (nonce, gasPrice, chainId)
- Estimate gas
  - re-raise on explicit contract reverts
  - fallback gas on non-revert estimation failures
- Sign and broadcast
- Retry nonce conflicts with mempool-aware duplicate handling
- Wait for inclusion with timeout
- Enforce `receipt.status == 1`

This keeps transaction semantics consistent across RPC actions.

## Simulation Service (`RpcSimulationService`)

Used by `ArbBot.build_trade_plan()` via `simulate_trade()` wrapper.

### Responsibilities

- Discover vault storage slots (`totalSupply`, balances mapping)
- Build state override for synthetic LP ownership
- Simulate `deposit -> withdraw` via `eth_call`
- Return simulated realized price and returned token amounts

If slot discovery fails, simulation is disabled until rediscovery succeeds.

## Port Contract Alignment

`rpcClient` is consumed through `RpcPort` in `app/ports/rpc.py`.

Action results used by orchestrator are typed in `app/ports/rpc_models.py`:

- `DepositToBinanceExecutionResult`
- `ExcessDepositTransferExecutionResult`
- `ApproveDepositTokenExecutionResult`
