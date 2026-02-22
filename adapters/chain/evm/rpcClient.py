# infra/bsc_client.py
from web3 import Web3
from dotenv import load_dotenv
import os
import json
from loguru import logger
import time
from decimal import Decimal, ROUND_DOWN

from core.types import TradeInfo

class rpcClient:
    def __init__(self, config):
        self.MY_ADDRESS = Web3.to_checksum_address(config.MY_ADDRESS)

        load_dotenv()
        if config.SECOND_ADDRESS:
            self.SECOND_ADDRESS = Web3.to_checksum_address(config.SECOND_ADDRESS)
        self.PRIVATE_KEY = os.getenv("PRIVATE_KEY")
        self.DEPOSIT_ADDRESS = Web3.to_checksum_address(config.DEPOSIT_ADDRESS)
        
        logger.info(f'Подключаюсь к {config.network} RPC')
        RPC_URL = os.getenv(f"{config.network}_RPC")
        self.w3 = Web3(Web3.HTTPProvider(RPC_URL))
        assert self.w3.is_connected(), f"Не удалось подключиться к {config.network} RPC"

        self.pool_id = config.pool_id
        self.vault_address = config.vault_address
        self.paired_token_adress = config.paired_token_adress
        self.deposit_token_adress = config.deposit_token_adress
        self.gas_token_adress = config.gas_token_adress
        self.pool_abi_path = config.pool_abi_path
        self.vault_abi_path = config.vault_abi_path
        self.erc_20_abi_path = config.token_abi_path
        self.deposit_token_name = config.deposit_token_name
        self.paired_token_name = config.paired_token_name
        self.CHAIN_ID = config.CHAIN_ID

        logger.info("Loading  ABIs...")
        with open(self.vault_abi_path, "r") as f:
            contract_abi = json.load(f)
        self.vault_contract = self.w3.eth.contract(address=self.vault_address, abi=contract_abi)
        
        with open(self.erc_20_abi_path, "r") as f:
            erc_20_abi = json.load(f)
        self.lp_contract = self.w3.eth.contract(address=self.vault_address, abi=erc_20_abi)
        self.deposit_token_contract = self.w3.eth.contract(address=self.deposit_token_adress, abi=erc_20_abi)
        self.paired_token_contract = self.w3.eth.contract(address=self.paired_token_adress, abi=erc_20_abi)
        if self.paired_token_adress == "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38":  # wS special case
            with open('abis/0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38.json', "r") as f:
                wS_abi = json.load(f)
            self.paired_token_contract = self.w3.eth.contract(address=self.paired_token_adress, abi=wS_abi)
        self.gas_contract = self.w3.eth.contract(address=self.gas_token_adress, abi=erc_20_abi)

        self.deposit_token_decimals = self.deposit_token_contract.functions.decimals().call()
        self.paired_token_decimals = self.paired_token_contract.functions.decimals().call()
        self.lp_token_decimals = self.lp_contract.functions.decimals().call()

        with open(self.pool_abi_path, "r") as f:
            pool_abi = json.load(f)
        self.pool_contract = self.w3.eth.contract(address=self.pool_id, abi=pool_abi)

        self.paired_last = self.get_balance('paired') / 10 ** self.paired_token_decimals
        logger.info("ABIs загружены")

        self.need_gas = False

        self.t0_deposit = self.vault_contract.functions.allowToken0().call()

        self.last_price = self.get_price()

    def get_balance(self, deposit_or_paired):
        if deposit_or_paired == "deposit":
            balance = self.deposit_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "paired":
            balance = self.paired_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "lp":
            balance = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == 'gas':
            balance = self.gas_contract.functions.balanceOf(self.MY_ADDRESS).call()
            
        else:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired' или 'lp' или 'gas'")
        return balance

    def refresh_paired_cache(self):
        paired_balance = self.get_balance('paired')
        self.paired_last = paired_balance / 10 ** self.paired_token_decimals
    
    def _deposit(self, amount_with_decimals): 
        if self.t0_deposit:
            func = self.vault_contract.functions.deposit(amount_with_decimals, 0, Web3.to_checksum_address(self.MY_ADDRESS)) 
        else:
            func = self.vault_contract.functions.deposit(0, amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
        receipt = self._build_sign_send(func)
        logger.info(f'deposit {amount_with_decimals / 10 ** self.deposit_token_decimals} {self.deposit_token_name} to vault')
        return receipt

    def _withdraw(self, lp_amount_with_decimals):
        func = self.vault_contract.functions.withdraw(lp_amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
        receipt = self._build_sign_send(func)
        logger.info(F'withdraw {lp_amount_with_decimals / 10 ** self.lp_token_decimals:.2f} LP tokens from vault')
        return receipt
    
    def trade(self, deposit_token_amount, with_decimal=False):# S - PAIRED. 
        # deposit_token_amount - NO DECIMAL
        if with_decimal:
            deposit_token_amount_with_decimals = int(deposit_token_amount)
        else:
            precision = min(6, self.deposit_token_decimals)
            quant = Decimal(f"1e-{precision}")
            amount = Decimal(str(deposit_token_amount)).quantize(quant, rounding=ROUND_DOWN)
            scale = Decimal(10) ** self.deposit_token_decimals
            deposit_token_amount_with_decimals = int((amount * scale).to_integral_value(rounding=ROUND_DOWN))
        deposit_receipt = self._deposit(deposit_token_amount_with_decimals)
        time.sleep(4)
        
        lp_balance_with_decimals = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        if lp_balance_with_decimals <= 0:
            logger.warning("LP balance is zero after deposit. Let's wait a bit more.")
            for i in range(5):
                lp_balance_with_decimals = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
                logger.warning(f"{i} iteration. LP balance {lp_balance_with_decimals:.4f}")
                if lp_balance_with_decimals > 0:
                    break
                time.sleep(2)

        balance_deposit_before = self.get_balance('deposit')  # decimals included
        balance_paired_before  = self.get_balance('paired')
        withdraw_receipt = self._withdraw(lp_balance_with_decimals)
        tokens_get = self.fetch_output(withdraw_receipt)
        deposit_amnt_returned_with_decimals = tokens_get.get(self.deposit_token_adress, 0)
        paired_amnt_returned_with_decimals  = tokens_get.get(self.paired_token_adress, 0)
        if deposit_amnt_returned_with_decimals == 0 and paired_amnt_returned_with_decimals == 0:
            logger.warning("Withdraw returned zero by events. Waiting for real balance update...")
            for i in range(5):
                balance_deposit_after = self.get_balance('deposit')
                balance_paired_after  = self.get_balance('paired')

                delta_d = balance_deposit_after - balance_deposit_before
                delta_p = balance_paired_after - balance_paired_before

                logger.warning(
                    f"{i} iteration. Δdeposit={delta_d:.4f} Δpaired={delta_p:.4f}"
                )
                if delta_d > 0 or delta_p > 0:
                    deposit_amnt_returned_with_decimals = max(delta_d, 0)
                    paired_amnt_returned_with_decimals = max(delta_p, 0)
                    break
                time.sleep(2)

        paired_returned_h = paired_amnt_returned_with_decimals / 10**self.paired_token_decimals
        if paired_returned_h > 0:
            realized_price = ((deposit_token_amount_with_decimals - deposit_amnt_returned_with_decimals) / 10**self.deposit_token_decimals) / paired_returned_h
        else:
            realized_price = float("inf")
        price = self.get_price()
        paired_returned_in_deposit = paired_returned_h * price
        denominator = deposit_amnt_returned_with_decimals/10**self.deposit_token_decimals + paired_returned_in_deposit
        paired_returned_pct = paired_returned_in_deposit / denominator * 100 if denominator > 0 else 0
        logger.debug(f'realized_price {realized_price:.4f} (true:{price:.4f}) в {self.paired_token_name} вернулось {paired_returned_pct:.2f} %')

        return TradeInfo(
            deposit_returned=deposit_amnt_returned_with_decimals,
            paired_returned=paired_amnt_returned_with_decimals,
            realized_price=realized_price,
            deposit_receipt=dict(deposit_receipt),
            withdraw_receipt=dict(withdraw_receipt)
        )
    
    def get_price(self): # NOT GENERAL
        sqrtPrice = self.pool_contract.functions.globalState().call()[0] 
        # NOT GENERAL!!!
        if self.t0_deposit:
            price = 1 / (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals)
        else:
            price = (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals)
        self.last_price = price
        return price

    def fetch_output(self, receipt): 

        transfer_topic = Web3.keccak(text="Transfer(address,address,uint256)").hex()
        result = {}
        for log in receipt.logs:
            if log.topics[0].hex() == transfer_topic:
                to_addr = "0x" + log.topics[2].hex()[-40:]
                token_address = log.address
                value = int.from_bytes(log.data, byteorder='big')
                if to_addr.lower() == self.MY_ADDRESS.lower():
                    if token_address not in result:
                        result[token_address] = 0
                    result[token_address] += value
        return result
    
    def wait_for_inclusion(self, tx_hash, timeout=600, poll=2):
        start = time.time()

        while time.time() - start < timeout:
            try:
                logger.debug(f'Waiting for TX inclusion')
                receipt = self.w3.eth.get_transaction_receipt(tx_hash)
                if receipt and receipt.blockNumber is not None:
                    return receipt
            except Exception:
                pass

            time.sleep(poll)

        raise TimeoutError(f"TX not included in block: {tx_hash.hex()}")

    def _send_with_nonce_retry(self, tx, max_retries=3, retry_delay=2):
        """Send transaction with retry on 'nonce too low' error."""
        for attempt in range(max_retries):
            try:
                signed = self.w3.eth.account.sign_transaction(tx, self.PRIVATE_KEY)
                tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
                logger.info(f"TX sent: {tx_hash.hex()}")
                return tx_hash
            except Exception as e:
                error_str = str(e).lower()

                # TX was broadcast but RPC returned error — treat as success
                if 'already known' in error_str or 'already exists' in error_str:
                    logger.warning(f"TX already known despite error, returning hash: {signed.hash.hex()}")
                    return signed.hash

                error_data = getattr(e, 'args', [{}])
                is_nonce_error = (
                    'nonce too low' in error_str or
                    (isinstance(error_data[0], dict) and error_data[0].get('code') == -32000 and 'nonce' in error_data[0].get('message', '').lower())
                )
                if is_nonce_error and attempt < max_retries - 1:
                    # Check if the TX was actually broadcast despite the error
                    try:
                        self.w3.eth.get_transaction(signed.hash)
                        logger.warning(f"TX found in mempool despite error, returning hash: {signed.hash.hex()}")
                        return signed.hash
                    except Exception:
                        pass  # TX truly wasn't sent, safe to retry

                    logger.warning(f"Nonce too low error, retrying in {retry_delay}s... (attempt {attempt + 1}/{max_retries})")
                    time.sleep(retry_delay)
                    new_nonce = self.w3.eth.get_transaction_count(self.MY_ADDRESS, "pending")
                    logger.info(f"Refreshed nonce: {tx['nonce']} -> {new_nonce}")
                    tx["nonce"] = new_nonce
                else:
                    raise

    def _build_sign_send(self, func_tx):
        tx_dict = {
            "from": self.MY_ADDRESS,
            "nonce": self.w3.eth.get_transaction_count(self.MY_ADDRESS, "pending"),
            "value": 0,
            "chainId": self.CHAIN_ID,
            "gasPrice": self.w3.eth.generate_gas_price() or self.w3.eth.gas_price,
        }

        tx = func_tx.build_transaction(tx_dict)

        try:
            gas_est = self.w3.eth.estimate_gas(tx)
        except Exception as e:
            error_str = str(e).lower()
            # If the contract itself reverts, don't send the TX — it will fail on-chain
            if 'execution reverted' in error_str or 'revert' in error_str:
                raise
            # Non-revert failures (RPC timeout, etc.) — use fallback gas
            logger.warning(f"Gas estimation failed (non-revert), using fallback: {e}")
            gas_est = 600_000

        tx["gas"] = int(gas_est * 1.5)

        tx_hash = self._send_with_nonce_retry(tx)

        receipt = self.wait_for_inclusion(tx_hash)

        if receipt.status != 1:
            raise RuntimeError(f"TX reverted: {tx_hash.hex()}")

        logger.info(
            f"TX included: {tx_hash.hex()} | block={receipt.blockNumber}"
        )

        return receipt


    def deposit_to_binance(self, deposit_or_paired): # not tested
        if self.paired_token_adress == '0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38': # wS - special case
            if deposit_or_paired == 'paired':
                s_balance_was = self.w3.eth.get_balance(self.MY_ADDRESS)
                wS_balance_with_decimals = self.get_balance('paired')
                if wS_balance_with_decimals > 0:
                    logger.info(f"Unwrapping {wS_balance_with_decimals / 10**self.paired_token_decimals:.6f} wS to S")
                    func = self.paired_token_contract.functions.withdraw(wS_balance_with_decimals)
                    unwrap_receipt = self._build_sign_send(func)
                    s_balance_new = self.w3.eth.get_balance(self.MY_ADDRESS)
                    if s_balance_was >= s_balance_new:
                        for i in range(5):
                            logger.info(f"{i} iteration. S balance {s_balance_new / 10**self.paired_token_decimals:.6f}. was balance {s_balance_was / 10**self.paired_token_decimals:.6f}")
                            s_balance_new = self.w3.eth.get_balance(self.MY_ADDRESS)
                            if s_balance_new > s_balance_was:
                                break
                            time.sleep(5)
                                    
                else:
                    logger.info("No wS balance to unwrap")
                    s_balance_new = self.w3.eth.get_balance(self.MY_ADDRESS)
                ## break пока нода не обновит балансы?
                logger.debug(f"S balance after unwrap: {s_balance_new / 10**self.paired_token_decimals:.6f} S")
                s_price = self.get_price()
                s_balance_in_usd = s_balance_new / 10**self.paired_token_decimals * s_price
                s_balance_to_send = (s_balance_in_usd - 3) / s_price  # keep 1.5$ in S
                if s_balance_to_send > 1:
                    time.sleep(2)
                    tx = {
                        "from": self.MY_ADDRESS,
                        "to": self.DEPOSIT_ADDRESS,
                        "value": int(s_balance_to_send * 10 ** self.paired_token_decimals),
                        "nonce": self.w3.eth.get_transaction_count(self.MY_ADDRESS, "pending"),
                        "chainId": self.CHAIN_ID,
                        "gasPrice": self.w3.eth.gas_price,
                    }

                    gas_est = self.w3.eth.estimate_gas(tx)
                    tx["gas"] = int(gas_est * 1.5)

                    tx_hash = self._send_with_nonce_retry(tx)
                    receipt = self.wait_for_inclusion(tx_hash)

                    logger.info(f"Sent {s_balance_to_send:.6f} S to Binance")
                    return
                else:
                    logger.info(f"S balance is {s_balance_in_usd:.6f}$, too small to send (need > 2$ after keeping)")
                    return

        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть deposit или paired")
        token_name = self.paired_token_name if deposit_or_paired == 'paired' else self.deposit_token_name
        token_decimals = self.paired_token_decimals if deposit_or_paired == 'paired' else self.deposit_token_decimals


        token_balance_with_decimals = self.get_balance(deposit_or_paired)
        token_balance = token_balance_with_decimals / 10 ** token_decimals
        token_balance_in_deposit = token_balance if deposit_or_paired == 'deposit' else token_balance * self.last_price # лучше сделать in STABLE!
        if token_balance_in_deposit > 2:
            if deposit_or_paired == 'paired':
                transfer_func = self.paired_token_contract.functions.transfer(self.DEPOSIT_ADDRESS, token_balance_with_decimals)
            else:
                transfer_func = self.deposit_token_contract.functions.transfer(self.DEPOSIT_ADDRESS, token_balance_with_decimals)
            receipt = self._build_sign_send(transfer_func)
            logger.info(f'{token_balance:.4f} {token_name} отправлен на Binance')
        else:
            logger.info(f'Нет токенов. Нечего заводить')

    def send_excess_deposit_to_binance(
        self,
        max_deposit_amnt,
        deposit_token_price_usd=None,
        threshold_usd=50,
        flush_tail_below_threshold=False
    ):
        """
        Send excess deposit tokens to Binance if wallet exceeds capital policy.

        Args:
            max_deposit_amnt: Maximum deposit token amount per capital policy (in USD)
            deposit_token_price_usd: Price of deposit token in USD (required for non-stablecoin deposits)
            threshold_usd: Minimum USD excess required to trigger transfer
            flush_tail_below_threshold: If True, also send leftover if post-transfer
                wallet remainder is below threshold_usd.

        Returns:
            bool: True if tokens were sent, False otherwise
        """
        # Get current wallet balance
        wallet_balance_with_decimals = self.get_balance('deposit')
        wallet_balance_token = wallet_balance_with_decimals / 10**self.deposit_token_decimals

        # Convert max_deposit if non-stable deposit token (e.g., ETH, wS)
        effective_max = max_deposit_amnt
        if self.deposit_token_name not in ['USDT', 'USDC']:
            if deposit_token_price_usd is None:
                raise ValueError(f"deposit_token_price_usd required for non-stablecoin deposit token {self.deposit_token_name}")
            wallet_balance_usd = wallet_balance_token * deposit_token_price_usd
        else:
            deposit_token_price_usd = 1.0
            wallet_balance_usd = wallet_balance_token

        # Calculate excess
        excess_usd = wallet_balance_usd - effective_max

        # Policy target is zero + flush enabled => flush all even if below threshold.
        if flush_tail_below_threshold and effective_max == 0 and wallet_balance_with_decimals > 0:
            amount_with_decimals = wallet_balance_with_decimals
            sent_usd = wallet_balance_usd
        else:
            if excess_usd <= threshold_usd:
                logger.debug(
                    f'[Capital Policy] No excess to send '
                    f'(wallet: {wallet_balance_usd:.2f}, policy: {effective_max:.2f}, '
                    f'threshold: {threshold_usd:.2f})'
                )
                return False

            send_usd = excess_usd
            if flush_tail_below_threshold:
                remainder_usd = wallet_balance_usd - send_usd
                if 0 < remainder_usd < threshold_usd:
                    send_usd += remainder_usd

            # Safety bounds
            send_usd = min(send_usd, wallet_balance_usd)
            if send_usd <= 0:
                logger.debug(
                    f'[Capital Policy] No excess to send '
                    f'(wallet: {wallet_balance_usd:.2f}, policy: {effective_max:.2f})'
                )
                return False

            amount_with_decimals = int(send_usd / deposit_token_price_usd * 10**self.deposit_token_decimals)
            amount_with_decimals = min(amount_with_decimals, wallet_balance_with_decimals)
            if amount_with_decimals <= 0:
                logger.debug(
                    f'[Capital Policy] Calculated transfer amount is zero '
                    f'(wallet: {wallet_balance_usd:.2f}, policy: {effective_max:.2f})'
                )
                return False
            sent_usd = amount_with_decimals / 10**self.deposit_token_decimals * deposit_token_price_usd

        transfer_func = self.deposit_token_contract.functions.transfer(
            self.DEPOSIT_ADDRESS,
            amount_with_decimals
        )
        _ = self._build_sign_send(transfer_func)
        logger.info(
            f'[Capital Policy] Sent {sent_usd:.2f} {self.deposit_token_name} excess to Binance '
            f'(wallet: {wallet_balance_usd:.2f}, policy: {effective_max:.2f}, '
            f'threshold: {threshold_usd:.2f}, flush_tail={flush_tail_below_threshold})'
        )
        return True

    def get_total_amounts_in_vault(self):
        if self.t0_deposit:
            total_deposit_amount, total_paired_amount = self.vault_contract.functions.getTotalAmounts().call()
        else:
            total_paired_amount, total_deposit_amount = self.vault_contract.functions.getTotalAmounts().call()
        # print(total_deposit_amount, 10 ** self.deposit_token_decimals, total_paired_amount, 10 ** self.paired_token_decimals)
        return total_deposit_amount / 10 ** self.deposit_token_decimals, total_paired_amount / 10 ** self.paired_token_decimals
    
    def approve_deposit_token(self, amount=None):  # not tested
        if amount is None:
            amount = 2**256 - 1

        func = self.deposit_token_contract.functions.approve(
            Web3.to_checksum_address(self.vault_address),
            int(amount)
        )

        receipt = self._build_sign_send(func)
        logger.info(f"Approved {self.deposit_token_name}: {amount/10**self.deposit_token_decimals:.4f} to vault")
        return receipt
