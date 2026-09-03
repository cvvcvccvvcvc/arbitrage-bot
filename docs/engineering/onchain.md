# On-chain adapter

## Boundary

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

`rpcClient` composes read and action services and retains its historical name as
a compatibility surface.

## Port contract

`app/ports/rpc.py` separates:

- read capabilities: token/LP/native balances, pool price, transaction/event
  information, and cache refresh;
- action capabilities: trade, rebalance transfers, approvals, gas operations,
  and wrapped-native synchronization;
- the composed `RpcPort` used by the runtime.

Typed action results are defined in `app/ports/rpc_models.py`. Runtime trade and
balance DTOs are in `app/models/trade_runtime.py`. Prefer these contracts over
adding dictionaries or exposing Web3 receipt shapes upward.

## Facade initialization

`rpcClient` receives `BotConfig` and:

1. loads `PRIVATE_KEY` and `{network}_RPC` from the environment;
2. creates the Web3 provider;
3. loads configured ABI files;
4. constructs vault, pool, deposit-token, paired-token, and gas-token contracts;
5. configures addresses, chain ID, decimals, and wrapped-native behavior;
6. composes read and action services.

`MY_ADDRESS` is the primary wallet. `SECOND_ADDRESS` is optional in current
configuration and is only attached when non-empty. `DEPOSIT_ADDRESS` is the
exchange deposit destination for wallet-to-Binance transfers.

The loader does not prove that an address belongs to the chosen network or that
`PRIVATE_KEY` matches `MY_ADDRESS`. Those are mandatory deployment checks.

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

Adding another pool family requires an explicit price-reader strategy, fixtures
for both ABIs, and tests of decimal/orientation behavior. Do not silently add a
fallback inside the existing method.

## Simulation

Entry planning simulates the same vault cycle before any transaction is sent.
`RpcSimulationService` discovers the vault storage slots required to model the
call state, then performs `eth_call` simulation for a base-unit deposit amount.
`VaultSimulationOrchestrator` coordinates readiness and returns human-readable
deposit/paired outputs plus realized price.

Runtime slot behavior:

- slot scanning is bounded by `VAULT_SLOT_SCAN_MAX=200`;
- a failed readiness state may be rediscovered after
  `VAULT_SLOT_REDISCOVERY_INTERVAL_SEC=300`;
- the initial discovery amount is `test_deposit_token_amount` converted to base
  units;
- planning failure returns a rejected `simulation_failed` decision; it never
  falls through to a real transaction.

Storage layout is contract-implementation-specific. A vault upgrade or new
vault implementation must be treated as a simulation compatibility change,
not only an address edit.

## Transaction sender

`EvmTxSender` centralizes transaction mechanics so executors do not invent their
own nonce, gas, or receipt policies.

The current sequence is:

1. get the pending nonce;
2. fetch gas price and build transaction parameters;
3. estimate gas;
4. apply a `1.5x` gas-limit multiplier;
5. sign with `PRIVATE_KEY`;
6. broadcast the raw transaction;
7. poll for inclusion;
8. require receipt `status == 1`.

Failure behavior is intentional:

- an explicit contract revert during estimation is re-raised;
- the exact arithmetic panic `0x11` is retried up to three times;
- a non-revert estimation failure falls back to a 600,000 gas limit;
- nonce-related send failures are retried up to three times with refreshed
  transaction state;
- an `already known` response is treated as evidence of broadcast, then the
  mempool/receipt path continues;
- inclusion polling is bounded, with a 600-second default timeout;
- a receipt with failed status is an error, not success.

Executors must use this sender unless a use case has materially different,
documented semantics and dedicated tests.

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

The balance-delta fallback also retries five times with two-second waits. If
outputs remain unresolved, the action fails; it must not manufacture a zero or
successful trade result.

The app action layer then sells the paired output. On-chain transaction success
therefore does not imply the entire arbitrage action succeeded; the Binance sell
has its own explicit result.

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

## Read caches and observations

The RPC facade maintains recent paired-token state used by post-trade logging.
Before a `BalanceSnapshot` is emitted, the execution action service attempts to
refresh the paired cache. Refresh failure is warned and the snapshot remains
explicit about the cached value; it does not fetch silently from inside the
logger.

Deposit-ratio measurement reads vault state through the RPC port and writes an
observation through the observability adapter. The logger is not part of RPC
transaction success semantics.

## Relevant tests

```bash
pytest tests/test_rpc_planner.py
pytest tests/test_rpc_amount_conversion.py tests/test_rpc_action_results.py tests/test_rpc_trade_executor_safety.py
pytest tests/test_tx_sender.py tests/test_nonce_retry.py tests/test_rpc_simulation_service.py
pytest tests/test_bot_rpc_port_actions.py tests/test_wrapped_native_deposit.py
```

Run `pytest tests/` before deploying any change to transaction or balance
behavior.
