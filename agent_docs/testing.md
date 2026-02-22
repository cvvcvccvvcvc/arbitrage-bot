# Testing

## Running Tests

```bash
pytest tests/
pytest tests/test_plan_logic.py
pytest tests/test_calculators.py
pytest tests/test_bot_pretrade_and_simulation_guards.py
pytest tests/test_bot_amount_handling.py
pytest tests/test_nonce_retry.py
```

## Current Automated Coverage

### `tests/test_plan_logic.py`
Pure plan math tests (fast, deterministic):
- net sell price calculation
- signed discrepancy (+/-) behavior
- simulation PnL percent math
- USD scaling with gas subtraction
- discrepancy and PnL gates

### `tests/test_calculators.py`
Pure utility calculators:
- signed discrepancy semantics in `calculate_discrepancy`
- volatility/TWAP gate behavior
- order planning (`single/split/wait_then_single`)
- legacy expected PnL helper

### `tests/test_bot_pretrade_and_simulation_guards.py`
Bot planning guards/orchestration behavior:
- skip-vol mode behavior
- slot rediscovery retry path
- negative/below-threshold discrepancy rejects without simulation
- below-min-expected-pnl rejects
- simulation scaling uses full wallet target amount

### `tests/test_bot_amount_handling.py`
Execution amount handling:
- `step()` does not execute action when action toggle is disabled
- `execute_trade()` full mode uses exact wallet base units
- fixed amount mode converts correctly to integer base units

### `tests/test_nonce_retry.py`
Mocked retry logic for nonce conflict/duplicate-broadcast handling.

### `tests/test_price_stream.py` and `tests/test_volatility.py`
Manual/live-style tests that rely on running market data stream.

## Manual Scripts

| Script | Purpose |
|--------|---------|
| `scripts/simulate_price_v2.py` | Simulate vault deposit/withdraw and compare with Binance |
| `scripts/test_predictions.py` | Prediction/simulation validation against market snapshots |
| `scripts/capital_manager.py` | Multi-bot capital allocation / conversion utility |
| `discrepancy_checker_runner.py` | Standalone discrepancy monitor without trading |

Example commands:

```bash
python scripts/simulate_price_v2.py --loop --interval 30
python scripts/test_predictions.py
python discrepancy_checker_runner.py
```
