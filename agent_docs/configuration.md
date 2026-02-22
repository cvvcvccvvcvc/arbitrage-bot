# Configuration

## Environment Variables (.env)

| Variable | Example | Purpose |
|----------|---------|---------|
| `pair` | `THEUSDC` | Trading pair (maps to config file) |
| `BINANCE_API_KEY` | | Binance API key |
| `BINANCE_API_SECRET` | | Binance API secret |
| `PRIVATE_KEY` | `0x...` | Wallet private key for on-chain txs |
| `BSC_RPC` | `https://...` | BSC RPC endpoint |
| `SONIC_RPC` | `https://...` | Sonic RPC endpoint |
| `CAPITAL_TARGETS_PATH` | `/shared/capital_targets.json` | Capital policy file (optional) |

## Pair Config — configs/params_{pair}.json

### Trading Parameters

| Field | Type | Description |
|-------|------|-------------|
| `deposit_token_amount` | str/float | `"full"` (use all wallet balance) or fixed amount |
| `test_deposit_token_amount` | float | Simulation amount used in plan-phase v2 simulation |
| `min_expected_pnl` | float | Minimum simulated PnL (USD) to execute trade |
| `discrepancy_global_threshold` | float | Entry gate threshold for signed discrepancy (`signed_discrepancy > threshold`) |
| `deposit_ratio_thershold` | float | Max vault deposit ratio (note: typo in field name) |
| `max_deposit_amnt` | int | Initial max deposit amount (USD), overridden by capital policy |

### Timing

| Field | Type | Description |
|-------|------|-------------|
| `short_interval` | int | Seconds: fast recheck delay |
| `interval` | int | Seconds: normal delay between steps |
| `long_interval` | int | Seconds: long delay for bad conditions |
| `vol_window_seconds` | int | Volatility calculation window |
| `twap_period` | int | TWAP calculation period |
| `zero_discrep_counter_need` | int | Zero-discrepancy steps before long wait |

### Market Conditions

| Field | Type | Description |
|-------|------|-------------|
| `vol_threshold` | float | Max annualized volatility to trade |
| `twap_drawdown_limit` | float | Max drawdown from TWAP (negative, e.g., -0.005) |
| `skip_vol_check` | bool | Skip volatility check entirely (default: false) |

### Rebalancing

| Field | Type | Description |
|-------|------|-------------|
| `min_paired_pct_binance` | float | Min paired token % on Binance before rebalance |
| `min_deposit_wallet_to_rebalance` | float | Min wallet balance before Binance withdrawal |
| `futures_share` | float | Spot/futures capital allocation (0.5 = 50/50) |
| `futures_symbol` | str | Binance futures symbol for hedging |
| `gas_amount_buy` | float | USD amount to buy when gas is low |

### Pair Identity

| Field | Type | Description |
|-------|------|-------------|
| `symbol` | str | Trading pair name (e.g., "THEUSDC") |
| `main_pair` | str | Binance spot pair (e.g., "THEUSDC") |
| `additional_pair` | str | Indirect route pair (empty = direct trading) |
| `additional_token_name` | str | Intermediate token name for indirect pairs |
| `deposit_token_name` | str | e.g., "USDC", "USDT", "ETH" |
| `paired_token_name` | str | e.g., "THE", "AVNT", "S" |

### Contract Addresses

| Field | Type | Description |
|-------|------|-------------|
| `vault_address` | str | ICHI vault contract |
| `pool_id` | str | AMM pool contract (Algebra/Uniswap V3) |
| `deposit_token_adress` | str | Deposit token ERC20 (note: typo in field name) |
| `paired_token_adress` | str | Paired token ERC20 (note: typo in field name) |
| `gas_token_adress` | str | Gas/native token address |
| `vault_abi_path` | str | Path to vault ABI JSON |
| `token_abi_path` | str | Path to ERC20 ABI JSON |
| `pool_abi_path` | str | Path to pool ABI JSON |

### Network & Accounts

| Field | Type | Description |
|-------|------|-------------|
| `network` | str | "BSC" or "SONIC" |
| `CHAIN_ID` | int | Chain ID (56 for BSC) |
| `MY_ADDRESS` | str | Bot's wallet address |
| `SECOND_ADDRESS` | str | Secondary address (monitoring) |
| `DEPOSIT_ADDRESS` | str | Binance deposit address |
| `deposit_token_decimals` | int | Deposit token decimal places |
| `paired_token_decimals` | int | Paired token decimal places |

## Active Pairs

| Pair | Network | Direct? | Notes |
|------|---------|---------|-------|
| THEUSDC | BSC | Yes | Primary pair |
| THEUSDT | BSC | Yes | skip_vol_check=true |
| AVNTUSDC | BSC/SONIC | Yes | |
| SUSDC | SONIC | Yes | wS token handling |
| THEETH | BSC | Indirect | Uses additional_pair |
| ~~ETHUSDC~~ | — | — | Disabled (NO_ prefix in filename) |

## Adding a New Pair

1. Create `configs/params_{PAIR}.json` with all fields from BotConfig
2. Set addresses: vault, pool, tokens, deposit address
3. Ensure ABIs exist in `abis/` (use `abis/get_abi.py` to fetch)
4. Set `pair={PAIR}` in `.env`
5. Run `python main.py` — bot auto-discovers vault storage slots on startup

## Capital Policy File

Runtime-updatable JSON at `CAPITAL_TARGETS_PATH`:
```json
{
    "THEUSDC": 1500,
    "THEUSDT": 1000,
    "SUSDC": 0
}
```
- Values in USD
- Set to 0 to immediately halt trading for a pair
- Checked every 60 seconds by running bots
- Changes > 10% trigger update
