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
Routed planning includes fees for both legs. Execution uses the confirmed
first-leg proceeds with the intermediate-balance buffers described below;
it does not subtract the planner's fee estimate again.

Direct-pair entry planning does not use `get_price()` or the last-trade ticker.
`get_best_bid_price()` supplies only the cheap prefilter. After the exact vault
simulation, `get_market_sell_quote()` normalizes the planned quantity with
`build_market_order_request()`, consumes current bids in descending order, and
returns typed gross proceeds, VWAP, depth cost, commission, and net proceeds.
Insufficient depth in the 100-level snapshot is an error rather than a partial
quote. Routed pairs do not yet implement this exact quote path.

The quote uses Binance's signed `GET /api/v3/account/commission` response,
including standard, special, tax, taker, and seller components. Only the
standard component receives the configured discount. BNB discounting is
assumed only when it is enabled for account and symbol and the current BNB
balance, valued conservatively at the `BNB{quote}` bid, covers the estimated
discounted standard fee with a 20% balance cushion. An unavailable commission
endpoint fails the candidate closed; inability to prove sufficient BNB falls
back to the exact undiscounted rate. See Binance's
[commission FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/commission_faq.md)
and [order-book endpoint](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#order-book).

`get_recent_1s_price_points()` reads at most 1,000 one-second Binance klines for
the direct symbol. The domain planner, not the adapter, converts these points
into the configured execution-horizon standard deviation.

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

For the second routed leg, execution caps the previous fill to the observed
free intermediate balance after a `0.999` factor and `0.01` absolute buffer.
Failure to read that balance falls back to the factored planned amount.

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

The trade orchestrator requires a typed result, a finite positive `sold`,
`executed=true`, and no `skip_reason`. Otherwise it marks balances changed and
does not log a completed trade or update the successful-trade gas baseline.

### Incomplete and unknown execution

`BinanceOrderExecutor.execute_market_order()` explicitly requests Binance's
`FULL` response and reads `executedQty`, `cummulativeQuoteQty`, and every fill's
`commission`/`commissionAsset`. A request of 10 tokens with 3 filled reports 3,
never 10. Amounts and commissions must be finite and non-negative; a `FILLED`
order must have positive executed amounts, and any executed response must carry
FULL commission details. `OrderFill.completed` is true only for `FILLED`.
Amounts remain gross fills; confirmed commissions are carried separately as
typed `ExchangeFee` values.

`BinanceActionService.market_sell()` checks fill assets and stops the route
after an incomplete leg. If a later leg fails, it preserves the confirmed first
sale and returns a non-empty `skip_reason`. `SellExecutionResult.received` counts
only confirmed final deposit-token proceeds; an intermediate USDT fill remains
in the raw order data. Zero confirmed proceeds after a timeout do not establish
that no conversion happened remotely. Route results retain commissions from
every confirmed leg.

`ExchangeSellPlanExecutor._execute_split_sell()` subtracts the first actual fill,
preserves a later skip/error together with the first confirmed amounts, and
checks stop before rebalance. A first-order exception propagates without a
full-amount second attempt. An incomplete first result stops the split too.
`executed=true` records a confirmed sale, not completion of the whole workflow.
Completed split results retain commissions from both sells.

The [order](../tests/test_binance_executor.py),
[route](../tests/test_binance_market_sell_route.py),
[split](../tests/test_bot_sell_execution_plan.py) and
[connected trade](../tests/test_trade_workflow.py) regressions check these
boundaries, including an external effect followed by a lost response.

`BinanceOrderExecutor` now persists `newClientOrderId` and request parameters
before calling the SDK. A response must match that identity, symbol and side.
Only a parsed terminal status (`FILLED`, `CANCELED`, `REJECTED`, `EXPIRED` or
`EXPIRED_IN_MATCH`) clears the reservation. Pending/partial responses, malformed
fills and uncertain errors retain it across fresh adapters and process restarts.
The [shared action barrier](architecture.md#durable-action-barrier) then prevents
other orders, Binance withdrawals and EVM submissions using the same state file.

Binance's [error contract](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md)
distinguishes API rejection from unknown execution. HTTP 400 with `-1013`, or
`-2010` without a duplicate-order message, clears this rejected attempt and
re-raises the error. A duplicate identity, timeout/5xx or another unclassified
error remains blocked. No replacement order or automatic status inference is
performed. Recovery uses the recorded identity and the
[operator procedure](operations.md#unresolved-action-recovery).

`BinanceGateway.withdraw()` similarly persists `withdrawOrderId` before the
request. Errors and malformed responses retain it. A non-empty exchange
withdrawal ID confirms acceptance. Ordinary calls clear the submission
reservation at that boundary; wrapped-native BNB/ETH capital-sync and rebalance
calls retain it until the RPC owner observes destination credit. The retained
record blocks a fresh runtime and all monetary adapters if the process dies
during that wait. After observed credit it is cleared before the wrap
transaction records its own EVM identity.

## Capital sync, withdrawals, and hedging

Exchange actions split plan from execution:

- policy sync calculates whether/what to withdraw before submitting it;
- deposit-token funding for `THEETH` and `THEBNB` calculates the missing USD
  amount and buys through available USDT/USDC balances above its order minimum;
- reserve rebalance calculates the required transfer and available balance;
- spot hedge calculates whether paired inventory exceeds the strategy
  condition before selling.

The funding path is also the owner for a confirmed residual USDT balance after
a terminal partial second leg in `THEETH` or `THEBNB`. On the next eligible
capital sync it replans from remote wallet and exchange balances, buys only the
remaining deposit-token deficit, then replans the withdrawal. It does not need
the prior process's in-memory route result.

Policy-sync withdrawals use the configured deadband as their minimum USD
amount. The legacy reserve-rebalance withdrawal path has a separate fixed rule:
the planned withdrawal must be strictly greater than USD 500.

Withdrawal destinations and network are configuration-sensitive. Defaulting to
`MY_ADDRESS` is adapter behavior, but callers must still verify the live Binance
account, coin, network, and address before enabling actions.

`withdraw_for_policy_sync()` still exposes a dictionary compatibility result;
new app code should use explicit plan and execute methods.

Deposit funding may try another quote when preparation finds no usable balance,
but stops after an order exception or incomplete fill. It reports only confirmed
amounts and preserves `buy_failed:*` or `order_incomplete`; no confirmation is
not proof of no execution. Capital sync may replan after a confirmed terminal
outcome; the shared barrier rejects every subsequent submission while an order
is unresolved, including a withdrawal attempted by recovery in the same step.

Spot hedge propagates an incomplete route as `sell_failed:*`, preserving the
confirmed sale. `SpotHedgeActionService` returns `state="changed"` without an
immediate rebalance/retry after that failure. Ordinary reserve shortage still
uses the existing bounded rebalance flow.

Runtime P&L values the confirmed commissions in their actual charged assets
(including BNB) through `get_token_price_usd()`. The planner continues to use
the configured taker-fee estimate before execution; that estimate is not
subtracted a second time from confirmed proceeds.

## Error semantics

- Missing symbol metadata, impossible side selection, unknown sell mode, and
  invalid route configuration are hard errors.
- A planner skip is an expected result, not an exception.
- A timed-out or stop-interrupted `ExchangeSellPlanExecutor` balance wait raises
  and is mapped by the calling trade workflow.
- The separate spot-hedge recovery wait polls for at most 120 seconds and maps
  an unconfirmed arrival to `state="changed"`; it has no direct stop-event
  check beyond its injected interruptible sleep.
- A failed post-rebalance sell returns `executed=false` with a reason so the
  bot can preserve an unhealthy/changed balance state.
- Raw Binance errors should gain context at the adapter boundary but must not be
  converted into a successful empty result.
