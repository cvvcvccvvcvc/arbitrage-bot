import threading
import time
from loguru import logger
import random

from core.types import TradeDecision, TradeInfo, DiscrepancyResult, VolatilityCheck
from core.calculators import (
    calculate_discrepancy,
    evaluate_volatility_conditions,
    decide_trade_action,
    calculate_expected_pnl,
    plan_orders,
)
from core.capital_policy import CapitalPolicyReader

class ArbBot:

    
    def __init__(
        self,
        config,
        rpcClient,
        BinanceClient,
        price_stream,
        vol_service,
        TradeLogger,
        scheduler,
        initial_reset=True
    ):
        self.config = config
        self.rpcClient = rpcClient
        self.BinanceClient = BinanceClient
        self.price_stream = price_stream
        self.vol_service = vol_service
        self.TradeLogger = TradeLogger
        self.scheduler = scheduler
        self.additional_pair = config.additional_pair

        self.capital_policy = CapitalPolicyReader(
            symbol=config.symbol,
            initial_max_deposit=config.max_deposit_amnt
        )

        self.stop_event = threading.Event()
        self.safe_mode = True
        self.last_trade_time = time.time()
        self.balance_state = None
        self.zero_discrep_counter = 0
        self.long_wait = False
        self.short_wait = False
        self.no_wait = False
        self.first_step = True
        self._last_reserve_adjustment_time = 0
        self.last_vol = 0.0
        self.last_twap = 0.0

        if initial_reset:
            logger.info(f'initial reset state')
            self.reset_state()

    def step(self):
        """
        Execute one trading iteration: check conditions, then trade or skip.

        Runtime assertions verify invariants that should never be violated.
        """
        # Periodic reserve adjustment (hourly)
        now = time.time()
        if now - self._last_reserve_adjustment_time >= 3600:  # 1 hour
            self._last_reserve_adjustment_time = now
            try:
                self._run_hourly_capital_sync()
            except Exception as e:
                logger.warning(f'Error in periodic reserve adjustment: {e}')

        stop, discrepancy = self.pre_trade_things()
        if stop:
            return

        # Runtime assertion: discrepancy must be positive if we're trading
        assert discrepancy > 0, f"Invariant violation: discrepancy must be positive, got {discrepancy}"

        # 6) trade block
        try:
            if self.safe_mode:
                logger.info("---ТЕСТОВАЯ СДЕЛКА---")
                self.safe_mode, self.no_wait, self.short_wait, self.long_wait = self.test_trade(self.config.test_deposit_token_amount, discrepancy)
            else:
                logger.info("---НАСТОЯЩАЯ СДЕЛКА---")

                if self.config.deposit_token_amount == 'full':
                    deposit_token_amount_with_decimal = self.rpcClient.get_balance('deposit')
                    deposit_token_amount = deposit_token_amount_with_decimal / 10**self.rpcClient.deposit_token_decimals
                else:
                    deposit_token_amount = self.config.deposit_token_amount
                    deposit_token_amount_with_decimal = deposit_token_amount * 10**self.rpcClient.deposit_token_decimals

                # Runtime assertion: must have enough balance to trade
                assert deposit_token_amount_with_decimal > 0, "Invariant violation: deposit amount must be positive"

                trade_info, trade_result = self.real_trade(deposit_token_amount_with_decimal)

                # Runtime assertions: trade results must be valid
                assert trade_info.paired_returned >= 0, f"Invariant violation: paired_returned cannot be negative, got {trade_info.paired_returned}"

                self.balance_state = 'changed'
                self.safe_mode, self.no_wait = self.TradeLogger.log_trade(deposit_amount=deposit_token_amount, sell_order=trade_result, trade_info=trade_info, expected_discrepancy_pct=discrepancy, volatility=self.last_vol, twap=self.last_twap)
            self.last_trade_time = time.time()
        except AssertionError:
            # Re-raise assertion errors - these are bugs we want to catch
            raise
        except Exception as e:
            logger.info(f'Error in trade block {e}')
            self.balance_state = 'changed'
            self.safe_mode = True
            self.no_wait = True
    
    @property
    def max_deposit_amnt(self) -> float:
        """Current max deposit amount from capital policy."""
        return self.capital_policy.max_deposit_amnt

    def _get_deposit_token_price_usd(self) -> float:
        if self.BinanceClient.deposit_token_name in ['USDT', 'USDC']:
            return 1.0
        return self.BinanceClient.get_price(
            specific_symbol=f'{self.BinanceClient.deposit_token_name}USDT'
        )

    def _run_hourly_capital_sync(self) -> None:
        """
        Sync wallet<->Binance deposit capital around policy target once per hour.

        One-way per cycle:
        - if wallet is above target by deadband -> send excess to Binance
        - if wallet is below target by deadband -> withdraw from Binance
        - else skip
        """
        deadband_usd = 100.0
        deposit_price_usd = self._get_deposit_token_price_usd()
        wallet_balance = (
            self.rpcClient.get_balance('deposit') / 10**self.rpcClient.deposit_token_decimals
        )
        wallet_usd = wallet_balance * deposit_price_usd
        target_usd = self.max_deposit_amnt
        delta_usd = wallet_usd - target_usd

        action = "skip"
        reason = "within_deadband"
        extra = ""

        if delta_usd > deadband_usd or (target_usd == 0 and wallet_usd > 0):
            deposit_price_for_send = (
                None if self.BinanceClient.deposit_token_name in ['USDT', 'USDC']
                else deposit_price_usd
            )
            sent = self.rpcClient.send_excess_deposit_to_binance(
                max_deposit_amnt=target_usd,
                deposit_token_price_usd=deposit_price_for_send,
                threshold_usd=deadband_usd,
                flush_tail_below_threshold=True
            )
            action = "send" if sent else "skip"
            reason = "sent_excess" if sent else "send_not_needed"
        elif delta_usd < -deadband_usd:
            sync_result = self.BinanceClient.withdraw_token_for_policy_sync(
                deposit_or_paired='deposit',
                wallet_balance=wallet_balance,
                target_usd=target_usd,
                deadband_usd=deadband_usd,
                min_withdraw_usd=deadband_usd
            )
            action = sync_result.get("action", "skip")
            reason = sync_result.get("reason", "unknown")
            extra = (
                f" token_amount={sync_result.get('token_amount', 0.0):.6f}"
                f" usd_amount={sync_result.get('usd_amount', 0.0):.2f}"
            )

        logger.info(
            f"[Capital Sync] target={target_usd:.2f} wallet={wallet_usd:.2f} "
            f"delta={delta_usd:+.2f} deadband={deadband_usd:.2f} "
            f"action={action} reason={reason}{extra}"
        )

    def pre_trade_things(self):
        # 1) ЗАПУСКАЕМ / ПЕРЕЗАПУСКАЕМ TWM
        self.price_stream.ensure_running()

        # Check for capital policy updates
        if self.capital_policy.check_for_updates():
            self.balance_state = 'changed'

        if self.first_step:
            longest_twap = 500 + self.config.vol_window_seconds if self.config.vol_window_seconds > self.config.twap_period else self.config.twap_period
            logger.info(f'BREAK: {longest_twap} sec')
            self.scheduler.sleep_steped(longest_twap, self.stop_event)
            self.first_step = False

        # 2) СЧИТАЕМ VOL + TWAP. СВЕРЯЕМ (using pure calculator)
        current_vol, twap = self.vol_service.compute(
            self.config.vol_window_seconds,
            self.config.twap_period)
        current_price = self.BinanceClient.get_price()
        
        if self.additional_pair:
            twap = False
        vol_check = evaluate_volatility_conditions(
            volatility=current_vol,
            vol_threshold=self.config.vol_threshold,
            current_price=current_price,
            twap=twap,
            twap_drawdown_limit=self.config.twap_drawdown_limit
        )

        self.last_vol = current_vol
        self.last_twap = twap if twap is not False else 0.0

        if vol_check.should_skip:
            if self.config.skip_vol_check:
                logger.info(
                    f"Market conditions unfavorable: {vol_check.reason} | "
                    f"vol={current_vol:.2f} (thr={self.config.vol_threshold}) | "
                    f"twap={twap} price={current_price:.4f} | BYPASSED (skip_vol_check=true)"
                )
            else:
                logger.info(
                    f"Market conditions unfavorable: {vol_check.reason} | "
                    f"vol={current_vol:.2f} (thr={self.config.vol_threshold}) | "
                    f"twap={twap:.4f} price={current_price:.4f} | SKIP trade"
                )
                return True, 0  # stop, discrepancy

        # 3) RESET STATE IF NEEDED
        if self.balance_state is None or self.balance_state == 'changed':
            self.balance_state = self.reset_state()

        # CHECK DEPOSIT RATIO (PNL -CORRELATED)
        deposit_ratio = self.get_current_deposit_ratio()
        if deposit_ratio > self.config.deposit_ratio_thershold:
            logger.info(f'deposit ratio {deposit_ratio*100:.4f} %') # OR // HUGE BREAK 30 MIN // 1 HOUR // MORE
            self.scheduler.sleep_steped(3600, self.stop_event)
            return True, 0

        # 3.5) SKIP IF WALLET HAS INSUFFICIENT DEPOSIT TOKEN
        wallet_deposit = self.rpcClient.get_balance('deposit') / 10**self.rpcClient.deposit_token_decimals
        if wallet_deposit < self.config.test_deposit_token_amount:
            lp_balance = self.rpcClient.get_balance('lp')
            if lp_balance > 0:
                logger.info(
                    f'Wallet deposit too low to trade: {wallet_deposit:.2f} {self.BinanceClient.deposit_token_name}. '
                    f'LP balance still exists, forcing reset retry.'
                )
                # Keep LP unwinding logic centralized in reset_state, just force next loop to enter it.
                self.balance_state = 'changed'
                self.no_wait = True
                self.long_wait = False
            else:
                logger.info(f'Wallet deposit too low to trade: {wallet_deposit:.2f} {self.BinanceClient.deposit_token_name}')
                self.long_wait = True
            return True, 0

        # 4) TIME SINCE TRADE SAFE_MODE ON
        time_since_trade = time.time() - self.last_trade_time
        if time_since_trade > self.config.time_since_trade_safe_mode and not self.safe_mode:
            self.safe_mode = True

        # 5) STOP DEALING
        if self.balance_state is False:
            logger.info(f'Была ошибка в ребалансе. Ставлю долгое ожидание, буду пробовать ребалансить')
            self.long_wait = True
            try:
                res = self.rebalance()
                if res:
                    self.balance_state = 'ok'
                    return False, 0
                else:
                    return True, 0
            except Exception as e:
                logger.info(f'Reserves are Bad. Rebalance unknown error! {e}')
                return True, 0
        
        # 5) FETCH PRICE AND CHECK TRADING POSSIBILITY
        binance_price = self.BinanceClient.get_price()
        pool_price = self.rpcClient.get_price()

        # Runtime assertions: prices must be positive and sane
        assert pool_price > 0, f"Invariant violation: pool_price must be positive, got {pool_price}"
        assert binance_price > 0, f"Invariant violation: binance_price must be positive, got {binance_price}"

        discrepancy = self.check_trading_possibility(pool_price, binance_price)
        logger.info(f'{self.BinanceClient.symbol} | D={discrepancy:.2f} % | safe {self.safe_mode}')
        # if disc = 0 so long -> long wait
        if discrepancy == 0:
            self.zero_discrep_counter += 1
            if self.zero_discrep_counter >= self.config.zero_discrep_counter_need:
                self.long_wait = True
        else:
            self.zero_discrep_counter = 0
            self.long_wait = False
        # check global thr
        if discrepancy <= self.config.discrepancy_global_threshold:
            return True, 0 # # stop, discrepancy
        
        return False, discrepancy # stop, discrepancy

    def run_forever(self):
        while not self.stop_event.is_set():
            try:
                self.step()
            except Exception as e:
                self.no_wait = True
                logger.info(f"Unexpected error in step: {e}")

            self.no_wait, self.short_wait = self.scheduler.regular_delay(
                no_wait=self.no_wait,
                long_wait=self.long_wait,
                short_wait=self.short_wait,
                stop_event=self.stop_event
            )
        self.price_stream.stop()

    def real_trade(self, deposit_token_amount) -> tuple[TradeInfo, dict]:
        """
        Execute full arbitrage trade: deposit → withdraw → sell on Binance.

        Args:
            deposit_token_amount: Amount to deposit (with decimals)

        Returns:
            Tuple of (TradeInfo, sell_order dict)
        """
        # deposit -> withdraw
        trade_info: TradeInfo = self.rpcClient.trade(deposit_token_amount, with_decimal=True)

        # sell binance
        paired_amnt_returned = round(trade_info.paired_returned / 10**self.rpcClient.paired_token_decimals, 4)
        paired_amnt_remains_to_trade = paired_amnt_returned
        paired_amnt_binance = self.BinanceClient.get_balance('paired')
        logger.debug(f'Вернулось {paired_amnt_returned} {self.BinanceClient.paired_token_name}. На бинансе {paired_amnt_binance} {self.BinanceClient.paired_token_name}')
        if paired_amnt_remains_to_trade * (1 + self.BinanceClient.taker_fee) <= paired_amnt_binance:
            # Резервов на бинансе хватает
            logger.debug(f'Резервов хватает. продаю')
            # _, sell_order
            deal_result = self.BinanceClient.market_sell(quantity=paired_amnt_remains_to_trade)
        else:
            # РЕЗЕРВОВ НЕ ХВАТАЕТ
            trade_fees = paired_amnt_binance * self.BinanceClient.taker_fee
            trade_amnt0 = round(paired_amnt_binance - trade_fees, 4)
            logger.debug(f'Резервов не хватает. Разобъем сделку на {trade_amnt0:.4f} + {paired_amnt_returned - trade_amnt0:.4f} {self.BinanceClient.paired_token_name}')
            _paired_amnt_remains_to_trade = paired_amnt_returned - trade_amnt0
            price = self.BinanceClient.get_price()
            if trade_amnt0 * price > 6 and _paired_amnt_remains_to_trade * price > 6:
                logger.debug(f'Обе сделки больше минимального объема. Сделаем')
                try:
                    # _, sell_order0
                    deal_result0 = self.BinanceClient.market_sell(quantity=trade_amnt0)
                    paired_amnt_remains_to_trade = paired_amnt_returned - trade_amnt0
                except Exception as e:
                    logger.warning(f'Ошибка в первой сделке. Наверное, недостаточный баланс. Сделаем полную сделку во второй')
                    paired_amnt_remains_to_trade= paired_amnt_returned
                
                # Ребаланс и ожидание
                self.scheduler.sleep_steped(seconds=5, stop_event=self.stop_event)
                _ = self.rebalance(only_deposit=True)
                paired_amnt_binance = 0
                while paired_amnt_remains_to_trade > paired_amnt_binance:
                    paired_amnt_binance = self.BinanceClient.get_balance('paired')
                    logger.info(f"Ждем пополнения бинанса. Сейчас там {paired_amnt_binance:.3f}. Нужно как минимум {paired_amnt_remains_to_trade:.3f}")
                    if paired_amnt_remains_to_trade > paired_amnt_binance:
                        self.scheduler.sleep_steped(seconds=10, stop_event=self.stop_event)
                trade_amnt1 = round(paired_amnt_remains_to_trade, 4)

                try:
                    # _, sell_order1
                    deal_result1 = self.BinanceClient.market_sell(quantity=trade_amnt1)
                except Exception as e:
                    logger.warning(f"Вторая продажа FAILED: {e}. Похоже, сделка слишком мала. Считаю её нулевой.")
                    trade_amnt1 = 0
                    # sell_order1
                    deal_result1 = {
                        "sold": 0,
                        "received": 0,
                        'sold_asset': self.BinanceClient.paired_token_name,
                        'received_asset': self.BinanceClient.deposit_token_name,
                        'raw': None
                    }

                # Объединение ордеров для логирования
                deal_result = deal_result0
                deal_result['sold'] = deal_result0['sold'] + deal_result1['sold']
                deal_result['received'] = deal_result0['received'] + deal_result1['received']
            else:
                logger.debug(f'Одна из сделок меньше мин объема. Делаем ребаланс и продаем все')
                # Ребаланс и ожидание
                _ = self.rebalance(only_deposit=True)
                paired_amnt_remains_to_trade = paired_amnt_returned
                paired_amnt_binance = 0
                while paired_amnt_remains_to_trade > paired_amnt_binance:
                    paired_amnt_binance = self.BinanceClient.get_balance('paired')
                    logger.info(f"Ждем пополнения бинанса. Сейчас там {paired_amnt_binance:.3f}. Нужно как минимум {paired_amnt_remains_to_trade:.3f}")
                    if paired_amnt_remains_to_trade > paired_amnt_binance:
                        self.scheduler.sleep_steped(seconds=10, stop_event=self.stop_event)
                # Вторая сделка
                trade_amnt1 = round(paired_amnt_remains_to_trade, 4)

                try:
                    # _, sell_order1
                    deal_result = self.BinanceClient.market_sell(quantity=trade_amnt1)
                except Exception as e:
                    logger.warning(f"Вторая продажа FAILED: {e}. Похоже, сделка слишком мала. Считаю её нулевой.")
                    trade_amnt1 = 0
                    deal_result = {
                        "sold": 0,
                        "received": 0
                    }
                
        return trade_info, deal_result

    def test_trade(self, test_deposit_token_amount, expected_discrepancy) -> tuple:
        """
        Execute a small test trade and decide whether to exit safe mode.

        Uses pure calculators for decision logic, keeping side effects isolated.
        """
        # Side effect: execute actual trade
        trade_info: TradeInfo = self.rpcClient.trade(test_deposit_token_amount)

        # Fetch current price (side effect)
        binance_price = self.BinanceClient.get_price()

        # Calculate realized discrepancy (pure)
        real_discrepancy = (binance_price * (1 - self.BinanceClient.taker_fee) / trade_info.realized_price - 1) * 100
        logger.info(f'Ожидаемое расхождение {expected_discrepancy:.4f}%. реальное расхождение {real_discrepancy:.4f}%')

        # Convert to human-readable amounts
        get_deposit_wallet = float(trade_info.deposit_returned) / 10**self.rpcClient.deposit_token_decimals
        get_paired_wallet = float(trade_info.paired_returned) / 10**self.rpcClient.paired_token_decimals

        # Calculate expected PnL for a full trade (pure logic)
        sell_paired_binance = get_paired_wallet
        get_deposit_binance = sell_paired_binance * binance_price
        deposit_left = get_deposit_wallet + get_deposit_binance
        paired_left = get_paired_wallet - sell_paired_binance
        total_value_left = deposit_left + paired_left * binance_price
        pnl = total_value_left - test_deposit_token_amount
        pnl_pct = pnl / test_deposit_token_amount

        # Scale to real trade size
        if self.config.deposit_token_amount == 'full':
            deposit_token_amount = self.rpcClient.get_balance('deposit') / 10**self.rpcClient.deposit_token_decimals
        else:
            deposit_token_amount = self.config.deposit_token_amount

        if self.BinanceClient.deposit_token_name not in ['USDT', 'USDC']:
            deposit_token_price = self.BinanceClient.get_price(specific_symbol=f'{self.BinanceClient.deposit_token_name}USDT')
        else:
            deposit_token_price = 1.0  # Stablecoins are already in USD
        pnl_real_trade = pnl_pct * deposit_token_amount * deposit_token_price
        # logger.debug(f'dep {test_deposit_token_amount}, withdraw {total_value_left}, pnl {pnl}, pnl_pct {pnl_pct}')
        pnl_real_trade_with_gas = pnl_real_trade - self.TradeLogger.last_gas_total_cost

        # Use pure decision function
        decision = decide_trade_action(
            pnl_with_gas=pnl_real_trade_with_gas,
            min_expected_pnl=self.config.min_expected_pnl,
            realized_discrepancy=real_discrepancy,
            suspicious_threshold=self.config.test_trade_big_discrepancy_thr
        )

        # Log the decision
        if decision.safe_mode:
            if real_discrepancy > self.config.test_trade_big_discrepancy_thr:
                logger.warning(f'Расхождение {real_discrepancy:.2f} подозрительное')
            elif pnl_real_trade_with_gas < 0:
                logger.debug(f'Потенциальный P&L {pnl_real_trade_with_gas:.2f} < 0')
            else:
                logger.debug(f'Потенциальный P&L 0 < {pnl_real_trade_with_gas:.2f} < {self.config.min_expected_pnl:.2f}')
        else:
            logger.debug(f"Потенциальный P&L {pnl_real_trade_with_gas:.2f} > желаемого {self.config.min_expected_pnl:.2f}")

        return decision.safe_mode, decision.no_wait, decision.short_wait, decision.long_wait

    def rebalance(self, only_deposit=False):
        if only_deposit:
            # всю тену на биржу заводим
            wallet_balance = self.rpcClient.get_balance(deposit_or_paired='deposit') / 10**self.rpcClient.deposit_token_decimals
            self.rpcClient.deposit_to_binance(deposit_or_paired='paired')
        else:
            # всю тену на биржу заводим
            wallet_balance = self.rpcClient.get_balance(deposit_or_paired='deposit') / 10**self.rpcClient.deposit_token_decimals
            self.rpcClient.deposit_to_binance(deposit_or_paired='paired')
            # весь usdt выводим с биржи
            self.BinanceClient.withdraw_token_from_binance(
                deposit_or_paired='deposit',
                wallet_balance=wallet_balance,
                max_deposit_amnt=self.max_deposit_amnt
            )
        return True
        
    def reset_state(self):
        # gas 
        if self.rpcClient.paired_token_adress == '0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38':
            # sonic autogas buy
            pass
        else:
            self.get_more_gas_if_needed()

        # check lp balance. if exists - withdraw
        lp_balance = self.rpcClient.get_balance(deposit_or_paired='lp')
        
        if lp_balance > 0.01:
            logger.info(f'LP balance {lp_balance/10**self.rpcClient.lp_token_decimals:.4f} exists. Withdrawing first.')
            try:
                receipt = self.rpcClient._withdraw(lp_balance)
                amounts_dict = self.rpcClient.fetch_output(receipt)
                paired_returned  = amounts_dict.get(self.rpcClient.paired_token_adress, 0)
                try:
                    self.BinanceClient.market_sell(quantity=round(paired_returned / 10**self.rpcClient.paired_token_decimals, 4))
                except Exception as e:
                    logger.warning(f'unable to sell {self.BinanceClient.paired_token_name} {paired_returned / 10**self.rpcClient.paired_token_decimals:.4f} на бинансе (вероятно < 5$). {e}')
            except:
                return False

        # sell spot if [wallet + binance > futures]
        if self.config.symbol not in ['THEUSDC', 'THEETH']:
            wallet_paired_balance = self.rpcClient.get_balance('paired') / 10 ** self.rpcClient.paired_token_decimals
            # check another wallet:
            if 'THE' in self.BinanceClient.symbol:
                wallet_paired_balance_second = self.rpcClient.paired_token_contract.functions.balanceOf(self.rpcClient.SECOND_ADDRESS).call() / 10 ** self.rpcClient.paired_token_decimals
                wallet_paired_balance += wallet_paired_balance_second
            try:
                self.BinanceClient.sell_spot_if_needed(wallet_paired_balance)  
            except Exception as e:
                logger.warning(f'Ошибка в sell_spot_if_needed {e}. Вероятно мало {self.rpcClient.paired_token_name} на бинансе. Вызываю ребаланс')
                self.rebalance()
                self.scheduler.sleep_steped(120, self.stop_event)
                return 'changed'

        # rebalance capital in spot / futures
        # self.rebalance_spot_futures()

        # CHECK BINANCE
        deposit_balance = self.BinanceClient.get_balance('deposit', spot_or_futures='spot')
        paired_balance = self.BinanceClient.get_balance('paired')
        deposit_balance_wallet = self.rpcClient.get_balance('deposit') / 10**self.rpcClient.deposit_token_decimals
        deposit_balance_wallet += 0.0000000000001
        wallet = deposit_balance_wallet > self.config.min_deposit_wallet_to_rebalance
        
        paired_price = self.BinanceClient.get_price()
        paired_balance_in_deposit = paired_balance * paired_price
        paired_pct_good = paired_balance_in_deposit/deposit_balance_wallet > self.config.min_paired_pct_binance
        
        if paired_pct_good and wallet:
            logger.info(f'Reserves are Good. Wallet:{deposit_balance_wallet:.2f} {self.BinanceClient.deposit_token_name}. Binance:{paired_balance_in_deposit:.2f} {self.BinanceClient.paired_token_name} (in {self.BinanceClient.deposit_token_name}). Max_sell_pct {paired_balance_in_deposit/deposit_balance_wallet*100:.2f} %')
            return 'ok'
        else:
            logger.info(f'Reserves are Bad. Wallet:{deposit_balance_wallet:.2f} {self.BinanceClient.deposit_token_name}. Binance:{paired_balance_in_deposit:.2f} {self.BinanceClient.paired_token_name} (in {self.BinanceClient.deposit_token_name}). It is {paired_balance_in_deposit/deposit_balance_wallet*100:.2f} %')
            try:
                res = self.rebalance()
                if res:
                    return 'ok'
                else:
                    return False
            except Exception as e:
                logger.info(f'Reserves are Bad. Rebalance unknown error! {e}')
                return False
            
    # def rebalance_spot_futures(self): # not general
        # # check spot and futures balance
        # position = self.BinanceClient.client.futures_position_information(symbol=self.BinanceClient.futures_symbol)[0]
        # # spot
        # price = self.BinanceClient.get_price() # not general - deposit-usd
        # spot_balance = -float(position['positionAmt'])
        # spot_balance_in_usd = spot_balance * price
        # # futures
        # futures_balance_in_usd = float(position["isolatedWallet"]) + float(position["unRealizedProfit"])
        # logger.debug(f'Spot balance: {spot_balance_in_usd:.2f} $, futures balance: {futures_balance_in_usd:.2f} $')
        # # ideal
        # ideal_spot_amnt_in_usd = (futures_balance_in_usd + spot_balance_in_usd) * (1-self.config.futures_share)
        # ideal_futures_amnt_in_usd = (futures_balance_in_usd + spot_balance_in_usd) * self.config.futures_share
        # ideal_spot_amnt = ideal_spot_amnt_in_usd / price
        # diff = ideal_spot_amnt_in_usd - spot_balance_in_usd
        # # logger.debug(f'Ideal amnt: {ideal_spot_amnt_in_usd:.2f} $, ideal futures amnt: {ideal_futures_amnt_in_usd:.2f} $, diff: {diff:.2f} $')
        # logger.debug(f'Нужно на споте заиметь {ideal_spot_amnt:.4f} ({ideal_spot_amnt_in_usd:.2f} $). На фьючах такой же шорт, но с обеспечением в {ideal_futures_amnt_in_usd:.2f} $')
        # if abs(diff) < 5:#self.config.min_diff_for_rebalance_spot_futures:
        #     logger.debug(f"Diff ({diff:.2f}) < {self.config.min_diff_for_rebalance_spot_futures}. No rebalance")
        #     return
        
        # if diff > 0:
        #     # need buy on spot
        #     logger.info(f'Close futures pos. Transfer funds to spot. Buy more on spot')
        #     # qty = round(((abs(float(position["positionAmt"])) * 10**4 - 1) / 10**4), 4)
        #     # client.futures_create_order(
        #     #     symbol=self.BinanceClient.futures_symbol,
        #     #     side='BUY',
        #     #     type="MARKET",
        #     #     quantity=qty,
        #     #     reduceOnly=True
        #     # )
        #     # ideal_futures_amnt = round(((ideal_futures_amnt * 10**4 - 1) / 10**4), 4)
        #     # client.futures_create_order(
        #     #     symbol=self.BinanceClient.futures_symbol,
        #     #     side='SELL',
        #     #     type="MARKET",
        #     #     quantity=round(ideal_futures_amnt, 4),
        #     #     reduceOnly=True
        #     # )

        #     # acc = self.BinanceClient.client.futures_account()
        #     # available_to_transfer = float(acc["availableBalance"])

        #     # transfer

        #     # buy more on spot



        # elif diff < 0:
        #     # nedd sell on spot
        #     logger.debug(f'Сейчас на споте {spot_balance:.4f}. Нужно {ideal_spot_amnt:.4f}. Sell {spot_balance-ideal_spot_amnt} ({(spot_balance-ideal_spot_amnt)*price})on spot.')
        #     ### НУЖНА ПРОВЕРКА СКОЛЬКО ЩАС НА СПОТЕ РЕАЛЬНО
        #     # deal_result = self.BinanceClient.deal_on_binance(symbol=self.config.symbol, quantity=abs(spot_balance-ideal_spot_amnt), asset_to_sell=self.config.paired_token_name)
        #     # get_usd = float(order['cummulativeQuoteQty'])
        #     # logger.debug(f'Transfer {get_usd} usdc? to futures')
        #     # self.BinanceClient.client.futures_account_transfer(
        #     #     asset=self.config.deposit_token_name,
        #     #     amount=get_usd,
        #     #     type=1   # 2 = USDT-M Futures → Spot //// 1 = Spot -> USDT-M Futures
        #     # )
        #     # logger.debug(f'Добавить обеспечение на фьючи на {get_usd} $')
        #     # self.BinanceClient.client.transfer_spot_to_isolated_margin(asset=self.config.deposit_token_name, symbol=self.BinanceClient.futures_symbol, amount=get_usd)
        #     # current_futures = -float(position['positionAmt']) # без негатива
        #     # need_futures = ideal_spot_amnt # будет ближе к 0 (нужно уменьшить шорт)
        #     # deal_amnt = current_futures - need_futures # положительное число. сколько нужно купить на фьючах
        #     # deal_amnt = round((deal_amnt*10**4 - 1) / 10**4, 4)
        #     # logger.debug(f'Сейчас на фьючах {current_futures:.4f}. Нужно {need_futures:.4f}')
        #     # self.BinanceClient.futures_create_order(
        #     #     symbol=self.BinanceClient.futures_symbol,
        #     #     side='BUY',
        #     #     type="MARKET",
        #     #     quantity=deal_amnt,
        #     #     reduceOnly=True
        #     # )
        pass
        
    def check_trading_possibility(self, pool_price, binance_price) -> float:
        """Calculate discrepancy using pure calculator function."""
        result = calculate_discrepancy(
            pool_price=pool_price,
            binance_price=binance_price,
            taker_fee=self.BinanceClient.taker_fee
        )
        return result.discrepancy_pct
    
    def get_more_gas_if_needed(self): # not tested
        gas_balance = self.rpcClient.w3.eth.get_balance(self.rpcClient.MY_ADDRESS) / 10**18
        if self.config.network == 'BSC':
            gas_token = 'BNB' 
        elif self.config.network == 'SONIC':
            gas_token = 'S'
            return # пока отключу на сонике
        else:
            gas_token = 'ETH'
        gas_token_price = self.BinanceClient.get_price(specific_symbol=f'{gas_token}USDT')
        gas_balance_in_usdt = gas_balance * gas_token_price
        amnt_usdt_ = 9

        logger.info(f"Баланс газ токена ({gas_token}) в USDT {gas_balance_in_usdt:.2f}")
        gas_balance_binance = self.BinanceClient.get_balance(deposit_or_paired='', specific_symbol=f'{gas_token}')

        if gas_balance_in_usdt < 1.5 and gas_token != 'S' or gas_balance_in_usdt < 0.2 and gas_token == 'S':
            logger.info(f"Это меньше 1.5$. Покупаю и вывожу")
            usdt_balance = self.BinanceClient.get_balance(deposit_or_paired=None, specific_symbol='USDT')
            usdC_balance = self.BinanceClient.get_balance(deposit_or_paired=None, specific_symbol='USDC')
            # НУЖНА ПРОВЕРКА ЕСТЬ ЛИ ГАЗ ТОКЕН НА БИНАНСЕ (ВЫВОДИМ ПРОСТОg)
            if gas_balance_binance > amnt_usdt_ / gas_token_price * 0.901:
                logger.info(f'На бинансе достаточно газ токена. вывожу просто')
                gas_to_buy = gas_balance_binance
            elif usdt_balance > amnt_usdt_:
                logger.info(f'На бинансе {usdt_balance:.2f} USDT и {usdC_balance:.2f} USDC')
                logger.info(f'USDT > {amnt_usdt_}. Можем закупать')
                # buy за usdt (quantity = USDT amount, since asset_to_sell=USDT → BUY with quoteOrderQty)
                deal_result = self.BinanceClient.deal_on_binance(symbol=f'{gas_token}USDT', quantity=amnt_usdt_, asset_to_sell='USDT')
                gas_to_buy = deal_result['received']
                logger.info(f'Купили {gas_to_buy:.4f} {gas_token} за {amnt_usdt_} USDT')
            elif usdC_balance > amnt_usdt_:
                logger.info(f'USDC > {amnt_usdt_}. Можем закупать')
                # buy за usdc (quantity = USDC amount, since asset_to_sell=USDC → BUY with quoteOrderQty)
                deal_result = self.BinanceClient.deal_on_binance(symbol=f'{gas_token}USDC', quantity=amnt_usdt_, asset_to_sell='USDC')
                gas_to_buy = deal_result['received']
                logger.info(f'Купили {gas_to_buy:.4f} {gas_token} за {amnt_usdt_} USDC')
            else:
                logger.info(f'Недостаточно USD на Бинансе')
                return 
            # withdraw gas token — read actual balance to account for trading fees + withdrawal fee
            actual_gas_balance = self.BinanceClient.get_balance(deposit_or_paired='', specific_symbol=f'{gas_token}')
            gas_to_withdraw = round(actual_gas_balance * 0.7, 4)
            logger.info(f"Withdrawing {gas_to_withdraw:.5f} {gas_token} to wallet (balance: {actual_gas_balance:.5f})")

            wd = self.BinanceClient.client.withdraw(
                coin=gas_token,
                network=self.config.network,
                address=self.config.MY_ADDRESS,
                amount=gas_to_withdraw)
            
            self.scheduler.sleep_steped(120, self.stop_event)
        else:
            logger.info(f'Газа достаточно. Не пополняем')
            return
    
    def stop(self):
        self.stop_event.set()

    def get_current_deposit_ratio(self):
        total_deposit_amount, total_paired_amount = self.rpcClient.get_total_amounts_in_vault()
        price = self.BinanceClient.get_price()
        # print(total_deposit_amount, total_paired_amount, price)
        deposit_ratio = total_deposit_amount / (total_paired_amount * price + total_deposit_amount)
        return deposit_ratio

    def discrepency_checker(self):
        while not self.stop_event.is_set():
            try:
                pool_price = self.rpcClient.get_price()
                cex_price = self.BinanceClient.get_price()
                discrepancy = self.check_trading_possibility(pool_price, cex_price)
                logger.info(f"pool_price {pool_price}, cex_price {cex_price}, discrepancy {discrepancy}")
                self.scheduler.sleep_steped(60, self.stop_event)
            except Exception as e:
                logger.warning(f"error in disc checker {e}")
