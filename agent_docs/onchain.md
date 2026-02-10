# On-Chain Integration — infra/rpcClient.py

The `rpcClient` class (~420 lines) handles all blockchain interactions via web3.py.

## Initialization

- Connects to RPC via `{NETWORK}_RPC` env var (e.g., `BSC_RPC`, `SONIC_RPC`)
- Loads ABIs for vault, deposit token, paired token, pool
- Special case: Separate ABI for wS (wrapped S) on Sonic network
- Detects `t0_deposit` flag from `vault.allowToken0()` — determines parameter ordering

## Core Methods

### trade(deposit_token_amount) → TradeInfo

The main deposit → withdraw cycle:

1. `_deposit(amount)` — calls vault's `deposit(token0_amt, token1_amt)` (order depends on `t0_deposit`)
2. Wait 4s for block confirmation
3. Check LP balance (retry up to 5x with 2s delays — handles slow RPC)
4. `_withdraw(lp_amount)` — calls vault's `withdraw(shares, to_address)`
5. Parse Transfer event logs via `fetch_output()` to get returned amounts
6. Fallback: check balance deltas if event parsing returns empty (retry 5x)
7. Calculate realized price
8. Return `TradeInfo(deposit_returned, paired_returned, realized_price, receipts)`

### get_price() → float

Reads pool's `globalState()` to get `sqrtPriceX96` (Algebra/Uniswap V3 style):
- If `t0_deposit`: `price = (sqrtPrice / 2^96)^2 * 10^(deposit_decimals - paired_decimals)`
- If not: `price = (2^96 / sqrtPrice)^2 * 10^(paired_decimals - deposit_decimals)`

### deposit_to_binance(deposit_or_paired)

Transfers tokens from wallet to Binance deposit address.

**Special wS (wrapped S) handling on Sonic:**
1. Check if token is wS
2. Unwrap wS → S (native token) via `wS.withdraw()`
3. Keep ~$3 worth of S for gas
4. Send excess S as native transfer to Binance

**Regular tokens:** Check balance > $2, transfer entire balance.

### send_excess_deposit_to_binance(max_deposit_amnt, deposit_token_price_usd)

Capital policy enforcement:
- For non-stable deposits (ETH, wS): convert to USD for comparison
- Only sends if excess > $50 (avoid wasting gas on small amounts)

### get_balance(deposit_or_paired) → int

Returns raw token balance (with decimals). Supports: `'deposit'`, `'paired'`, `'lp'`, `'gas'`.

### get_total_amounts_in_vault() → (float, float)

Calls vault's `getTotalAmounts()` → returns (total_deposit, total_paired) with decimals removed.

## Transaction Handling

### _build_sign_send(func_tx) → receipt

1. Build tx dict (nonce, gasPrice, chainId)
2. Estimate gas — **if estimation reverts, re-raise immediately** (don't send doomed tx)
3. If estimation times out (RPC issue): use fallback gas (600k)
4. Multiply gas estimate by 1.5 for safety buffer
5. Sign with private key
6. Send via `_send_with_nonce_retry()`
7. Wait for inclusion (up to 10 min)
8. Verify receipt `status == 1`

### _send_with_nonce_retry(tx, max_retries=3)

Handles nonce conflicts and duplicate broadcasts (critical for Sonic RPC bug):

- **"already known" / "already exists"**: TX was broadcast despite error → return hash, don't retry
- **"nonce too low"**:
  - Check if TX is in mempool via `get_transaction()`
  - If found: return hash (already submitted)
  - If not found: retry with incremented nonce (up to 3x)
- **Other errors**: raise immediately

This prevents double-spending when RPC reports error but actually broadcast the transaction.

## Storage Slot Discovery

`_discover_vault_slots()` — auto-detects vault's ERC20 storage layout for simulation:

1. Read vault's `totalSupply()` — the known value to search for
2. Iterate storage slots 0-20, find slot where stored value matches
3. Assume OpenZeppelin ERC20 pattern: `_balances` mapping at `(supply_slot - 2)`
4. Compute storage key: `keccak256(abi_encode(address, mapping_slot))`
5. Verify by running a test simulation
6. Fallback: try all slot combinations if primary method fails
