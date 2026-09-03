# Exchange adapter

## Boundary

The Binance adapter owns python-binance calls, Binance symbol metadata, order
normalization, routed spot trades, balances, withdrawals, and translation into
internal result models. Strategy and workflow code must not depend on raw
Binance response dictionaries.

The runtime imports `ExchangeTradingService` from
`adapters/exchange/binance/exchange_trading_service.py`. It aliases the concrete
`BinanceTradingService` facade. `BinanceClient` remains a compatibility alias
for older scripts and tests and should not be used by new code.

## Component map

| Module | Responsibility |
| --- | --- |
| `binance_gateway.py` | thin calls to the python-binance client |
| `binance_read_service.py` | prices, spot/futures balances, fee and symbol metadata |
| `planner.py` | pure order, route, withdrawal, and hedge decisions |
| `binance_executor.py` | execute a normalized market-order request and parse fills |
| `binance_action_service.py` | sell routes, funding, withdrawals, and hedge actions |
| `sell_executor.py` | action-phase handling of reserve shortages and sell modes |
| `BinanceClient.py` | facade construction plus legacy alias |
| `exchange_trading_service.py` | canonical runtime import |

The facade uses multiple inheritance to compose read and action services. This
is current compatibility structure, not a reason to mix read calculations into
new action methods.

## Port contract

`app/ports/exchange.py` separates capabilities:

- `ExchangeReadPort`: executable price, balances, cache refresh, identifying
  attributes, and taker fee;
- `ExchangeActionPort`: market sell, routed deal, policy/rebalance withdrawals,
  policy funding, spot hedge, and raw asset withdrawal;
- `ExchangePort`: their composed runtime surface;
- `ExchangeSellExecutionPort`: the smaller surface needed by the sell-plan
  executor.

Use the narrowest protocol a service needs. Tests should provide fakes at the
port boundary rather than monkeypatching python-binance internals.

## Gateway

`BinanceGateway` deliberately exposes only the vendor operations the adapter
uses:

- trade fee lookup;
- symbol ticker lookup;
- spot asset balance;
- futures position information;
- symbol metadata;
- order creation;
- withdrawal.

Adding a Binance endpoint starts here only after an internal use case and port
contract are clear. Gateway methods should remain transport-thin.

## Reads and pricing

`BinanceReadService` initializes token/symbol identity from `BotConfig`, reads
taker fees, and primes three caches: paired spot, paired futures, and available
deposit spot.

`get_price()` has two modes:

- direct pair: ticker price of `config.symbol`;
- routed pair: `main_pair_price / additional_pair_price`.

For example, `THEBNB` values THE in BNB using `THEUSDT / BNBUSDT`.
Routed pricing adds the taker commissions of both legs for planning. Execution
passes the full proceeds from the first leg into the second and lets Binance
charge account commission normally; it does not manually reduce the second-leg
quantity by the planned fee again.

`get_balance()` returns free spot balance or the configured futures position.
For deposit spot, `exchange_deposit_token_reserve` is subtracted and the result
is floored at zero. `refresh_balance_cache()` updates the three cached values
used for reporting and post-trade snapshots.

## Symbol metadata and order normalization

The adapter reads `LOT_SIZE` and `NOTIONAL` filters and represents numeric
limits as `Decimal`. `build_market_order_request()` and related planners decide
side, floor quantities to Binance step size, respect precision, and reject
invalid/minimum quantities before the executor calls `create_order`.

`determine_side()` derives the side from the asset being sold:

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

Waiting is stop-aware and bounded. Defaults are a two-second poll and a
3,600-second timeout. After a rebalance, arrival is confirmed from balance
growth relative to the pre-transfer balance and expected top-up. An unexpected
overshoot gets a short grace period before deciding whether enough balance is
available. No confirmed top-up returns a non-executed typed result rather than
pretending the sell succeeded.

The trade orchestrator treats total `sold <= 0` as action failure and marks
balances changed.

## Capital sync, withdrawals, and hedging

Exchange action methods are split into plan and execute phases where practical:

- policy sync calculates whether/what to withdraw before submitting it;
- deposit-token funding calculates the missing USD amount and respects order
  minimums;
- reserve rebalance calculates the required transfer and available balance;
- spot hedge calculates whether paired inventory exceeds the strategy
  condition before selling.

Withdrawal destinations and network are configuration-sensitive. Defaulting to
`MY_ADDRESS` is adapter behavior, but callers must still verify the live Binance
account, coin, network, and address before enabling actions.

Policy funding/withdrawal results are typed where current contracts exist;
`withdraw_for_policy_sync()` still exposes a dictionary compatibility result.
New app code should prefer the explicit plan plus execute methods.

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

## Relevant tests

```bash
pytest tests/test_binance_planner.py
pytest tests/test_binance_gateway.py tests/test_binance_executor.py tests/test_binance_market_sell_route.py
pytest tests/test_bot_sell_execution_plan.py tests/test_binance_spot_hedge_flow.py
```

Use `pytest tests/` before deployment when exchange behavior changes.
