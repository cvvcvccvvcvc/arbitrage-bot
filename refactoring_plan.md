Refactoring Plan — Arbitrage Bot

 Context

 This is a production financial system handling real money. The codebase has accumulated technical debt: magic numbers, Russian comments, code duplication, a bare except, inconsistent state management, and one confirmed data bug. Refactoring must preserve identical runtime behavior — zero logic changes. Each phase is independently committable and verifiable
 via the existing test suite + manual review.

 Confirmed Bug (will fix)

 infra/rpcClient.py:76 — self.paired_last = balance / self.paired_token_decimals divides by 18 instead of 10**18. This corrupts the paired_last cache used by TradeLogger for PnL percentage calculation. Every call to get_balance('paired') after init sets a wrong value (~5.5e16x too large). Affects logged pnl_pct and total_value_in_bot — doesn't affect trading
 decisions.

 ---
 Phase 1: Bug Fixes & Safety Hardening

 Risk: LOW — Fixes incorrect behavior, doesn't change control flow.

 1.1 Fix paired_last cache bug

 - File: infra/rpcClient.py:76
 - Change: balance / self.paired_token_decimals → balance / 10 ** self.paired_token_decimals

 1.2 Fix bare except

 - File: infra/bot.py:573
 - Change: except: → except Exception:
 - Why: Bare except catches SystemExit, KeyboardInterrupt — prevents graceful shutdown

 1.3 Fix incomplete fallback dict in real_trade()

 - File: infra/bot.py:367-370
 - Change: Add missing keys sold_asset, received_asset, raw to the fallback dict (match the complete dict at line 335-341)
 - Why: If this path executes, TradeLogger crashes on sell_order['raw'].get(...) with KeyError

 1.4 Add timeout to wait-for-balance loops

 - File: infra/bot.py:321-325 and 353-357
 - Change: Add max iteration counter (e.g., 60 iterations × 10s = 10 min). Raise or log+return if exceeded.
 - Why: Infinite loop if Binance deposit never arrives (network issue, wrong address, etc.)

 1.5 Fix operator precedence ambiguity in gas check

 - File: infra/bot.py:723
 - Change: Add explicit parentheses: (gas_balance_in_usdt < 1.5 and gas_token != 'S') or (gas_balance_in_usdt < 0.2 and gas_token == 'S')
 - Why: Current code works correctly due to Python precedence, but is confusing to read and easy to break during edits

 Verification: pytest tests/ must pass. Manual review of each change.

 ---
 Phase 2: Dead Code Removal

 Risk: VERY LOW — Removing unused code that can never execute.

 2.1 Remove commented-out rebalance_spot_futures()

 - File: infra/bot.py:620-696 — 77 lines of commented code + the pass at line 696
 - Also remove the call site comment at line 592

 2.2 Remove dead discrepency_checker() method

 - File: infra/bot.py:773-782 — Never called anywhere in codebase

 2.3 Remove stale comments

 - infra/bot.py:298 — # _, sell_order
 - infra/bot.py:310, 329, 362 — # _, sell_orderN comments
 - infra/bot.py:132 — # 6) trade block
 - infra/bot.py:769 — # print(total_deposit_amount, ...)
 - infra/BinanceClient.py:124-127 — Commented explanation block
 - infra/BinanceClient.py:147-153 — Commented dict template

 2.4 Remove unused import

 - runner.py:11 — Duplicate from loguru import logger

 Verification: pytest tests/ must pass. git diff review — only deletions.

 ---
 Phase 3: Translate Russian to English

 Risk: VERY LOW — Only changes strings in comments and log messages, not logic.

 All Russian strings across all files. Complete list:

 infra/bot.py (~20 strings)

 - Line 134: "---СДЕЛКА---" → "---TRADE---"
 - Line 157: # ЗАПУСКАЕМ / ПЕРЕЗАПУСКАЕМ TWM → # Start / restart price stream
 - Line 170: # СЧИТАЕМ VOL + TWAP. СВЕРЯЕМ → # Compute vol + TWAP, evaluate
 - Line 224: 'Была ошибка в ребалансе...' → 'Rebalance error. Setting long wait, will retry rebalance'
 - Line 294: 'Вернулось...' → 'Returned...'
 - Line 296-297: 'Резервов хватает. продаю' → 'Reserves sufficient, selling'
 - Line 301-304: All Russian comments about split logic → English
 - Line 308, 314, 317, 323, 332, 343, 348, 355, 358: Trade execution comments
 - Lines 537, 541, 544: rebalance() comments
 - Line 572, 586: Error messages
 - Line 606, 609: Reserve status messages
 - Lines 720-760: All get_more_gas_if_needed() messages

 infra/rpcClient.py (~10 strings)

 - Line 21, 24: Connection messages
 - Line 63: "ABIs загружены" → "ABIs loaded"
 - Line 76, 83: Balance-related
 - Line 149: Return percentage log
 - Line 297, 326, 333, 338, 340: Various messages

 infra/BinanceClient.py (~8 strings)

 - Lines 26-27, 32: Additional pair comments
 - Lines 118-120, 126: Order side comments
 - Lines 137, 145, 168: Sell log messages
 - Lines 232, 247, 264: Withdrawal messages

 infra/TradeLogger.py (~4 strings)

 - Line 99: "Сделка с убытком!" → "Losing trade!"
 - Line 101: "Прибыльная сделка!" → "Profitable trade!"
 - Line 110, 112, 128: File operation messages

 core/volatility.py (2 strings)

 - Lines 11, 20: "Недостаточно данных..." → "Insufficient data..."

 Verification: pytest tests/ must pass. Search for Cyrillic: grep -rP '[\x{0400}-\x{04FF}]' infra/ core/ should return nothing.

 ---
 Phase 4: Extract Constants

 Risk: LOW — Replace magic numbers with named constants. Same values, just named.

 4.1 Create constants at module level in each file

 infra/bot.py — top of file, after imports:
 RESERVE_ADJUSTMENT_INTERVAL = 3600      # seconds (1 hour)
 LP_BALANCE_THRESHOLD = 0.01             # minimum LP to trigger withdrawal
 BALANCE_EPSILON = 1e-13                 # prevent division by zero
 INITIAL_WAIT_BUFFER = 500               # extra seconds on first step
 MAX_BALANCE_WAIT_ITERATIONS = 60        # max 10 min waiting for Binance deposit
 BALANCE_WAIT_INTERVAL = 10              # seconds between balance checks
 MIN_ORDER_NOTIONAL_USD = 6              # minimum order value in USD
 SPLIT_ORDER_WAIT = 5                    # seconds between split orders

 infra/rpcClient.py — top of file:
 BLOCK_CONFIRMATION_WAIT = 4             # seconds after deposit before checking LP
 BALANCE_RETRY_COUNT = 5                 # retries for LP/balance checks
 BALANCE_RETRY_INTERVAL = 2             # seconds between retries
 TX_TIMEOUT = 600                        # max seconds to wait for TX inclusion
 TX_POLL_INTERVAL = 2                    # seconds between TX receipt polls
 NONCE_MAX_RETRIES = 3
 NONCE_RETRY_DELAY = 2
 FALLBACK_GAS_LIMIT = 600_000
 GAS_MULTIPLIER = 1.5
 MIN_EXCESS_TO_SEND_USD = 50            # minimum excess before sending to Binance
 WS_TOKEN_ADDRESS = "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"  # wS on Sonic
 GAS_RESERVE_USD = 3                     # keep this much gas in wallet

 infra/BinanceClient.py — top of file:
 MIN_WITHDRAWAL_USD = 11
 MIN_HEDGE_DIFF_USD = 6

 infra/bot.py get_more_gas_if_needed():
 GAS_THRESHOLD_USD = 1.5
 GAS_THRESHOLD_SONIC_USD = 0.2
 GAS_BUY_AMOUNT_USD = 9
 GAS_WITHDRAW_RATIO = 0.7
 GAS_WITHDRAWAL_WAIT = 120

 Replace all magic numbers with these constants at usage sites.

 Verification: pytest tests/ must pass. git diff shows only constant definitions + replacements with identical values.

 ---
 Phase 5: Deduplicate Code

 Risk: LOW-MEDIUM — Extract repeated patterns into helpers. Same logic, just consolidated.

 5.1 Extract _wait_for_binance_balance() in bot.py

 - From: Lines 321-325 and 353-357 (identical wait loops)
 - To: New private method:
 def _wait_for_binance_balance(self, needed: float) -> float:
     """Wait until Binance paired balance >= needed. Returns final balance."""
     for _ in range(MAX_BALANCE_WAIT_ITERATIONS):
         balance = self.BinanceClient.get_balance('paired')
         if balance >= needed:
             return balance
         logger.info(f"Waiting for Binance balance. Current: {balance:.3f}, need: {needed:.3f}")
         self.scheduler.sleep_steped(BALANCE_WAIT_INTERVAL, self.stop_event)
     raise TimeoutError(f"Binance balance did not reach {needed:.3f} after {MAX_BALANCE_WAIT_ITERATIONS * BALANCE_WAIT_INTERVAL}s")

 5.2 Deduplicate rebalance() branches

 - File: infra/bot.py:535-550
 - Lines 536-539 and 541-543 are identical. Extract shared code, only differ by whether withdraw_token_from_binance is called.

 5.3 Consolidate wS address check

 - File: infra/rpcClient.py:48 and 277
 - Both check self.paired_token_adress == "0x039e...". Replace with constant WS_TOKEN_ADDRESS.

 5.4 Consolidate stablecoin check

 - Files: infra/rpcClient.py:359, infra/BinanceClient.py:238, infra/TradeLogger.py:72
 - All check name not in ['USDT', 'USDC']. Add a module-level tuple STABLECOINS = ('USDT', 'USDC') in config.py, import everywhere.

 5.5 Consolidate network-to-gas-token mapping

 - Files: infra/bot.py:709-715, infra/TradeLogger.py:48-53
 - Both map network → gas token symbol. Add to config.py or as a dict constant.

 Verification: pytest tests/ must pass. All test_calculators and test_nonce_retry tests unchanged.

 ---
 Phase 6: Improve State Management

 Risk: MEDIUM — Changes representation but not semantics. Requires careful testing.

 6.1 Create BalanceState enum

 - File: core/types.py — add:
 from enum import Enum
 class BalanceState(Enum):
     UNINITIALIZED = "uninitialized"
     OK = "ok"
     CHANGED = "changed"
     ERROR = "error"
 - Replace in bot.py: self.balance_state = None → UNINITIALIZED, 'ok' → OK, 'changed' → CHANGED, False → ERROR
 - Replace in bot.py: All string/None/False comparisons with enum comparisons

 6.2 Add type hints to critical methods

 - Files: All infra/ files — add return types and parameter types to public methods
 - Focus on methods that interact across modules (the "contract" between components)
 - Specifically: rpcClient.trade() -> TradeInfo, rpcClient.get_price() -> float, BinanceClient.market_sell() -> dict, BinanceClient.get_price() -> float, etc.

 6.3 Remove side effects from getters

 - File: infra/rpcClient.py:76 — Remove self.paired_last update from get_balance()
 - File: infra/BinanceClient.py:69-72, 82 — Remove _last updates from get_balance()
 - Instead: Update caches explicitly where needed (in reset_state() and TradeLogger.prepare_data())
 - Why: Getters with side effects are a source of subtle bugs (like the paired_last bug)

 Verification: pytest tests/ must pass. Run python fast_test.py with a test pair to verify runtime behavior. Check trade_logs CSV output matches expected format.

 ---
 Phase 7: Extract Methods from God Methods

 Risk: MEDIUM — Structural changes within existing classes. Same control flow.

 7.1 Split pre_trade_things() (104 lines → 5 focused methods)

 Each extracted method returns the same (stop, discrepancy) tuple or raises:

 def pre_trade_things(self):
     self.price_stream.ensure_running()
     self._check_capital_policy()
     self._wait_first_step()

     if self._should_skip_volatility():
         return True, 0
     if self._should_skip_deposit_ratio():
         return True, 0
     self._ensure_balance_state()
     if self._should_skip_wallet_balance():
         return True, 0
     if self.balance_state == BalanceState.ERROR:
         return self._handle_balance_error()
     return self._evaluate_discrepancy()

 7.2 Split reset_state() (68 lines → 4 focused methods)

 def reset_state(self):
     self._manage_gas()
     if self._cleanup_lingering_lp():
         return BalanceState.ERROR  # LP withdrawal failed
     self._rebalance_hedge()
     return self._check_reserves()

 7.3 Split real_trade() — extract sell execution

 - Extract _sell_on_binance_with_rebalance(needed, available) that handles the split/wait/single decision tree
 - Keep the deposit→withdraw at the top of real_trade(), delegate CEX sell to the new method

 7.4 Split deposit_to_binance() — extract wS logic

 - Extract _deposit_ws_to_binance() for the 45-line wS-specific block
 - Keep deposit_to_binance() as the router

 Verification: pytest tests/ must pass. Verify extracted methods are called exactly where original code was.

 ---
 Phase 8: Minor Cleanup

 Risk: VERY LOW

 8.1 Fix naming typo (config propagation)

 - deposit_ratio_thershold → deposit_ratio_threshold in config.py + all config JSON files
 - deposit_token_adress / paired_token_adress / gas_token_adress → address spelling — in config.py + all config JSONs + rpcClient.py
 - Note: This requires updating all 5 configs/params_*.json files simultaneously

 8.2 Normalize variable naming in bot.py

 - _paired_amnt_remains_to_trade → remove underscore prefix (not a convention here)
 - deal_result_ → combined_deal_result
 - deal_result0 / deal_result1 → first_sell / second_sell
 - amnt_usdt_ → gas_buy_amount

 8.3 Add gas token mapping to config

 - File: config.py — Add gas_token_symbol field to BotConfig
 - Populate: from config JSONs (e.g., "gas_token_symbol": "BNB")
 - Replace: all if network == 'BSC': gas = 'BNB' blocks with config.gas_token_symbol
 - Add gas_price_symbol (e.g., "BNBUSDT") to eliminate f-string construction

 Verification: pytest tests/ must pass. Validate all config JSONs load correctly.

 ---
 Execution Order & Commit Strategy
 ┌───────┬─────────────────────────────────────────────────────────────────────────────────────────────────┬──────────┬────────────────────┐
 │ Phase │                                             Commit                                              │   Risk   │ Est. Lines Changed │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 1     │ fix: patch bugs — paired_last cache, bare except, fallback dict, loop timeout                   │ LOW      │ ~30                │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 2     │ chore: remove dead code — commented rebalance_spot_futures, discrepency_checker, stale comments │ VERY LOW │ ~-90               │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 3     │ chore: translate all Russian comments and log messages to English                               │ VERY LOW │ ~60                │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 4     │ refactor: extract magic numbers to named constants                                              │ LOW      │ ~80                │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 5     │ refactor: deduplicate wait loops, stablecoin checks, wS address, gas mapping                    │ LOW-MED  │ ~60                │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 6     │ refactor: add BalanceState enum, type hints, remove getter side effects                         │ MEDIUM   │ ~100               │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 7     │ refactor: extract sub-methods from pre_trade_things, reset_state, real_trade                    │ MEDIUM   │ ~120               │
 ├───────┼─────────────────────────────────────────────────────────────────────────────────────────────────┼──────────┼────────────────────┤
 │ 8     │ refactor: fix naming typos, normalize variables, add gas_token to config                        │ LOW      │ ~80                │
 └───────┴─────────────────────────────────────────────────────────────────────────────────────────────────┴──────────┴────────────────────┘
 After EACH phase: run pytest tests/, review diff, commit separately.

 ---
 Files Modified (by phase)
 ┌────────────────────────┬─────┬─────┬─────┬─────┬─────┬─────┬─────┬─────┐
 │          File          │ P1  │ P2  │ P3  │ P4  │ P5  │ P6  │ P7  │ P8  │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ infra/bot.py           │ x   │ x   │ x   │ x   │ x   │ x   │ x   │ x   │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ infra/rpcClient.py     │ x   │     │ x   │ x   │ x   │ x   │ x   │ x   │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ infra/BinanceClient.py │     │     │ x   │ x   │ x   │ x   │     │ x   │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ infra/TradeLogger.py   │     │     │ x   │     │ x   │     │     │     │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ core/types.py          │     │     │     │     │     │ x   │     │     │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ core/volatility.py     │     │     │ x   │     │     │     │     │     │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ config.py              │     │     │     │     │ x   │     │     │ x   │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ runner.py              │     │ x   │     │     │     │     │     │     │
 ├────────────────────────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┼─────┤
 │ configs/*.json         │     │     │     │     │     │     │     │ x   │
 └────────────────────────┴─────┴─────┴─────┴─────┴─────┴─────┴─────┴─────┘
 What This Plan Does NOT Change

 - Trading algorithm / discrepancy calculation
 - Order execution flow
 - Rebalancing logic
 - Futures hedging logic
 - WebSocket price stream
 - Volatility / TWAP calculation
 - Capital policy system
 - Config file format (except adding new optional fields in Phase 8)
