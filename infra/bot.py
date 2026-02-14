import threading
import time
from loguru import logger
import random
from decimal import Decimal, ROUND_DOWN

from web3 import Web3
from eth_abi import encode as abi_encode

from core.types import TradeInfo, DiscrepancyResult, VolatilityCheck
from core.calculators import (
    calculate_discrepancy,
    evaluate_volatility_conditions,
    calculate_expected_pnl,
    plan_orders,
)
from core.capital_policy import CapitalPolicyReader

VAULT_SLOT_SCAN_MAX = 200
VAULT_SLOT_REDISCOVERY_INTERVAL_SEC = 300


def find_total_supply_slot(w3, vault_address, known_supply, max_slot=VAULT_SLOT_SCAN_MAX):
    """Brute-force find which slot totalSupply lives at."""
    for slot in range(max_slot):
        value = w3.eth.get_storage_at(vault_address, slot)
        stored = int.from_bytes(value, 'big')
        if stored == known_supply and stored > 0:
            return slot
    return None


def compute_balance_storage_key(address, mapping_slot):
    """Compute storage key for _balances[address] given the mapping slot."""
    key = abi_encode(['address', 'uint256'], [address, mapping_slot])
    return Web3.keccak(key)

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
        self.balance_state = None
        self.zero_discrep_counter = 0
        self.long_wait = False
        self.short_wait = False
        self.no_wait = False
        self.first_step = True
        self._last_reserve_adjustment_time = 0
        self.last_vol = 0.0
        self.last_twap = 0.0
        self._last_slot_discovery_attempt = 0.0
        self._slot_rediscovery_interval_sec = VAULT_SLOT_REDISCOVERY_INTERVAL_SEC
        self._slot_scan_max = VAULT_SLOT_SCAN_MAX

        # Discover vault storage layout for eth_call simulation
        self._discover_vault_slots()

        if initial_reset:
            logger.info(f'initial reset state')
            self.reset_state()

    def step(self):
        """
        Execute one trading iteration: check conditions, simulate, then trade or skip.

        Runtime assertions verify invariants that should never be violated.
        """
        # Periodic reserve adjustment (hourly)
        now = time.time()
        if now - self._last_reserve_adjustment_time >= 3600:  # 1 hour
            self._last_reserve_adjustment_time = now
            try:
                # Get deposit token USD price for non-stablecoins (e.g., ETH/USDT)
                if self.BinanceClient.deposit_token_name not in ['USDT', 'USDC']:
                    deposit_price_usd = self.BinanceClient.get_price(specific_symbol=f'{self.BinanceClient.deposit_token_name}USDT')
                else:
                    deposit_price_usd = None
                self.rpcClient.send_excess_deposit_to_binance(self.max_deposit_amnt, deposit_price_usd)
            except Exception as e:
                logger.warning(f'Error in periodic reserve adjustment: {e}')

        stop = self.pre_trade_things()
        if stop:
            return
    
        # Determine deposit amount
        wallet_deposit_with_decimals = int(self.rpcClient.get_balance('deposit'))
        if self.config.deposit_token_amount == 'full':
            # Use exact integer base units to avoid float->int overshoot in simulation.
            deposit_token_amount_with_decimal = wallet_deposit_with_decimals
        else:
            deposit_token_amount_with_decimal = self._to_base_units(
                self.config.deposit_token_amount,
                self.rpcClient.deposit_token_decimals
            )
            if wallet_deposit_with_decimals < deposit_token_amount_with_decimal:
                wallet_h = self._from_base_units(wallet_deposit_with_decimals, self.rpcClient.deposit_token_decimals)
                need_h = self._from_base_units(deposit_token_amount_with_decimal, self.rpcClient.deposit_token_decimals)
                logger.info(
                    f'Wallet deposit too low for configured trade amount: '
                    f'{wallet_h:.6f} < {need_h:.6f} {self.BinanceClient.deposit_token_name}'
                )
                self.long_wait = True
                return

        deposit_token_amount = self._from_base_units(
            deposit_token_amount_with_decimal,
            self.rpcClient.deposit_token_decimals
        )

        # Runtime assertion: must have enough balance to trade
        assert deposit_token_amount_with_decimal > 0, "Invariant violation: deposit amount must be positive"

        binance_price = self.BinanceClient.get_price()
        try:
            sim_pnl_usd, realized_price = self.simulate_trade(deposit_token_amount_with_decimal, binance_price)
            discrepancy = self.check_trading_possibility(realized_price, binance_price)
            logger.info(f'Simulation: realized={realized_price:.6f} binance={binance_price:.6f} pnl=${sim_pnl_usd:.3f}')
        except Exception as e:
            logger.warning(f'Simulation failed: {e}')
            self.long_wait = True
            return

        if sim_pnl_usd < self.config.min_expected_pnl:
            logger.info(f'Simulation P&L ${sim_pnl_usd:.3f} < min ${self.config.min_expected_pnl:.2f}. Skip.')
            self.long_wait = True
            return

        # # if disc = 0 often -> long wait
        # if discrepancy == 0:
        #     self.zero_discrep_counter += 1
        #     if self.zero_discrep_counter >= self.config.zero_discrep_counter_need:
        #         self.long_wait = True
        # else:
        #     self.zero_discrep_counter = 0
        #     self.long_wait = False
        # # check global thr
        # if discrepancy <= self.config.discrepancy_global_threshold:
        #     return True, 0 # # stop, discrepancy
        
        if discrepancy <= 0:
            logger.info(f"Zero/negative discrepancy after pre-trade checks ({discrepancy:.6f}). Skip this step.")
            self.long_wait = True
            return


        # # 6) trade block
        # try:
        #     logger.info(f"---СДЕЛКА---")

        #     trade_info, trade_result = self.real_trade(deposit_token_amount_with_decimal)

        #     # Runtime assertions: trade results must be valid
        #     assert trade_info.paired_returned >= 0, f"Invariant violation: paired_returned cannot be negative, got {trade_info.paired_returned}"

        #     self.balance_state = 'changed'
        #     self.no_wait = self.TradeLogger.log_trade(deposit_amount=deposit_token_amount, sell_order=trade_result, trade_info=trade_info, expected_discrepancy_pct=discrepancy, volatility=self.last_vol, twap=self.last_twap)
        # except AssertionError:
        #     # Re-raise assertion errors - these are bugs we want to catch
        #     raise
        # except Exception as e:
        #     logger.info(f'Error in trade block {e}')
        #     self.balance_state = 'changed'
        #     self.no_wait = True
    
    @property
    def max_deposit_amnt(self) -> float:
        """Current max deposit amount from capital policy."""
        return self.capital_policy.max_deposit_amnt

    @staticmethod
    def _to_base_units(amount, decimals: int) -> int:
        """Convert token amount to integer base units without float rounding errors."""
        scaled = Decimal(str(amount)) * (Decimal(10) ** decimals)
        return int(scaled.to_integral_value(rounding=ROUND_DOWN))

    @staticmethod
    def _from_base_units(amount_with_decimals: int, decimals: int) -> float:
        """Convert integer base units to human-readable amount."""
        return float(Decimal(amount_with_decimals) / (Decimal(10) ** decimals))

    def pre_trade_things(self):
        # 1) ЗАПУСКАЕМ / ПЕРЕЗАПУСКАЕМ TWM
        # self.price_stream.ensure_running()

        # Check for capital policy updates
        if self.capital_policy.check_for_updates():
            self.balance_state = 'changed'

        if self.config.skip_vol_check:
            if self.first_step:
                logger.info('skip_vol_check=true: skipping initial volatility warmup')
                self.first_step = False
            # Volatility gate is explicitly disabled for this pair.
            self.last_vol = 0.0
            self.last_twap = 0.0
        else:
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
                logger.info(
                    f"Market conditions unfavorable: {vol_check.reason} | "
                    f"vol={current_vol:.2f} (thr={self.config.vol_threshold}) | "
                    f"twap={twap:.4f} price={current_price:.4f} | SKIP trade"
                )
                return True, 0  # stop, discrepancy

        # CHECK DEPOSIT RATIO (PNL -CORRELATED)
        # ЛУЧШЕ РЕЖЕ
        deposit_ratio = self.get_current_deposit_ratio()
        if deposit_ratio > self.config.deposit_ratio_thershold:
            logger.info(f'deposit ratio {deposit_ratio*100:.4f} %') # OR // HUGE BREAK 30 MIN // 1 HOUR // MORE
            self.scheduler.sleep_steped(3600, self.stop_event)
            return True, 0
        
        # 3) RESET STATE IF NEEDED
        if self.balance_state is None or self.balance_state == 'changed':
            self.balance_state = self.reset_state()

        # 3.5) SKIP IF WALLET HAS INSUFFICIENT DEPOSIT TOKEN
        wallet_deposit = self.rpcClient.get_balance('deposit') / 10**self.rpcClient.deposit_token_decimals
        if wallet_deposit < self.config.test_deposit_token_amount:
            logger.info(f'Wallet deposit too low to trade: {wallet_deposit:.2f} {self.BinanceClient.deposit_token_name}')
            self.long_wait = True
            return True, 0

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
        
        return False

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
                deal_result0 = {
                    "sold": 0,
                    "received": 0,
                    "sold_asset": self.BinanceClient.paired_token_name,
                    "received_asset": self.BinanceClient.deposit_token_name,
                    "raw": None,
                }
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
                deal_result = dict(deal_result0)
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

    def _discover_vault_slots(self):
        """Discover vault storage layout for eth_call simulation at startup."""
        self._last_slot_discovery_attempt = time.time()
        rpc = self.rpcClient
        balance_slot = None
        shares = None
        supply_slot = None
        supply_slot_hex = None
        supply_hex = None
        try:
            current_supply = self.rpcClient.vault_contract.functions.totalSupply().call()
            supply_slot = find_total_supply_slot(
                self.rpcClient.w3,
                self.rpcClient.vault_address,
                current_supply,
                max_slot=self._slot_scan_max,
            )
            if supply_slot is None:
                logger.warning('Could not find totalSupply storage slot. Simulation disabled.')
                self._supply_slot = None
                self._balance_slot = None
                return

            # Common OZ ERC20 layout: _balances is at (supply_slot - 2)
            balance_slot = supply_slot - 2

            # Verify by running a test simulation
            amount_wei = self._to_base_units(
                self.config.test_deposit_token_amount,
                self.rpcClient.deposit_token_decimals
            )
            if rpc.t0_deposit:
                shares = rpc.vault_contract.functions.deposit(
                    amount_wei, 0, rpc.MY_ADDRESS
                ).call({'from': rpc.MY_ADDRESS})
            else:
                shares = rpc.vault_contract.functions.deposit(
                    0, amount_wei, rpc.MY_ADDRESS
                ).call({'from': rpc.MY_ADDRESS})

            new_supply = current_supply + shares
            balance_key = compute_balance_storage_key(rpc.MY_ADDRESS, balance_slot)
            balance_key_hex = '0x' + balance_key.hex()
            shares_hex = '0x' + shares.to_bytes(32, 'big').hex()
            supply_slot_hex = '0x' + supply_slot.to_bytes(32, 'big').hex()
            supply_hex = '0x' + new_supply.to_bytes(32, 'big').hex()

            state_override = {
                rpc.vault_address: {
                    'stateDiff': {
                        balance_key_hex: shares_hex,
                        supply_slot_hex: supply_hex,
                    }
                }
            }
            rpc.vault_contract.functions.withdraw(
                shares, rpc.MY_ADDRESS
            ).call({'from': rpc.MY_ADDRESS}, state_override=state_override)

            self._supply_slot = supply_slot
            self._balance_slot = balance_slot
            logger.info(f'Vault slots discovered: supply={supply_slot}, balance={balance_slot}')
        except Exception as e:
            logger.warning(f'Vault slot discovery failed: {e}. Trying other balance slots...')
            # Fallback: try all slots
            try:
                if shares is None or supply_slot is None or supply_slot_hex is None or supply_hex is None:
                    logger.warning('Slot discovery fallback lacks prerequisite data. Simulation disabled.')
                    self._supply_slot = None
                    self._balance_slot = None
                    return
                for try_slot in range(self._slot_scan_max):
                    if balance_slot is not None and try_slot == balance_slot:
                        continue
                    try:
                        balance_key = compute_balance_storage_key(rpc.MY_ADDRESS, try_slot)
                        balance_key_hex = '0x' + balance_key.hex()
                        state_override = {
                            rpc.vault_address: {
                                'stateDiff': {
                                    balance_key_hex: shares_hex,
                                    supply_slot_hex: supply_hex,
                                }
                            }
                        }
                        rpc.vault_contract.functions.withdraw(
                            shares, rpc.MY_ADDRESS
                        ).call({'from': rpc.MY_ADDRESS}, state_override=state_override)
                        self._supply_slot = supply_slot
                        self._balance_slot = try_slot
                        logger.info(f'Vault slots discovered (fallback): supply={supply_slot}, balance={try_slot}')
                        return
                    except Exception:
                        continue
                logger.warning('Could not find working storage layout. Simulation disabled.')
                self._supply_slot = None
                self._balance_slot = None
            except Exception:
                self._supply_slot = None
                self._balance_slot = None

    def _ensure_vault_slots_ready(self) -> bool:
        """Ensure simulation slots are known; retry discovery periodically if needed."""
        if self._supply_slot is not None and self._balance_slot is not None:
            return True

        now = time.time()
        elapsed = now - self._last_slot_discovery_attempt
        if elapsed >= self._slot_rediscovery_interval_sec:
            logger.warning(
                'Vault slots unavailable for simulation. Retrying discovery '
                f'(last attempt {elapsed:.0f}s ago).'
            )
            self._discover_vault_slots()

        return self._supply_slot is not None and self._balance_slot is not None

    def simulate_trade(self, deposit_amount_with_decimals: int, binance_price: float) -> float:
        """
        Simulate deposit→withdraw via eth_call and compute predicted PnL in USD.

        Returns:
            sim_pnl_usd: Predicted P&L in USD after gas costs
        """
        if not self._ensure_vault_slots_ready():
            raise RuntimeError('Vault storage slots not discovered. Cannot simulate.')

        rpc = self.rpcClient
        amount_wei = int(deposit_amount_with_decimals)
        if amount_wei <= 0:
            raise ValueError(f'deposit_amount_with_decimals must be positive, got {amount_wei}')
        deposit_amount = self._from_base_units(amount_wei, rpc.deposit_token_decimals)

        # Step 1: simulate deposit → shares
        if rpc.t0_deposit:
            shares = rpc.vault_contract.functions.deposit(
                amount_wei, 0, rpc.MY_ADDRESS
            ).call({'from': rpc.MY_ADDRESS})
        else:
            shares = rpc.vault_contract.functions.deposit(
                0, amount_wei, rpc.MY_ADDRESS
            ).call({'from': rpc.MY_ADDRESS})

        # Step 2: simulate withdraw with state overrides
        current_supply = rpc.vault_contract.functions.totalSupply().call()
        new_supply = current_supply + shares

        balance_key = compute_balance_storage_key(rpc.MY_ADDRESS, self._balance_slot)
        balance_key_hex = '0x' + balance_key.hex()
        shares_hex = '0x' + shares.to_bytes(32, 'big').hex()
        supply_slot_hex = '0x' + self._supply_slot.to_bytes(32, 'big').hex()
        supply_hex = '0x' + new_supply.to_bytes(32, 'big').hex()

        state_override = {
            rpc.vault_address: {
                'stateDiff': {
                    balance_key_hex: shares_hex,
                    supply_slot_hex: supply_hex,
                }
            }
        }

        amount0, amount1 = rpc.vault_contract.functions.withdraw(
            shares, rpc.MY_ADDRESS
        ).call({'from': rpc.MY_ADDRESS}, state_override=state_override)

        if rpc.t0_deposit:
            deposit_returned = amount0
            paired_returned = amount1
        else:
            deposit_returned = amount1
            paired_returned = amount0

        deposit_returned_h = deposit_returned / 10 ** rpc.deposit_token_decimals
        paired_returned_h = paired_returned / 10 ** rpc.paired_token_decimals

        net_cost = deposit_amount - deposit_returned_h
        realized_price = net_cost / paired_returned_h if paired_returned_h > 0 else float('inf')

        # Compute PnL
        sell_proceeds = paired_returned_h * binance_price * (1 - self.BinanceClient.taker_fee)
        total_back = deposit_returned_h + sell_proceeds
        pnl_pct = (total_back / deposit_amount - 1) if deposit_amount > 0 else 0

        # Scale to USD
        if self.BinanceClient.deposit_token_name not in ['USDT', 'USDC']:
            deposit_price_usd = self.BinanceClient.get_price(specific_symbol=f'{self.BinanceClient.deposit_token_name}USDT')
        else:
            deposit_price_usd = 1.0

        pnl_usd = pnl_pct * deposit_amount * deposit_price_usd - self.TradeLogger.last_gas_total_cost

        return pnl_usd, realized_price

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
