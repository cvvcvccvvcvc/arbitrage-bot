import threading
import time
from loguru import logger

class ArbBot:
    def __init__(
        self,
        config,
        rpcClient,
        BinanceClient,
        price_stream,
        vol_service,
        TradeLogger,
        scheduler
    ):
        self.config = config
        self.rpcClient = rpcClient
        self.BinanceClient = BinanceClient
        self.price_stream = price_stream
        self.vol_service = vol_service
        self.TradeLogger = TradeLogger
        self.scheduler = scheduler

        self.stop_event = threading.Event()
        self.safe_mode = True
        self.last_trade_time = time.time()
        self.balance_state = None
        self.zero_discrep_counter = 0
        self.long_wait = False
        self.no_wait = False

        logger.info(f'initial reset state')
        self.reset_state()

    def stop(self):
        self.stop_event.set()

    def step(self):
        # 1) twm -- ensure running
        self.price_stream.ensure_running()
        
        # 2) vol + twap
        current_vol, twap = self.vol_service.compute(
            self.config.vol_window_seconds,
            self.config.twap_period
        )
        current_price = self.BinanceClient.get_price()
        
        # vol >= threshold OR == 0 (means no data)
        vol_decision = current_vol >= self.config.vol_threshold or current_vol == 0 # # if +inf -> always ok
        # twap >> current_price (means downtrend)
        twap_decision = (current_price - twap) / current_price < self.config.twap_drawdown_limit # if -inf -> always ok

        if vol_decision or twap_decision:
            logger.info(
                f"High volatility ({current_vol:.2f} >= {self.config.vol_threshold}) "
                f"OR twap {twap:.4f} >> price {current_price:.4f} "
                f"SKIP trade"
            )
            self.scheduler.sleep_steped(self.config.vol_wait_seconds, self.stop_event)
            return

        # 2) balance update
        if self.balance_state is None or self.balance_state == 'changed':
            self.balance_state = self.reset_state()
        
        # 3) safe_mode по таймауту
        time_since_trade = time.time() - self.last_trade_time
        if time_since_trade > self.config.safe_timeout and not self.safe_mode:
            self.safe_mode = True

        # 4) stop trading
        if self.balance_state is False:
            return
        
        # 5) fetch price and check trading
        binance_price = self.BinanceClient.get_price()
        pool_price = self.rpcClient.get_price()
        discrepancy = self.check_trading_possibility(pool_price, binance_price)

        logger.info(f'{self.BinanceClient.symbol} has D={discrepancy:.4f} %. safe {self.safe_mode}. long_wait {self.long_wait}')
    
        if discrepancy == 0:
            self.zero_discrep_counter += 1
            if self.zero_discrep_counter >= self.config.zero_discrep_counter_need:
                self.long_wait = True
        else:
            self.zero_discrep_counter = 0
            self.long_wait = False

        if discrepancy <= self.config.discrepancy_global_threshold:
            return
        
        # 6) trade block
        try:
            if self.safe_mode:
                logger.info("---ТЕСТОВАЯ СДЕЛКА---")
                self.safe_mode, self.no_wait = self.test_trade(self.config.test_deposit_token_amount, discrepancy)
            else:
                logger.info("---НАСТОЯЩАЯ СДЕЛКА---")

                if self.config.deposit_token_amount == 'full':
                    deposit_token_amount_with_decimal = self.rpcClient.get_balance('deposit')
                    deposit_token_amount = deposit_token_amount_with_decimal / 10**18
                else:
                    deposit_token_amount = self.config.deposit_token_amount
                    deposit_token_amount_with_decimal = deposit_token_amount * 10**18

                trade_info, sell_order = self.real_trade(deposit_token_amount_with_decimal, with_decimal=True)
                self.balance_state = 'changed'
                self.safe_mode, self.no_wait = self.TradeLogger.log_trade(deposit_amount=deposit_token_amount, sell_order=sell_order, trade_info=trade_info, expected_discrepancy_pct=discrepancy)
            self.last_trade_time = time.time()
        except Exception as e:
            logger.info(f'Error in trade block {e}. balance - changed.')
            self.balance_state = 'changed'

    def run_forever(self):
        while not self.stop_event.is_set():
            try:
                self.step()
            except Exception as e:
                self.no_wait = True
                logger.info(f"Unexpected error in step: {e}")

            self.no_wait = self.scheduler.regular_delay(
                no_wait=self.no_wait,
                long_wait=self.long_wait,
                short_interval=self.config.interval,
                long_interval=self.config.long_interval,
                stop_event=self.stop_event
            )
        self.price_stream.stop()

    def real_trade(self, deposit_token_amount):
        trade_info =self.rpcClient.trade(deposit_token_amount, with_decimal=True)
        
        paired_amnt_returned = round(trade_info[1] / 10**18, 4)
        paired_amnt_remains_to_trade = paired_amnt_returned

        paired_amnt_binance = self.BinanceClient.get_balance('paired')
        logger.debug(f'Вернулось {paired_amnt_returned} THE. На бинансе {paired_amnt_binance} THE')
        if paired_amnt_remains_to_trade <= paired_amnt_binance:
            logger.debug(f'Резервов хватает. продаю')
            _, sell_order = self.BinanceClient.market_sell(quantity=paired_amnt_remains_to_trade)
        else:
            logger.info(f'Не хватает {paired_amnt_binance:.4f} THE на бине, чтобы полностью обработать сделку')
            logger.info(f'Разобъем сделку на {trade_amnt:.4f} + {paired_amnt_returned - trade_amnt:.4f} THE')
            trade_amnt = round(paired_amnt_binance, 4)
            _, sell_order0 = self.BinanceClient.market_sell(quantity=trade_amnt)
            paired_amnt_remains_to_trade = paired_amnt_returned - trade_amnt

            status = self.rebalance()
            paired_amnt_binance = 0
            while paired_amnt_remains_to_trade > paired_amnt_binance:
                paired_amnt_binance = self.BinanceClient.get_balance('paired')
                self.scheduler.sleep_steped(seconds=10, stop_event=self.stop_event)

            trade_amnt = round(paired_amnt_remains_to_trade, 4)
            _, sell_order1 = self.BinanceClient.market_sell(quantity=trade_amnt)

            sell_order = sell_order1
            sell_order['origQty'] = float(sell_order['origQty'])
            sell_order['origQty'] += float(sell_order0['origQty'])
            sell_order['cummulativeQuoteQty'] = float(sell_order['cummulativeQuoteQty'])
            sell_order['cummulativeQuoteQty'] += float(sell_order0['cummulativeQuoteQty'])
            

        return trade_info, sell_order

    def test_trade(self, test_deposit_token_amount, expected_discrepancy):
        safe_mode = False
        no_wait = False
        trade_info =self.rpcClient.trade(test_deposit_token_amount)
        delay = 360
        paired_amnt_returned_with_decimals = trade_info[1]
        realized_buy_price = trade_info[2]
        real_price = self.rpcClient.get_price()
        
        binance_price = self.BinanceClient.get_price()
        real_dicrepancy = (binance_price * (1 - 0.001) / realized_buy_price - 1) * 100
        logger.info(f'Ожидаемое расхождение {expected_discrepancy:.4f}%. реальное расхождение {real_dicrepancy:.4f}%')
        
        get_deposit_wallet = float(trade_info[0]) / 10**18
        get_paired_wallet = float(trade_info[1]) / 10**18
        realized_buy_price = float(trade_info[2])
        sell_paired_binance = get_paired_wallet
        get_deposit_binance = sell_paired_binance * binance_price # assume sell cur price
        deposit_left = get_deposit_wallet + get_deposit_binance
        paired_left = get_paired_wallet - sell_paired_binance
        total_value_left = deposit_left + paired_left * binance_price
        pnl = total_value_left - test_deposit_token_amount
        pnl_pct = pnl / test_deposit_token_amount
        if self.config.deposit_token_amount == 'full':
            deposit_token_amount = self.rpcClient.get_balance('deposit') / 10**18
        else:
            deposit_token_amount = self.config.deposit_token_amount
        pnl_real_trade = pnl_pct * deposit_token_amount
        pnl_real_trade_with_gas = pnl_real_trade - self.TradeLogger.last_gas_total_cost
        
        logger.debug(f'потенциальный P&L реальной сделки с газом - {pnl_real_trade_with_gas:.4f}')

        if self.config.test_trade_big_discrepancy_thr <= real_dicrepancy: 
            logger.info(f'Есть расхождение {real_dicrepancy:.2f} - выглядит подозрительно. break {self.config.test_trade_big_discrepancy_sleep} sec')
            self.scheduler.sleep_steped(seconds=self.config.test_trade_big_discrepancy_sleep, stop_event=self.stop_event)
            return safe_mode, no_wait
        elif self.config.test_trade_good_discrepancy_thr <= real_dicrepancy:
            if pnl_real_trade_with_gas > 0:
                safe_mode = False 
                logger.info(f'Есть расхождение {real_dicrepancy:.2f} оно больше {self.config.test_trade_good_discrepancy_thr}. Выходим из сейф мода')
                no_wait = True
            else:
                logger.info(f'Есть расхождение {real_dicrepancy:.2f} оно больше {self.config.test_trade_good_discrepancy_thr}. Но потенциальный P&L отрицательный {pnl_real_trade_with_gas:.4f}. break {self.config.test_trade_small_discrepancy_sleep} sec')
                time.sleep(self.config.test_trade_small_discrepancy_sleep)
            return safe_mode, no_wait 
        else:
            logger.info(f'Не выгодно выходить из сейф мода')
            if real_dicrepancy < 0:
                logger.info(f'Реальное расхождение < 0. break {self.config.test_trade_negative_discrepancy_sleep} sec')
                time.sleep(self.config.test_trade_negative_discrepancy_sleep)
            else:
                logger.info(f'{self.config.test_trade_good_discrepancy_thr} > Реальное расхождение > 0. break {self.config.test_trade_small_discrepancy_sleep} sec') 
                time.sleep(self.config.test_trade_small_discrepancy_sleep)
            safe_mode = True
            return safe_mode, no_wait

    def rebalance(self):
        # весь usdt выводим с биржи
        self.BinanceClient.withdraw_token_from_binance(deposit_or_paired='deposit')
        # всю тену на биржу заводим
        self.rpcClient.deposit_to_binance(deposit_or_paired='paired')
        return True
        
    def reset_state(self):
        # check lp balance. if exists - withdraw
        lp_balance = self.rpcClient.get_balance(deposit_or_paired='lp')
        
        if lp_balance > 0.01:
            logger.info(f'LP balance {lp_balance/10**18:.4f} exists. Withdrawing first.')
            try:
                receipt = self.rpcClient._withdraw(lp_balance)
                amounts_dict = self.rpcClient.fetch_output(receipt)
                paired_returned  = amounts_dict.get(self.rpcClient.paired_token_adress, 0)
                try:
                    self.BinanceClient.market_sell(quantity=round(paired_returned / 10**18, 4))
                except Exception as e:
                    logger.warning(f'unable to sell THE {paired_returned / 10**18:.4f} на бинансе (вероятно < 5$)')
            except:
                return False
            
        # sell spot if [wallet + binance > futures]
        wallet_paired_balance = self.rpcClient.get_balance('paired') / 10 ** 18
        self.BinanceClient.sell_spot_if_needed(wallet_paired_balance)

        # gas 
        if self.rpcClient.need_gas:
            self.get_more_gas(self.config.gas_amount_buy)

        # CHECK BINANCE
        deposit_balance = self.BinanceClient.get_balance('deposit', spot_or_futures='spot')
        paired_balance = self.BinanceClient.get_balance('paired')
        deposit_balance_wallet = self.rpcClient.get_balance('deposit') / 10**18
        
        paired_price = self.BinanceClient.get_price()
        paired_balance_in_deposit = paired_balance * paired_price
        paired_pct_good = paired_balance_in_deposit > deposit_balance_wallet * self.config.min_paired_pct_binance
        
        if paired_pct_good:
            logger.info(f'Reserves are Good. Wallet:{deposit_balance_wallet:.2f} USDT. Binance:{paired_balance_in_deposit:.2f} THE (in USD). Max_sell_pct {paired_balance_in_deposit/deposit_balance_wallet*100:.2f} %')
            return 'ok'
        else:
            logger.info(f'Reserves are Bad. Wallet:{deposit_balance_wallet:.2f} USDT. Binance:{paired_balance_in_deposit:.2f} THE (in USD). It is {paired_balance_in_deposit/deposit_balance_wallet*100:.2f} %')
            try:
                res = self.rebalance()
                if res:
                    return 'ok'
                else:
                    return False
            except:
                logger.info('Reserves are Bad. Rebalance unknown error!')
                return False

    def check_trading_possibility(self, pool_price, binance_price):
        binance_fee = self.BinanceClient.taker_fee

        up_ntr = binance_price * (1 + binance_fee)
        dn_ntr = binance_price * (1 - binance_fee)
        tradeable = dn_ntr > pool_price
        if tradeable:
            discrepancy = abs(dn_ntr / pool_price - 1) * 100
        else:
            discrepancy = 0
        return discrepancy
    
    def get_more_gas(self, amount_in_usdt): # not tested
        pass
        # Очень много тонкостей + опасная фунция без тестов

        # logger.info(f"Buying BNB on Binance...")
        # order = self.BinanceClient.client.make_order(
        #     symbol="BNBUSDT",
        #     quoteOrderQty=str(amount_in_usdt)
        # )

        # bought_bnb = float(order["executedQty"])

        # # 2) Withdraw to wallet
        # logger.info(f"Withdrawing {bought_bnb:.5f} BNB to wallet {self.MY_ADDRESS}...")
        # wd = self.client.withdraw(
        #     coin="BNB",
        #     network="BSC",
        #     address=self.MY_ADDRESS,
        #     amount=bought_bnb
        # )

        # logger.info(f"BNB withdrawal tx: {wd}")

        # return True
        # # check bnb amount in wallet
        # # if less than threshold:
        # #     заводим USDT на биржу
        # #     чекаем баланс раз в период
        # #     если появился, покупаем BNB
        # #     выводим BNB
        # #     мониторим кошелек. когда придет, идем дальше
    


