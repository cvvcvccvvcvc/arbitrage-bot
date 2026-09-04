# Exchange adapter

Read this when changing Binance prices, balances, filters, orders, routes,
withdrawals, or exchange-side recovery.

The Binance adapter owns python-binance calls, symbol metadata, order
normalization, routed spot trades, balances, and withdrawals. Strategy and
workflow code must use `ExchangeTradingService` (the canonical import) and
depend on `app/ports/exchange.py`, not raw Binance response dictionaries.

## Component map

| Module | Responsibility |
| --- | --- |
| `binance_gateway.py` | thin calls to the python-binance client |
| `binance_read_service.py` | prices, spot/futures balances, fee and symbol metadata |
| `planner.py` | pure order, route, withdrawal, and hedge decisions |
| `binance_executor.py` | execute a normalized market-order request and parse fills |
| `binance_action_service.py` | sell routes, funding, withdrawals, and hedge actions |
| `sell_executor.py` | action-phase handling of reserve shortages and sell modes |
| `BinanceClient.py`, `exchange_trading_service.py` | compatibility facade and canonical import |

Port protocols and facade rules are in
[Architecture § Ports](architecture.md#ports-and-adapter-facades).

## Reads and pricing

`BinanceReadService` initializes identity and fees, then primes paired spot,
paired futures, and available deposit-spot caches.

`get_price()` has two modes:

- direct pair: ticker price of `config.symbol`;
- routed pair: `main_pair_price / additional_pair_price`.

For example, `THEBNB` values THE in BNB using `THEUSDT / BNBUSDT`.
Routed planning includes fees for both legs. Execution passes full first-leg
proceeds to the second and does not subtract the planned fee again.

`get_token_price_usd()` is the single USD-price resolver exposed through
`ExchangeReadPort` and used by the bot, exchange actions, and trade logger.
USDT/USDC resolve to 1 without a ticker read; other tokens try USDT and then
USDC, accepting a positive price or raising when neither pair yields one.

Application services use the canonical port methods directly: policy sync
plans then executes a withdrawal, rebalance calls `withdraw_for_rebalance`,
and spot recovery calls `hedge_spot_if_needed`. Legacy Binance method names
remain adapter wrappers, not alternative application execution paths. Planning
and deposit funding require their declared result dataclasses. Empty or untyped
hedge results are reported as a failed hedge with changed balance state, never
as a successful hedge.

`get_balance()` returns free spot balance or the configured futures position.
For deposit spot, `exchange_deposit_token_reserve` is subtracted and the result
is floored at zero. `refresh_balance_cache()` updates the three cached values
used for reporting and post-trade snapshots.

## Symbol metadata and order normalization

The general market-order path reads symbol metadata once per lookup, extracts
`LOT_SIZE`, floors base-asset sells to the
step size, and floors quote-asset buys to quote precision. The current
`SymbolMeta` contract does not carry Binance minimum-notional limits, so this
path relies on Binance to reject an undersized generic order. Focused reserve
and hedge planners apply their own strategy minimums before reaching it; do not
mistake those checks for complete exchange-filter validation.

`build_market_order_request()` derives the side from the asset being sold:

- selling the base asset produces `SELL`;
- selling the quote asset produces `BUY`;
- an asset absent from the pair is an error.

Do not reimplement float-based rounding in an orchestrator. Binance filter
logic belongs in the adapter planners.

## Sell route

`plan_market_sell_route()` returns one or two typed legs:

- direct: sell `paired_token_name` on `symbol`;
- routed: sell paired token on `main_pair`, then sell the asset received from
  that leg on `additional_pair`.

`BinanceActionService.market_sell()` executes those legs and aggregates the
fills into `SellExecutionResult`. Callers consume `sold`, `received`, asset
names, execution status, skip reason, and optional raw responses. They should
not interpret vendor dictionaries.

## Reserve-aware sell execution

After the on-chain trade, paired output may not yet be fully available on
Binance. `ExchangeSellPlanExecutor` calls the pure
`domain/planners/sell_execution.py` planner and supports three modes:

| Mode | Behavior |
| --- | --- |
| `single` | existing exchange balance covers the required amount plus fee buffer; sell once |
| `split` | sell the executable portion, rebalance the remainder, confirm arrival, then sell the rest |
| `wait_then_single` | a split leg would be below minimum notional; rebalance and sell once |

Waiting is stop-aware: two-second polls and a 3,600-second default timeout.
Arrival is confirmed from balance growth against the pre-transfer balance and
expected top-up. No confirmed top-up returns a non-executed typed result.

The trade orchestrator treats total `sold <= 0` as action failure and marks
balances changed.

## Capital sync, withdrawals, and hedging

Exchange actions split plan from execution:

- policy sync calculates whether/what to withdraw before submitting it;
- deposit-token funding calculates the missing USD amount and respects order
  minimums;
- reserve rebalance calculates the required transfer and available balance;
- spot hedge calculates whether paired inventory exceeds the strategy
  condition before selling.

Withdrawal destinations and network are configuration-sensitive. Defaulting to
`MY_ADDRESS` is adapter behavior, but callers must still verify the live Binance
account, coin, network, and address before enabling actions.

`withdraw_for_policy_sync()` still exposes a dictionary compatibility result;
new app code should use explicit plan and execute methods.

## Error semantics

- Missing symbol metadata, impossible side selection, unknown sell mode, and
  invalid route configuration are hard errors.
- A planner skip is an expected result, not an exception.
- A timed-out or stop-interrupted balance wait raises and is mapped by the
  calling action workflow.
- A failed post-rebalance sell returns `executed=false` with a reason so the
  bot can preserve an unhealthy/changed balance state.
- Raw Binance errors should gain context at the adapter boundary but must not be
  converted into a successful empty result.
