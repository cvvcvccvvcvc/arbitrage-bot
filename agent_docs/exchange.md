# Exchange Integration — infra/BinanceClient.py

The `BinanceClient` class (~280 lines) handles all Binance spot and futures operations.

## Initialization

- Loads `BINANCE_API_KEY` / `BINANCE_API_SECRET` from env
- Supports `additional_pair` for indirect trading routes (e.g., THE → USDT → USDC)
- Caches taker fees for main pair and additional pair via `get_trade_fee()`

## Price Queries

### get_price(specific_symbol=None) → float

- **Direct pair** (e.g., THEUSDC): returns ticker price
- **Indirect pair** (e.g., THEUSDC via THEUSDT + USDCUSDT): `main_pair_price / additional_pair_price`
- **Specific symbol**: returns price for any Binance symbol

## Market Orders

### market_sell(quantity) → dict

Handles single or two-leg trades:

**Direct pair:**
- Calls `deal_on_binance(symbol, quantity, paired_token)` directly

**Indirect pair (additional_pair set):**
1. Sell paired → additional token (e.g., THE → USDT) — main pair fee
2. Sell additional → deposit token (e.g., USDT → USDC) — additional pair fee
3. Aggregates results into single response

### deal_on_binance(symbol, quantity, asset_to_sell) → dict

Core market order execution:
1. Get lot size filters (minQty, stepSize, minNotional)
2. Determine side: SELL (selling base) or BUY (selling quote / buying base)
3. Floor quantity to step size
4. Create market order
5. Return normalized: `{sold, received, symbol, side, price, fee}`

## Balance Queries

### get_balance(deposit_or_paired, spot_or_futures='spot') → float

- **Spot**: queries account balances
- **Futures**: iterates position info to find matching symbol
- Caches last values for logging

## Futures Hedging

### sell_spot_if_needed(wallet_paired_balance)

Maintains futures short position balance:
```
position_diff = spot_balance + wallet_balance + futures_position
```
If `position_diff_usd > $6`: sell excess on spot to rebalance.

`futures_share` config controls allocation (e.g., 0.5 = 50% spot / 50% futures).

## Withdrawals

### withdraw_token_from_binance(deposit_or_paired, wallet_balance, max_deposit_amnt=None)

- Calculates amount needed based on capital policy
- For non-stable deposits: converts to USD
- Only withdraws if amount > $11 (avoid small withdrawal fees)
- Uses Binance withdrawal API

## Key Details

- Uses `Decimal` for quantity precision (floored to step size)
- Lot size filters queried per-symbol
- Fee structure: taker_fee cached at init, applied to PnL calculations
