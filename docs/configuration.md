# Configuration reference

Read this when changing `.env`, `BotConfig`, pair JSON, addresses, units, or
runtime defaults.

## Loading model

`settings/bot_config.py` is the only production configuration loader.
`load_bot_config()` loads `.env`, reads lowercase `pair`, opens
`configs/params_{pair}.json`, injects
`log_dir_path=trade_logs/trades_{pair}.csv`, and constructs `BotConfig`.

Missing required fields and unknown fields fail startup. Fields with dataclass
defaults may be omitted. Type annotations are not runtime schema validation, so
review JSON value types and units.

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
| `ACTION_STATE_PATH` | yes | absolute persistent pending-action path, shared by all bots using the same funds; its parent directory must exist |
| `OPERATIONAL_JOURNAL_PATH` | yes | absolute path to the append-only SQLite operational journal; its parent directory must already exist |
| `APP_REVISION` | no | deployed commit identifier stored with each runtime run; set it to the image's Git SHA |
| `BSC_RPC` | for BSC pairs | RPC endpoint selected from `network` |
| `SONIC_RPC` | for Sonic pairs | RPC endpoint selected from `network` |
| `BASE_RPC` | for Base pairs | RPC endpoint selected from `network` |
| `{network}_RPC_FALLBACKS` | no | comma-separated backup endpoints tried after a bounded transport failure |
| `RPC_HTTP_CONNECT_TIMEOUT_SEC` | no, default `2` | per-endpoint HTTP connect timeout |
| `RPC_HTTP_READ_TIMEOUT_SEC` | no, default `3` | per-endpoint HTTP response timeout |
| `RPC_HEDGE_DELAY_SEC` | no, default `0.1` | start the next RPC endpoint if the active one has not answered yet |
| `RPC_SLOW_REQUEST_SEC` | no, default `2` | warning threshold for successful RPC calls |
| `CAPITAL_TARGETS_PATH` | no | overrides `/shared/capital_targets.json` |
| `DEPOSIT_RATIO_CHECKS_PATH` | no | overrides `/shared/deposit_ratio_checks.jsonl` |

The RPC variable name is derived exactly as `{network}_RPC`. Tracked
configurations use uppercase network names, so the variables above are also
uppercase.

RPC endpoints are checked against the pair's `CHAIN_ID` before first use. The
transport performs one HTTP attempt per endpoint. If the active endpoint has
not answered by `RPC_HEDGE_DELAY_SEC`, the next endpoint starts in parallel
and the first response wins; the winner becomes the active endpoint. Immutable
`eth_chainId` and client-version responses are cached. JSON-RPC errors such as
contract reverts are returned to the caller and do not trigger another attempt.
For `eth_sendRawTransaction`, a hedge may submit the exact same signed bytes to
the next endpoint; its transaction hash, nonce, and durable action identity
remain unchanged.

The action-state path is validated by `FileActionGuard`; there is no ephemeral
default or bypass flag. Missing configuration or unavailable storage prevents
submission. Use a local persistent filesystem with POSIX file locks; configure
the mounts and recovery procedure in
[operations](operations.md#unresolved-action-recovery).

The operational journal path is validated during startup. The process opens a
short SQLite transaction per event and uses rollback-journal mode with full
sync. Put it on a local persistent filesystem. Do not place it on NFS or an
ephemeral container layer. Multiple pair processes may append to one database;
each row carries the run ID and symbol.

### Operator utilities

Copy `.env.example` to `.env`. Never commit `.env`, private keys, API secrets,
or RPC URLs containing credentials.

## Pair JSON schema

The field spelling below is exact. Several names retain historical typos or
capitalization because changing them is an interface migration.

### Entry and execution

| Field | Type / unit | Meaning |
| --- | --- | --- |
| `deposit_token_amount` | `"full"`, `"optimal"`, or numeric-compatible value | actual on-chain deposit amount; `"full"` uses wallet balance minus one base unit; `"optimal"` is limited to the validated Sonic USDC→S vault and chooses locally before one exact simulation |
| `test_deposit_token_amount` | deposit-token units | small amount used only for storage-slot discovery and the wallet-minimum guard |
| `discrepancy_global_threshold` | percentage points | cheap direct-pair gross-best-bid prefilter (routed pairs retain fee-adjusted pricing); comparison is strict `>` |
| `min_expected_pnl` | USD | minimum full-size expected PnL after exact modeled commission, depth, last gas baseline, and latency reserve; comparison is `>=` |
| `latency_horizon_seconds` | seconds | delay horizon used to calculate market-move returns; must be positive when latency risk is enabled |
| `latency_risk_lookback_seconds` | one-second observations, `2..1000` | recent Binance kline window; it must leave at least 120 horizon returns |
| `latency_risk_sigma_multiplier` | non-negative multiplier | number of horizon standard deviations reserved from expected PnL; `0` disables the reserve |
| `latency_risk_floor_bps` | non-negative basis points | minimum reserve applied after scaling horizon volatility; requires a positive sigma multiplier |
| `route_min_increment_usd` | USD | minimum modeled advantage required before SUSDC uses its two-leg alternative; current value is `0.05` |
| `enable_action_execution` | boolean, default `false` | gates the main vault `deposit -> withdraw -> sell` action after plan acceptance |

This flag is not a global read-only mode. Capital sync and pre-trade recovery
run before the main-entry gate and may still move funds.

The planner binds one exact integer base-unit amount into the accepted
execution plan. Fixed and `"full"` amounts are resolved directly.
`"optimal"` uses the retained vault snapshot, both SUSDC exit routes, Binance
depth and free Spot S to choose locally, then exact-simulates only the selected
amount.

Latency risk currently supports direct Binance pairs only. Enabling it on a
routed pair fails configuration at startup. SUSDC uses a six-second horizon,
900 observations, and a `1.0` sigma multiplier; its discrepancy prefilter is
`0.01%`, while the final economic threshold remains `0.20 USD`.

### Timing

| Field | Unit | Meaning |
| --- | --- | --- |
| `short_interval` | seconds | delay selected by short-wait recovery paths |
| `interval` | seconds | normal delay; SUSDC uses 5 seconds for economic misses |
| `long_interval` | seconds | delay after planning/data failures and non-economic rejection |

`no_wait` is not a configuration value; it maps to a fixed two-second minimum
delay. Capital sync has a fixed 1,200-second minimum interval in `app/bot.py`
unless a policy update detected during the current step triggers it.

### Entry guards and market data

| Field | Type / unit | Meaning |
| --- | --- | --- |
| `skip_vol_check` | boolean, default `false` | bypass volatility warm-up and gate |
| `vol_threshold` | strategy volatility unit | upper volatility condition when the gate is enabled |
| `vol_window_seconds` | seconds | rolling window consumed by `VolatilityService` |
| `twap_period` | seconds | TWAP lookback and part of initial warm-up |
| `twap_drawdown_limit` | ratio/strategy threshold | price-vs-TWAP drawdown condition |

When `additional_pair` is non-empty, the runtime disables the TWAP drawdown
check because the direct stream is not the final routed price. Every tracked
pair currently sets `skip_vol_check=true`.

Deposit ratio remains an observed value in
`/shared/deposit_ratio_checks.jsonl`; it is no longer a configuration field
or an upper entry gate.

### Symbols and pricing route

| Field | Meaning |
| --- | --- |
| `symbol` | bot identity and exact key used in the capital-policy JSON |
| `main_pair` | Binance pair for the paired token against the route quote |
| `deposit_token_name` | human symbol of the token deposited into the vault |
| `paired_token_name` | human symbol received from the vault and sold on Binance |
| `additional_pair` | optional Binance pair used to convert routed price into deposit-token terms |
| `additional_token_name` | human symbol associated with the additional pricing leg |
| `alternative_main_pair` | optional first symbol evaluated alongside the normal SUSDC route |
| `alternative_additional_pair` | quote-to-deposit conversion symbol for that alternative |
| `alternative_token_name` | intermediate asset sold by the alternative second leg |
| `futures_symbol` | futures instrument used by balance/hedge reads where applicable |

An empty `additional_pair` selects direct pricing. `THEBNB` and `THEETH` route
through `THEUSDT` plus a deposit-token/USDT leg; the other tracked pairs are
direct. SUSDC additionally evaluates the validated `SUSDT -> USDCUSDT` exit.
The three `alternative_*` fields are all-or-none and currently accept only
that route with `deposit_token_amount="optimal"` on SUSDC.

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
| `deposit_token_decimals` | integer | required declared precision for review/compatibility; runtime queries the token contract |
| `paired_token_decimals` | integer | required declared precision for review/compatibility; runtime queries the token contract |

`RpcReadService.get_price()` currently interprets `globalState()[0]`; supplying
an ABI for a pool with only Uniswap-style `slot0()` is not supported.

`rpcClient` calls `decimals()` on the deployed deposit, paired, and LP
contracts and uses those values for conversions. The loader does not compare
the JSON declarations with the returned values, so a mismatch is an operator
configuration error even though runtime conversion follows the contracts.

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
| `exchange_deposit_token_reserve` | deposit-token units, default `0.0` | amount preserved on Binance during capital movement; configure it above the active network withdrawal fee when a flow can otherwise drain the free balance |

`max_deposit_amnt` is not the simulated test amount and does not cap
`TradePlanOrchestrator` directly. The current in-memory target starts at this
value, then changes whenever the external policy contains a different value.

### Observability

| Field | Type | Meaning |
| --- | --- | --- |
| `enable_trade_csv_logging` | boolean, default `false` | write rows to the injected `trade_logs/trades_{pair}.csv` |
| `enable_deposit_ratio_check_logging` | boolean, default `true` | append pre-trade ratio observations to shared JSONL |
| `log_dir_path` | injected string | generated by the loader; do not maintain it in pair JSON |

The tracked pair files explicitly enable deposit-ratio JSONL and omit the trade
CSV flag, so trade CSV remains off through its default.

### Removed legacy fields

These unused fields have been removed from `BotConfig` and the tracked pair
JSON files:

- `zero_discrep_counter_need`;
- `gas_amount_buy`;
- `min_diff_for_rebalance_spot_futures`;
- `futures_share`.

Remove them from any separately maintained deployment configs when updating
the code. The loader intentionally rejects unknown keys; it does not silently
accept obsolete settings. No active strategy parameters changed.

Authoritative pair parameters are in `configs/params_*.json`.

Capital-policy schema, publication, and failure semantics are owned by the
[capital manager](../../capital-manager/docs/capital-policy-contract.md).

## Safe configuration workflow

Before a live start:

1. select exactly one pair and verify its network and chain ID;
2. compare every contract and account address with authoritative deployment
   records;
3. confirm token decimals and Binance symbol/filter compatibility;
4. set `enable_action_execution=false` for the diagnostic start;
5. use non-production authority or otherwise prevent capital sync and recovery
   from moving funds; the flag in step 4 disables only the main vault trade;
6. validate RPC/Binance reads and inspect the selected capital target;
7. confirm shared paths are mounted and writable;
8. re-enable actions only as an explicit deployment change.

Changing a tracked pair file changes live behavior and should receive the same
review as code. See [Server operations](operations.md) for the complete
preflight and rollback sequence.
