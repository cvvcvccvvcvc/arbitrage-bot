# On-chain adapter

Read this when changing RPC reads, simulation, base-unit conversion,
transactions, approvals, transfers, or receipt handling.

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
| `rpc_approval_executor.py` | ERC-20 approve transaction helper |
| `rpc_simulation_service.py` | storage-slot discovery and `eth_call` trade simulation |
| `tx_sender.py` | build, estimate, sign, broadcast once, and confirm inclusion |

Port rules are in [Architecture § Ports](architecture.md#ports-and-adapter-facades);
typed action results are in `app/ports/rpc_models.py`.

## Facade initialization

`rpcClient` loads `PRIVATE_KEY`, `{network}_RPC`, optional fallback endpoints,
and configured ABIs; constructs the provider and contracts; applies addresses,
chain ID, decimals, and wrapped-native behavior; then composes read and action
services. The provider bounds connection and response waits, validates every
endpoint's chain ID, and sticks to a working endpoint. When the active endpoint
does not answer within the short hedge delay, the same request starts on the
next endpoint and the first response wins. Immutable chain-ID and client-version
responses are cached so Web3 validation does not repeat those network calls in
the transaction path. A raw-transaction hedge always reuses the exact signed
bytes, so it cannot change the transaction hash or nonce.

DNS resolution is controlled by the container runtime rather than the Python
HTTP timeout. Deployments must use the bounded resolver settings in
[operations](operations.md#example-docker-lifecycle).

`MY_ADDRESS` is the primary wallet. `SECOND_ADDRESS` is optional in current
configuration and is only attached when non-empty. `DEPOSIT_ADDRESS` is the
exchange deposit destination for wallet-to-Binance transfers.

Token and LP decimals are read from the deployed contracts during facade
initialization. Pair-JSON decimal fields are not consumed by `rpcClient` and
are not automatically checked against the chain.

The loader does not prove network/address ownership or that `PRIVATE_KEY`
matches `MY_ADDRESS`; deployment must.

### ABI provenance

Restore missing ABIs from a verified source for the exact chain and address;
never infer compatibility from another pair. The THEETH files were obtained
from Sourcify on 2026-09-04 with creation/runtime bytecode `match` on chain 56:

- [ICHIVault `0x4fFF…9654d`](https://sourcify.dev/server/v2/contract/56/0x4fFF5696F74c85fd617385842C58d3FB4B29654d?fields=abi,compilation), solc 0.7.6, match ID 30478247.
- [AlgebraPool `0x7523…c63D6`](https://sourcify.dev/server/v2/contract/56/0x752328a1E16D38933789860B8C09f6F2cC6c63D6?fields=abi,compilation), solc 0.7.6, match ID 1270834.

The offline [startup check](../tests/test_runtime_startup.py) consumes the
tracked ABI paths with real Web3 encoding/decoding. It cannot verify a later
on-chain upgrade or prove that the configured addresses are the intended pair.

## Amount and unit rules

- ERC-20 amounts crossing the RPC boundary are integer base units.
- Conversion uses contract-reported token decimals and rounds down when
  creating base units.
- A `"full"` vault trade retains one indivisible deposit-token base unit in the
  wallet to tolerate a one-unit difference between adjacent RPC balance views.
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

## SUSDC vault planning snapshot

`get_vault_planning_snapshot()` is limited to the validated token1-deposit
orientation used by Sonic USDC→S. It pins `getTotalAmounts()`, pool
`globalState()`, and Algebra oracle `getTimepoints()` to one block. The
plugin address and Vault TWAP periods are refreshed from chain on a 60-second
cache; the snapshot records the block at which those parameters were observed.

The reader ports TickMath and OracleLibrary integer rounding. It values one
whole S in raw USDC at the current integer tick, primary TWAP tick, and optional
auxiliary TWAP tick, then supplies their maximum as the ICHI pool valuation
price. It also retains the sqrt-price spot for the discrepancy prefilter and
deposit-ratio observation. This local price model chooses a candidate size;
the exact pinned-block Vault simulation remains the final contract-behavior
check.

## Simulation

Entry planning simulates the same vault cycle before any transaction is sent.
`RpcSimulationService` discovers the vault storage slots required to model the
call state, then performs `eth_call` simulation for a base-unit deposit amount.
`VaultSimulationOrchestrator` coordinates readiness and returns human-readable
deposit/paired outputs plus realized price.

Every planning simulation uses the exact base-unit amount retained for later
execution. Deposit, `totalSupply`, and overridden withdraw calls are pinned to
one block so the modeled state cannot change between calls. The two `eth_call`
operations are isolated: the withdraw override reproduces newly minted shares
and total supply but cannot carry the deposit-token transfer from the first
call. The simulator therefore adds the new shares' proportional part of that
missing transfer (`deposit_amount * shares // new_supply`) to the withdraw
output. The focused
[simulation regression](../tests/test_rpc_simulation_service.py) checks this
correction in both token orientations and pins all reads to one block.

Slot behavior:

- slot scanning is bounded by `VAULT_SLOT_SCAN_MAX=200`;
- a failed readiness state may be rediscovered after
  `VAULT_SLOT_REDISCOVERY_INTERVAL_SEC=300`;
- the initial discovery amount is `test_deposit_token_amount` converted to base
  units; this small amount is only for slot discovery and the wallet-minimum
  guard, never for trade PnL;
- if the wallet is below that test amount, discovery is deferred; once the
  balance recovers, readiness retries immediately instead of waiting 300
  seconds;
- planning failure returns a rejected `simulation_failed` decision; it never
  falls through to a real transaction; errors identify whether the failing
  simulation stage was deposit, total-supply read, or overridden withdraw.

Storage layout is implementation-specific. Treat a vault upgrade as a
simulation compatibility change, not only an address edit.

## Transaction sender

`EvmTxSender` centralizes this sequence:

1. get the pending nonce, but never go below the next nonce established by a
   receipt already confirmed by this sender;
2. fetch gas price and build transaction parameters;
3. build the transaction once and reuse Web3's included gas estimate;
4. apply a `1.5x` gas-limit multiplier;
5. sign with `PRIVATE_KEY`;
6. broadcast the raw transaction;
7. poll for inclusion;
8. require receipt `status == 1`.

Failure rules:

- an explicit contract revert during estimation is re-raised;
- the exact arithmetic panic `0x11` is retried up to three times;
- a non-revert estimation failure falls back to a 600,000 gas limit;
- a nonce-related send failure checks the original signed hash; a matching
  transaction continues through receipt confirmation;
- a failed, empty or mismatched lookup raises an unresolved-submission error
  containing that hash. The sender never changes the nonce and broadcasts a
  second transaction for the same invocation;
- an `already known` response is treated as evidence of broadcast, then the
  mempool/receipt path continues;
- a matching receipt with status 0 or 1 consumes its nonce. The shared sender
  advances an in-process monotonic floor before clearing the durable action;
  if a later RPC response regresses below that floor, it is logged and ignored.
  This protects sequential vault, approval, wrap and wallet-transfer actions
  from briefly inconsistent failover RPC backends;
- inclusion polling is bounded, with a 600-second default timeout; it polls at
  0.5 seconds for the first four seconds, then backs off to two seconds;
- a receipt with failed status is an error, not success.

Executors use this sender unless a use case has distinct documented semantics
and tests. A fresh process still initializes from RPC state; an unresolved
action remains the cross-process safety barrier and requires reconciliation.

`send_with_nonce_retry()` retains its existing name for callers, but no longer
retries with a refreshed nonce. A lookup timeout or a transaction not visible to
the queried node is insufficient evidence to repeat a monetary action. The
[JSON-RPC contract](https://ethereum.org/en/developers/docs/apis/json-rpc/#eth_gettransactionbyhash)
allows a null transaction result; refusing a new-nonce resend is our safety
decision, not proof that the first submission succeeded. This can interrupt a
recoverable nonce conflict and require reconciliation.

Before broadcasting, the sender durably reserves the signed transaction hash,
chain ID, sender, nonce, destination and value. The returned broadcast hash must
match. A matching included receipt with status 0 or 1 clears the reservation;
timeout, send error or identity mismatch retains it after releasing the live
lock. A reverted receipt is terminal evidence of failure, not a successful
trade. The [shared barrier](architecture.md#durable-action-barrier) blocks later
orders, transfers and transactions until
[operator reconciliation](operations.md#unresolved-action-recovery).

Transaction inclusion polling and the fixed waits inside the vault trade use
ordinary sleeps, not the process stop event. They are bounded, but shutdown can
remain inside an in-flight action until the wait completes or the container
terminates it. Treat every forced stop as a possible partial external action.

`ContractFunction.build_transaction()` performs `eth_estimateGas` when `gas` is
absent. The sender reuses that result and applies the multiplier; it does not
call `estimate_gas()` a second time. A fallback rebuild supplies its gas limit
explicitly so Web3 does not retry estimation implicitly.

## ICHI trade action

`RpcTradeExecutor` executes the capital-moving vault cycle:

1. submit the vault deposit;
2. decode the one confirmed `Deposit` event for the configured vault, sender
   and recipient, then use its exact positive `shares` value;
3. only when that event is absent, read the confirmed LP balance and poll up to
   five times with two-second waits;
4. submit the vault withdrawal for the resolved shares;
5. decode the matching `Withdraw` event, require its shares to equal the
   submitted withdrawal, and map `amount0`/`amount1` to the configured tokens;
6. fall back to receipt-local ERC-20 transfers when the `Withdraw` event is
   absent;
7. only on the legacy missing-`Deposit`-event path, use post-transaction balance
   deltas as a bounded final fallback;
8. return typed `TradeInfo`.

The normal confirmed-event path makes no token or LP balance reads between the
deposit and withdrawal. Multiple matching events, non-positive deposit shares,
or mismatched withdrawal shares fail safely. The balance-delta fallback retries
five times with two-second waits. Unresolved output fails; it never manufactures
a successful zero result.

The app then sells paired output. On-chain success does not imply full trade
success; the Binance sell has its own result.

The [connected vault check](../tests/test_vault_workflow.py) uses real facade
construction, tracked ABIs, Web3 signing/encoding and receipt decoding with a
controlled RPC transport. It covers both deposit orientations, integer amounts,
delayed LP/balance visibility, reverted transactions, unavailable receipts and
nonce errors after a simulated external effect. After a confirmed withdrawal
revert it constructs a fresh RPC facade over the retained balances and runs the
real LP-unwind planner/orchestrator/action; a second recovery call submits
nothing. It does not execute contract bytecode, prove chain finality, or restart
the entire bot through all capital/recovery owners. Additional cases construct
a fresh sender after a lost receipt or nonce error and prove that the original
external deposit cannot be followed by another broadcast while unresolved.

## Approvals, transfers, and wrapped native

- `RpcApprovalExecutor` submits an ERC-20 approval transaction. It does not
  inspect the existing allowance, and current runtime orchestration does not
  invoke it automatically.
- `RpcWalletTransferExecutor` owns sends from the wallet to the Binance deposit
  address, including policy-sync transfers.
- The Sonic wrapped-paired special case unwraps `wS` before sending native `S`
  to Binance and keeps its planner reserve; it does not use the ordinary ERC-20
  transfer branch. Spot recovery counts both wrapped balance and exactly the
  native balance that this planner can transfer, excluding the USD 3 gas
  reserve and below-minimum tail. Rebalance supplies the current Binance paired
  price to this transfer, avoiding an extra pool `eth_call` after unwrap while
  using the same reserve calculation for observation and execution.
- wrapped-native deposit pairs use explicit synchronization results and preserve
  `native_gas_reserve` rather than treating all native balance as trade capital.
- after an accepted wrapped-native Binance withdrawal, the incoming-balance
  observer confirms the durable withdrawal identity before submitting the wrap.
  No callback runs on timeout, so the retained withdrawal blocks restart and
  requires reconciliation; a wrap submission has its own durable EVM identity.
- Gas top-up is skipped for both the wrapped-paired special case and configured
  wrapped-native deposit pairs; their native balance is managed by the
  corresponding synchronization/transfer flow.
- wallet-to-exchange and exchange-to-wallet flows respect configured deposit
  reserves and capital deadbands through their planners.

These operations must remain separate from read services even when they reuse
the same Web3 contracts.
