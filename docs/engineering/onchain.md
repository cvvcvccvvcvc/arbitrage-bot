# On-chain adapter

The EVM adapter owns Web3 configuration, contract calls, token base-unit
handling, simulations, transaction construction/signing/submission, receipt
validation, and wallet transfers. App and domain code should depend on
`app/ports/rpc.py`, not Web3 objects or raw receipts.

On-chain actions move real capital. Preserve the existing explicit separation
between read, plan, and action code.

## Component map

| Module | Responsibility |
| --- | --- |
| `rpcClient.py` | concrete facade and dependency construction |
| `rpc_read_service.py` | balances, pool price, transaction/event reads, cache refresh |
| `planner.py` | pure RPC-side decisions and transaction parameter choices |
| `rpc_action_service.py` | facade over action executors |
| `rpc_trade_executor.py` | ICHI deposit/LP confirmation/withdraw workflow |
| `rpc_wallet_transfer_executor.py` | wallet-to-Binance transfers and policy-sync sends |
| `rpc_approval_executor.py` | ERC-20 allowance/approve workflow |
| `rpc_simulation_service.py` | storage-slot discovery and `eth_call` trade simulation |
| `tx_sender.py` | build, estimate, sign, broadcast, and wait for inclusion |

Port rules are in [Architecture § Ports](architecture.md#ports-and-adapter-facades);
typed action results are in `app/ports/rpc_models.py`.

## Facade initialization

`rpcClient` loads `PRIVATE_KEY`, `{network}_RPC`, and configured ABIs; constructs
the provider and contracts; applies addresses, chain ID, decimals, and
wrapped-native behavior; then composes read and action services.

`MY_ADDRESS` is the primary wallet. `SECOND_ADDRESS` is optional in current
configuration and is only attached when non-empty. `DEPOSIT_ADDRESS` is the
exchange deposit destination for wallet-to-Binance transfers.

The loader does not prove network/address ownership or that `PRIVATE_KEY`
matches `MY_ADDRESS`; deployment must.

## Amount and unit rules

- ERC-20 amounts crossing the RPC boundary are integer base units.
- Conversion uses configured token decimals and rounds down when creating base
  units.
- Human token values are produced only after explicit division by
  `10 ** decimals`.
- Native gas balances and reserves use the native-token unit indicated by their
  names/configuration.
- A value in USD must be resolved before it enters a planner that expects USD;
  stable tokens are treated as USD-valued, other tokens use Binance routing.

Do not mix floats and base-unit integers in the same contract. A method name or
dataclass field should make the representation obvious.

## Pool price limitation

`RpcReadService.get_price()` currently calls the configured pool contract's
`globalState()` and reads element zero. This matches the Algebra-style ABI used
by the tracked pools. It is **not** compatible with a pool that only exposes
Uniswap V3 `slot0()` and is not a general AMM abstraction.

Another pool family needs an explicit reader plus ABI, decimal, and orientation
tests; do not hide a fallback in this method.

## Simulation

Entry planning simulates the same vault cycle before any transaction is sent.
`RpcSimulationService` discovers the vault storage slots required to model the
call state, then performs `eth_call` simulation for a base-unit deposit amount.
`VaultSimulationOrchestrator` coordinates readiness and returns human-readable
deposit/paired outputs plus realized price.

Slot behavior:

- slot scanning is bounded by `VAULT_SLOT_SCAN_MAX=200`;
- a failed readiness state may be rediscovered after
  `VAULT_SLOT_REDISCOVERY_INTERVAL_SEC=300`;
- the initial discovery amount is `test_deposit_token_amount` converted to base
  units;
- planning failure returns a rejected `simulation_failed` decision; it never
  falls through to a real transaction.

Storage layout is implementation-specific. Treat a vault upgrade as a
simulation compatibility change, not only an address edit.

## Transaction sender

`EvmTxSender` centralizes this sequence:

1. get the pending nonce;
2. fetch gas price and build transaction parameters;
3. estimate gas;
4. apply a `1.5x` gas-limit multiplier;
5. sign with `PRIVATE_KEY`;
6. broadcast the raw transaction;
7. poll for inclusion;
8. require receipt `status == 1`.

Failure rules:

- an explicit contract revert during estimation is re-raised;
- the exact arithmetic panic `0x11` is retried up to three times;
- a non-revert estimation failure falls back to a 600,000 gas limit;
- nonce-related send failures are retried up to three times with refreshed
  transaction state;
- an `already known` response is treated as evidence of broadcast, then the
  mempool/receipt path continues;
- inclusion polling is bounded, with a 600-second default timeout;
- a receipt with failed status is an error, not success.

Executors use this sender unless a use case has distinct documented semantics
and tests.

## ICHI trade action

`RpcTradeExecutor` executes the capital-moving vault cycle:

1. submit the vault deposit;
2. wait four seconds for state propagation;
3. poll LP balance up to five times with two-second waits;
4. submit vault withdrawal;
5. parse returned token amounts from events;
6. use post-transaction balance deltas as a bounded fallback when events do not
   resolve output;
7. return typed `TradeInfo`.

The balance-delta fallback retries five times with two-second waits. Unresolved
output fails; it never manufactures a successful zero result.

The app then sells paired output. On-chain success does not imply full trade
success; the Binance sell has its own result.

## Approvals, transfers, and wrapped native

- `RpcApprovalExecutor` owns allowance checks and ERC-20 approval submission.
- `RpcWalletTransferExecutor` owns sends from the wallet to the Binance deposit
  address, including policy-sync transfers.
- wrapped-native deposit pairs use explicit synchronization results and preserve
  `native_gas_reserve` rather than treating all native balance as trade capital.
- wallet-to-exchange and exchange-to-wallet flows respect configured deposit
  reserves and capital deadbands through their planners.

These operations must remain separate from read services even when they reuse
the same Web3 contracts.

## Relevant tests

```bash
pytest tests/test_rpc_planner.py
pytest tests/test_rpc_amount_conversion.py tests/test_rpc_action_results.py tests/test_rpc_trade_executor_safety.py
pytest tests/test_tx_sender.py tests/test_nonce_retry.py tests/test_rpc_simulation_service.py
pytest tests/test_bot_rpc_port_actions.py tests/test_wrapped_native_deposit.py
```

Run `pytest tests/` before deploying any change to transaction or balance
behavior.
