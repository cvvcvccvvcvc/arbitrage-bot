# Configuration reference

## Loading model

`settings/bot_config.py` is the only production configuration loader.
`load_bot_config()`:

1. loads `.env` with `python-dotenv`;
2. reads the lowercase environment variable `pair`;
3. opens `configs/params_{pair}.json`;
4. injects `log_dir_path=trade_logs/trades_{pair}.csv`;
5. constructs `BotConfig` directly from the JSON object.

The construction is strict about field names: missing required fields and
unknown extra fields raise at startup. Type annotations are not runtime schema
validation, so JSON values must still be reviewed for the intended boolean,
number, string, address, and unit types.

`pair` is case-sensitive on a case-sensitive filesystem. The tracked names are
`AVNTUSDC`, `SUSDC`, `THEBNB`, `THEETH`, `THEUSDC`, and `THEUSDT`.

## Environment variables

### Bot runtime

| Variable | Required | Purpose |
| --- | --- | --- |
| `pair` | yes | suffix of `configs/params_{pair}.json` |
| `BINANCE_API_KEY` | yes for live runtime | Binance reads and actions |
| `BINANCE_API_SECRET` | yes for live runtime | Binance authentication |
| `PRIVATE_KEY` | yes for on-chain actions | signs EVM transactions; must correspond to `MY_ADDRESS` |
| `BSC_RPC` | for BSC pairs | RPC endpoint selected from `network` |
| `SONIC_RPC` | for Sonic pairs | RPC endpoint selected from `network` |
| `BASE_RPC` | for Base pairs | RPC endpoint selected from `network` |
| `CAPITAL_TARGETS_PATH` | no | overrides `/shared/capital_targets.json` |
| `DEPOSIT_RATIO_CHECKS_PATH` | no | overrides `/shared/deposit_ratio_checks.jsonl` |

The RPC variable name is derived exactly as `{network}_RPC`. Tracked
configurations use uppercase network names, so the variables above are also
uppercase.

### Utilities and research

`SUBGRAPH_API_KEY` is used by `scripts/discover_ichi_vaults.py`; it is not read
by the bot. Utility scripts may share Binance and RPC credentials, but they are
not imported into production startup.

Copy `.env.example` to `.env`. Never commit `.env`, private keys, API secrets,
or RPC URLs containing credentials.

## Pair JSON schema

The field spelling below is exact. Several names retain historical typos or
capitalization because changing them is an interface migration.

### Entry and execution

| Field | Type / unit | Meaning |
| --- | --- | --- |
| `deposit_token_amount` | `"full"` or numeric-compatible value | actual on-chain deposit amount; `"full"` uses the current wallet balance |
| `test_deposit_token_amount` | deposit-token units | fixed amount used for storage-slot discovery, simulation, and the wallet-minimum guard |
| `discrepancy_global_threshold` | percentage points | minimum signed net Binance-vs-pool discrepancy; comparison is strict `>` |
| `min_expected_pnl` | USD | minimum scaled PnL after the last gas baseline; comparison is `>=` |
| `enable_action_execution` | boolean, default `false` | when false, accepted plans are logged but no trade action begins |

The planner scales simulated PnL to current wallet balance. If
`deposit_token_amount` is a fixed number instead of `"full"`, plan notional and
execution notional can therefore differ. This is existing behavior and should
be reviewed before introducing fixed-amount configurations.

### Timing

| Field | Unit | Meaning |
| --- | --- | --- |
| `short_interval` | seconds | delay selected by short-wait recovery paths |
| `interval` | seconds | normal loop delay and heartbeat size during long deposit-ratio waits |
| `long_interval` | seconds | delay after normal plan rejection or planning failure |

`no_wait` is not a configuration value; it maps to a fixed two-second minimum
delay. Capital sync has a fixed 1,200-second minimum interval in `app/bot.py`
unless a policy update triggers it immediately. The deposit-ratio rejection
sleep is fixed at 3,600 seconds.

### Entry guards and market data

| Field | Type / unit | Meaning |
| --- | --- | --- |
| `deposit_ratio_thershold` | ratio from 0 to 1 | skip when measured vault deposit ratio is strictly greater; historical typo is required |
| `skip_vol_check` | boolean, default `false` | bypass volatility warm-up and gate |
| `vol_threshold` | strategy volatility unit | upper volatility condition when the gate is enabled |
| `vol_window_seconds` | seconds | rolling window consumed by `VolatilityService` |
| `twap_period` | seconds | TWAP lookback and part of initial warm-up |
| `twap_drawdown_limit` | ratio/strategy threshold | price-vs-TWAP drawdown condition |

When `additional_pair` is non-empty, the runtime disables the TWAP drawdown
check because the direct stream is not the final routed price. Every tracked
pair currently sets `skip_vol_check=true`.

### Symbols and pricing route

| Field | Meaning |
| --- | --- |
| `symbol` | bot identity and exact key used in the capital-policy JSON |
| `main_pair` | Binance pair for the paired token against the route quote |
| `deposit_token_name` | human symbol of the token deposited into the vault |
| `paired_token_name` | human symbol received from the vault and sold on Binance |
| `additional_pair` | optional Binance pair used to convert routed price into deposit-token terms |
| `additional_token_name` | human symbol associated with the additional pricing leg |
| `futures_symbol` | futures instrument used by balance/hedge reads where applicable |

An empty `additional_pair` selects direct pricing. `THEBNB` and `THEETH` route
through `THEUSDT` plus a deposit-token/USDT leg; the other tracked pairs are
direct.

### Network and contracts

| Field | Type | Meaning |
| --- | --- | --- |
| `network` | string | selects `{network}_RPC` and network-specific gas pricing behavior |
| `CHAIN_ID` | integer | EVM chain ID used for transaction construction |
| `pool_id` | string | pool identifier retained by the current integration |
| `vault_address` | EVM address | ICHI vault contract |
| `deposit_token_adress` | EVM address | deposit ERC-20; historical `adress` spelling is required |
| `paired_token_adress` | EVM address | paired ERC-20; historical spelling is required |
| `gas_token_adress` | EVM address | wrapped/native gas-token contract used by gas flows |
| `vault_abi_path` | repository path | vault ABI JSON |
| `token_abi_path` | repository path | ERC-20 ABI JSON |
| `pool_abi_path` | repository path | pool ABI JSON expected to expose `globalState()` |
| `deposit_token_decimals` | integer | decimal precision used for base-unit conversion |
| `paired_token_decimals` | integer | decimal precision used for base-unit conversion |

`RpcReadService.get_price()` currently interprets `globalState()[0]`; supplying
an ABI for a pool with only Uniswap-style `slot0()` is not supported.

### Accounts and transfer destinations

| Field | Meaning |
| --- | --- |
| `MY_ADDRESS` | primary EVM wallet; must match `PRIVATE_KEY` for signed actions |
| `SECOND_ADDRESS` | optional secondary wallet used by configured recovery/transfer paths; may be empty |
| `DEPOSIT_ADDRESS` | Binance deposit destination used for wallet-to-exchange transfers |

Addresses are operationally coupled to the selected network and Binance
account. A syntactically valid but wrong address is not detected by the config
loader.

### Capital, reserves, and gas

| Field | Type / unit | Meaning |
| --- | --- | --- |
| `max_deposit_amnt` | USD target | startup/fallback wallet capital target; can be hot-replaced by policy |
| `capital_sync_deadband_usd` | USD, default `495.0` | no-action band around the wallet target |
| `min_paired_pct_binance` | ratio/strategy threshold | reserve-state condition for paired inventory on Binance |
| `min_deposit_wallet_to_rebalance` | deposit-token units | reserve-state threshold used before rebalance |
| `wrapped_native_deposit` | boolean, default `false` | enables native/wrapped synchronization for a native deposit asset |
| `native_gas_reserve` | native-token units, default `0.0` | amount preserved for transaction gas |
| `exchange_deposit_token_reserve` | deposit-token units, default `0.0` | amount preserved on Binance during capital movement |

`max_deposit_amnt` is not the simulated test amount and does not cap
`TradePlanOrchestrator` directly. The current in-memory target starts at this
value, then changes whenever the external policy contains a different value.

### Observability

| Field | Type | Meaning |
| --- | --- | --- |
| `enable_trade_csv_logging` | boolean, default `false` | write rows to the injected `trade_logs/trades_{pair}.csv` |
| `enable_deposit_ratio_check_logging` | boolean, default `true` | append pre-trade ratio observations to shared JSONL |
| `log_dir_path` | injected string | generated by the loader; do not maintain it in pair JSON |

The current pair files omit both logging flags, so trade CSV is off and
deposit-ratio JSONL is on through defaults.

### Required legacy fields

These fields are still required by `BotConfig` and therefore appear in pair
JSON, but no production Python module currently reads them:

- `zero_discrep_counter_need`;
- `gas_amount_buy`;
- `min_diff_for_rebalance_spot_futures`;
- `futures_share`.

They are compatibility schema, not active strategy knobs. Removing them safely
requires changing the dataclass and every pair file together, then running the
full test suite. Do not assign them new meaning merely because they already
exist.

## Current tracked profiles

This table is a snapshot of the tracked files, not a recommendation for live
capital allocation:

| Symbol | Network | Target USD | Deadband USD | Ratio gate | Min PnL USD | Wrapped native |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `AVNTUSDC` | Base | 1000 | 495 | 0.95 | 0.2 | no |
| `SUSDC` | Sonic | 1000 | 495 | 0.95 | 0.2 | no |
| `THEBNB` | BSC | 4000 | 100 | 0.95 | 0.3 | yes |
| `THEETH` | BSC | 4000 | 100 | 0.95 | 0.2 | no |
| `THEUSDC` | BSC | 1083 | 495 | 0.98 | 0.3 | no |
| `THEUSDT` | BSC | 1083 | 495 | 0.98 | 0.3 | no |

All use `deposit_token_amount="full"`,
`discrepancy_global_threshold=0.1`, `skip_vol_check=true`, and
`enable_action_execution=true`.

## Capital-policy semantics

The file adapter expects one JSON object with non-negative numeric targets:

```json
{
  "AVNTUSDC": 1000,
  "SUSDC": 0
}
```

- The key must exactly equal `config.symbol`.
- Any numeric change is applied; the unused planner argument
  `update_threshold` does not suppress small changes.
- Zero is an active command: update target to zero and reconcile wallet capital
  back toward Binance.
- An unchanged value is ignored.
- A bad update keeps the last valid in-memory target.

The cross-service ownership and atomic-write requirement are in
[Capital manager boundary](../docs/capital-manager.md).

## Safe configuration workflow

Before a live start:

1. select exactly one pair and verify its network and chain ID;
2. compare every contract and account address with authoritative deployment
   records;
3. confirm token decimals and Binance symbol/filter compatibility;
4. set `enable_action_execution=false` for the diagnostic start;
5. validate RPC/Binance reads and inspect the selected capital target;
6. confirm shared paths are mounted and writable;
7. re-enable actions only as an explicit deployment change.

Changing a tracked pair file changes live behavior and should receive the same
review as code. See [Server operations](../docs/operations.md) for the complete
preflight and rollback sequence.
