# Configuration

## Loading Flow

- `settings/bot_config.py:load_bot_config()` reads `pair` from `.env`.
- It loads `configs/params_{pair}.json` into `BotConfig`.
- It injects `log_dir_path = trade_logs/trades_{pair}.csv`.

If a field is missing or extra fields are present, dataclass construction fails.

## Environment Variables (`.env`)

| Variable | Purpose |
|----------|---------|
| `pair` | Selects `configs/params_{pair}.json` |
| `BINANCE_API_KEY` / `BINANCE_API_SECRET` | Binance API credentials |
| `PRIVATE_KEY` | Wallet private key for EVM tx signing |
| `{NETWORK}_RPC` | RPC URL (for example `BSC_RPC`, `SONIC_RPC`, `BASE_RPC`) |
| `CAPITAL_TARGETS_PATH` (optional) | Runtime capital policy JSON override |

## Pair Config Schema (`configs/params_{pair}.json`)

The dataclass in `settings/bot_config.py` is the source of truth.

### Trading and PnL

| Field | Meaning |
|------|---------|
| `deposit_token_amount` | `'full'` or fixed amount for execution phase |
| `test_deposit_token_amount` | Simulation amount used in plan phase |
| `min_expected_pnl` | Minimum scaled PnL after gas (USD) |
| `discrepancy_global_threshold` | Signed discrepancy threshold for simulation entry |
| `max_deposit_amnt` | Capital target used by policy sync/rebalance |

### Timing and Scheduling

| Field | Meaning |
|------|---------|
| `short_interval` | Fast retry delay (seconds) |
| `interval` | Normal loop delay (seconds) |
| `long_interval` | Long delay on negative conditions (seconds) |
| `vol_window_seconds` | Volatility lookback window |
| `twap_period` | TWAP lookback period |
| `zero_discrep_counter_need` | Legacy discrepancy counter parameter |

### Market Guards

| Field | Meaning |
|------|---------|
| `vol_threshold` | Max allowed annualized volatility |
| `twap_drawdown_limit` | Max tolerated drawdown vs TWAP |
| `skip_vol_check` | Disable volatility gate for the pair |
| `deposit_ratio_thershold` | Max vault deposit ratio (legacy typo in key) |

### Rebalance / Hedge

| Field | Meaning |
|------|---------|
| `min_paired_pct_binance` | Minimum paired reserve ratio on Binance |
| `min_deposit_wallet_to_rebalance` | Wallet minimum before reserve considered healthy |
| `futures_share` | Spot/futures capital split hint |
| `futures_symbol` | Futures symbol used by hedge checks |
| `gas_amount_buy` | Gas top-up nominal amount hint |
| `min_diff_for_rebalance_spot_futures` | Legacy parameter for disabled path |

### Pair Identity / Routing

| Field | Meaning |
|------|---------|
| `symbol` | Strategy pair id |
| `main_pair` | Main Binance route symbol |
| `additional_pair` | Optional bridge symbol for two-leg sell |
| `additional_token_name` | Intermediate token name for additional route |
| `deposit_token_name` | Deposit token symbol |
| `paired_token_name` | Paired token symbol |

### Network / Contracts / Wallets

| Field | Meaning |
|------|---------|
| `network` | Network name (`BSC`, `SONIC`, `BASE`, etc.) |
| `CHAIN_ID` | EVM chain id |
| `MY_ADDRESS` | Bot wallet |
| `SECOND_ADDRESS` | Optional second wallet for paired-token checks |
| `DEPOSIT_ADDRESS` | Exchange deposit address |
| `vault_address`, `pool_id` | Main protocol contracts |
| `deposit_token_adress`, `paired_token_adress`, `gas_token_adress` | Token addresses (legacy `adress` spelling kept for compatibility) |
| `vault_abi_path`, `token_abi_path`, `pool_abi_path` | ABI JSON file paths |
| `deposit_token_decimals`, `paired_token_decimals` | Config decimals (runtime reads on-chain decimals too) |

## Capital Policy Runtime Override

`core/capital_policy.py` reads JSON from:

- `CAPITAL_TARGETS_PATH` if set
- otherwise `/shared/capital_targets.json`

Example:

```json
{
  "THEUSDC": 1500,
  "THEUSDT": 1000,
  "SUSDC": 0
}
```

Rules:

- `0` applies immediately (effectively disable trading for pair target)
- non-zero values apply only if change exceeds 10%
- checked on interval (default 60 seconds)

## Active Pair Files in Repository

- `configs/params_THEUSDC.json`
- `configs/params_THEUSDT.json`
- `configs/params_THEETH.json`
- `configs/params_AVNTUSDC.json`
- `configs/params_SUSDC.json`
- `configs/NO_params_ETHUSDC.json` (disabled template)

## Notes

- Action execution toggle in `ArbBot.step()` uses `getattr(config, "enable_action_execution", False)`.
- `BotConfig` currently does not declare this field; absent field means plan-only mode.
