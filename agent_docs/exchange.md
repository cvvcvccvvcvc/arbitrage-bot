# Exchange Integration (`adapters/exchange/binance`)

Current runtime exchange adapter is Binance-based and exposed via `ExchangeTradingService`.

## Module Map

- `BinanceClient.py`
  - Defines `BinanceTradingService`
  - Exports backward-compatible alias `BinanceClient`
  - Composes read + action services, gateway, order executor
- `binance_read_service.py`
  - Price/balance/symbol metadata reads
- `binance_action_service.py`
  - Sell execution, withdraw flows, hedge flows
- `planner.py`
  - Pure Binance planning helpers (no API calls)
- `binance_executor.py`
  - Effectful order placement (`create_order`)
- `binance_gateway.py`
  - Thin python-binance transport wrapper
- `sell_executor.py`
  - Action executor for `single/split/wait_then_single` sell plans
- Alias/shim modules:
  - `binance_trading_service.py`
  - `exchange_trading_service.py`
  - `binance_sell_plan_executor.py`
  - `exchange_sell_plan_executor.py`

## Read Side (`BinanceReadService`)

### Responsibilities

- Initialize pair metadata and taker fee(s)
- Resolve direct vs additional-pair routing setup
- Read current market prices
- Read spot/futures balances
- Build `SymbolMeta` for order planning
- Refresh explicit balance cache fields used by logger snapshot

### Key Methods

- `get_price(specific_symbol=None)`
  - direct pair: `symbol`
  - additional route: `main_pair / additional_pair`
  - explicit symbol pass-through when `specific_symbol` is provided
- `get_balance(deposit_or_paired, spot_or_futures='spot', specific_symbol=None)`
- `refresh_balance_cache()`
- `get_symbol_meta(symbol)`

## Pure Planning (`planner.py`)

### Order Request Planning

- `build_market_order_request(symbol_meta, amount_to_sell, asset_to_sell)`
- Handles:
  - `SELL` when selling base asset (floors quantity to step)
  - `BUY` when selling quote asset (uses `quoteOrderQty`)

### Sell Route Planning

- `plan_market_sell_route(...)`
- Direct pair -> one leg
- Additional-pair mode -> two legs:
  1. paired -> additional token
  2. additional token -> deposit token

### Withdraw / Hedge Planning

- `plan_withdraw_for_policy_sync(...)`
- `plan_withdraw_for_rebalance(...)`
- `plan_spot_hedge_sell(...)`

All are deterministic and unit-tested without Binance API.

## Action Side (`BinanceActionService`)

### Market Sell

`market_sell(quantity)`:

1. Builds route plan via `plan_market_sell_route(...)`
2. Executes each leg through `deal_on_exchange(...)`
3. Aggregates into `SellExecutionResult`

`deal_on_exchange(...)`:

1. Reads `SymbolMeta`
2. Builds `OrderRequest` via planner
3. Executes market order through `BinanceOrderExecutor`
4. Returns typed `OrderFill`

### Withdraw Flows

- Rebalance path:
  - `plan_rebalance_withdraw(...)`
  - `execute_rebalance_withdraw(...)`
  - wrapper: `withdraw_token_from_binance(...)` / `withdraw_for_rebalance(...)`
- Policy-sync path:
  - `plan_policy_sync_withdraw(...)`
  - `execute_policy_sync_withdraw(...)`
  - wrapper: `withdraw_token_for_policy_sync(...)` / `withdraw_for_policy_sync(...)`

### Spot Hedge Flow

- Decision: `plan_spot_hedge_sell_if_needed(wallet_paired_balance)`
- Execution: `execute_spot_hedge_sell(decision)`
- Public wrapper: `sell_spot_if_needed(...)` / `hedge_spot_if_needed(...)`

### USD Price Resolution for Non-Stable Deposit Tokens

`_get_token_price_usd(token_name)` uses fallback chain:

1. `{TOKEN}USDT`
2. `{TOKEN}USDC`

Used in withdraw and hedge logic to avoid false decisions on non-stable deposit tokens.

## Order Executor (`BinanceOrderExecutor`)

- Sends `create_order` with either:
  - `quantity` (SELL)
  - `quoteOrderQty` (BUY)
- Normalizes response into `OrderFill`.

## Gateway (`BinanceGateway`)

Minimal wrapper over python-binance methods:

- `get_trade_fee`
- `get_symbol_ticker`
- `get_asset_balance`
- `futures_position_information`
- `get_symbol_info`
- `create_order`
- `withdraw`

This isolates transport API from planning logic.

## Sell-Plan Executor (`ExchangeSellPlanExecutor`)

Used by `ArbBot.real_trade()` after on-chain trade returns paired token amount.

### Plan stage

`plan_sell_execution(paired_needed, paired_available)` calls `domain/planners/sell_execution.py:plan_orders(...)`.

### Execute stage

`execute_sell_plan(paired_amnt_returned, sell_plan)`:

- `single`: one market sell
- `split`: first sell available balance, rebalance, wait, second sell
- `wait_then_single`: rebalance + wait for top-up, then one sell

`_wait_for_exchange_paired_balance(...)` enforces timeout (`balance_wait_timeout_sec`, default 3600s).

## Public Runtime Entry

`app/runners/runner.py` imports:

- `ExchangeTradingService` from `adapters/exchange/binance/exchange_trading_service.py`

Today this alias maps to `BinanceTradingService`, but the import path keeps room for future non-Binance implementations.
