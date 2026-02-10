# Testing

## Running Tests

```bash
pytest tests/                         # All tests
pytest tests/test_calculators.py      # Pure calculation tests (fast, no deps)
pytest tests/test_nonce_retry.py      # Nonce retry logic (mocked, no deps)
pytest tests/test_price_stream.py     # Price stream (requires Binance WebSocket)
pytest tests/test_volatility.py       # Volatility computation (requires price stream)
```

## Test Coverage

### tests/test_calculators.py (323 lines, 22 tests)

Pure function tests, no external dependencies. Fast and deterministic.

- **TestCalculateDiscrepancy** (8 tests): profitable/unprofitable trades, fee impact, edge cases
- **TestEvaluateVolatilityConditions** (6 tests): high vol, downtrend, no data, threshold edges
- **TestPlanOrders** (4 tests): single, split, wait_then_single strategies
- **TestCalculateExpectedPnl** (4 tests): positive/negative PnL, gas cost impact

### tests/test_nonce_retry.py (157 lines, 13 tests)

Mocked tests for `_send_with_nonce_retry()`. Critical for preventing double-spending.

- Normal send success
- "Already known/exists" handling (don't retry)
- Nonce error with TX in mempool (don't retry)
- Nonce error without TX (retry with incremented nonce)
- Non-nonce errors (raise immediately)
- Sonic RPC -32000 error handling
- Duplicate TX prevention scenario

### tests/test_price_stream.py (20 lines)

Manual integration test — requires live Binance WebSocket connection.
Tests `ensure_running()` and snapshot behavior.

### tests/test_volatility.py (25 lines)

Manual integration test — requires running price stream with data.
Tests 100 iterations of vol/TWAP computation.

## Manual Testing

### fast_test.py

Runs the bot without `initial_reset` (skips first rebalance cycle). Useful for quick iteration.

```bash
python fast_test.py
```

### discrepancy_checker_runner.py

Standalone discrepancy monitoring without trading. Useful for observing market conditions.

## Utility Scripts (scripts/)

| Script | Purpose |
|--------|---------|
| `capital_manager.py` | Multi-bot capital allocation, stablecoin conversion |
| `simulate_price_v2.py` | Simulate vault deposit/withdraw, compare with Binance price |
| `simulate_price.py` | Earlier version of vault simulation |
| `test_predictions.py` | Prediction accuracy testing |
| `test_volume_dep.py` | Volume dependency analysis |

```bash
python scripts/capital_manager.py --total-capital 4000 --dry-run
python scripts/simulate_price_v2.py --loop --interval 30
```
