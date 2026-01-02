# infra/bsc_client.py
from web3 import Web3
from dotenv import load_dotenv
import os
import json
from loguru import logger
import time

class rpcClientTHE:
    def __init__(self, config_theusdt, config_theusdc):
        config = config_theusdt
        self.MY_ADDRESS = Web3.to_checksum_address(config.MY_ADDRESS)
        if config.SECOND_ADDRESS:
            self.SECOND_ADDRESS = Web3.to_checksum_address(config.SECOND_ADDRESS)

        load_dotenv()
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

        self.t0_deposit = self.vault_contract.functions.allowToken0().call()

        self.last_price = self.get_price()

        # THEUSDC
        self.pool_id1 = config_theusdc.pool_id
        self.vault_address1 = config_theusdc.vault_address
        self.deposit_token_adress1 = config_theusdc.deposit_token_adress
        self.pool_abi_path1 = config_theusdc.pool_abi_path
        self.vault_abi_path1 = config_theusdc.vault_abi_path
        self.deposit_token_name1 = config_theusdc.deposit_token_name
        self.vault_contract1 = self.w3.eth.contract(address=self.vault_address1, abi=contract_abi)
        self.lp_contract1 = self.w3.eth.contract(address=self.vault_address1, abi=erc_20_abi)
        self.deposit_token_contract1 = self.w3.eth.contract(address=self.deposit_token_adress1, abi=erc_20_abi)
        self.deposit_token_decimals1 = self.deposit_token_contract1.functions.decimals().call()
        self.pool_contract = self.w3.eth.contract(address=self.pool_id1, abi=pool_abi)
        self.t0_deposit1 = self.vault_contract1.functions.allowToken0().call()
        self.last_price1 = self.get_price()

    def get_balance(self, deposit_or_paired, theusdt_theusdc):
        if theusdt_theusdc == 'THEUSDT':
            if deposit_or_paired == "deposit":
                balance = self.deposit_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
            elif deposit_or_paired == "paired":
                balance = self.paired_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
                self.paired_last = balance / self.paired_token_decimals
            elif deposit_or_paired == "lp":
                balance = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
            elif deposit_or_paired == 'gas':
                balance = self.gas_contract.functions.balanceOf(self.MY_ADDRESS).call()
            else:
                raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired' или 'lp' или 'gas'")
            return balance
        elif theusdt_theusdc == 'THEUSDC':
            if deposit_or_paired == "deposit":
                balance = self.deposit_token_contract1.functions.balanceOf(self.MY_ADDRESS).call()
            elif deposit_or_paired == "paired":
                balance = self.paired_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
                self.paired_last = balance / self.paired_token_decimals
            elif deposit_or_paired == "lp":
                balance = self.lp_contract1.functions.balanceOf(self.MY_ADDRESS).call()
            elif deposit_or_paired == 'gas':
                balance = self.gas_contract.functions.balanceOf(self.MY_ADDRESS).call()
            else:
                raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired' или 'lp' или 'gas'")
            return balance

    def _deposit(self, amount_with_decimals, theusdt_theusdc): 
        if theusdt_theusdc == 'THEUSDT':
            if self.t0_deposit:
                func = self.vault_contract.functions.deposit(amount_with_decimals, 0, Web3.to_checksum_address(self.MY_ADDRESS)) 
            else:
                func = self.vault_contract.functions.deposit(0, amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
            receipt = self._build_sign_send(func)
            logger.info(f'deposit {amount_with_decimals / 10 ** self.deposit_token_decimals} {self.deposit_token_name} to vault')
            return receipt
        elif theusdt_theusdc == 'THEUSDC':
            if self.t0_deposit1:
                func = self.vault_contract1.functions.deposit(amount_with_decimals, 0, Web3.to_checksum_address(self.MY_ADDRESS)) 
            else:
                func = self.vault_contract1.functions.deposit(0, amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
            receipt = self._build_sign_send(func)
            logger.info(f'deposit {amount_with_decimals / 10 ** self.deposit_token_decimals1} {self.deposit_token_name1} to vault')
            return receipt

    def _withdraw(self, lp_amount_with_decimals, theusdt_theusdc):
        if theusdt_theusdc == 'THEUSDT':
            func = self.vault_contract.functions.withdraw(lp_amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
            receipt = self._build_sign_send(func)
            logger.info(F'withdraw {lp_amount_with_decimals / 10 ** self.lp_token_decimals:.2f} LP tokens from vault')
            return receipt
        elif theusdt_theusdc == 'THEUSDC':
            func = self.vault_contract1.functions.withdraw(lp_amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
            receipt = self._build_sign_send(func)
            logger.info(F'withdraw {lp_amount_with_decimals / 10 ** self.lp_token_decimals1:.2f} LP tokens from vault')
            return receipt
 
    def trade(self, deposit_token_amount, theusdt_theusdc, with_decimal=False): 
        lp_contract = self.lp_contract if theusdt_theusdc == 'THEUSDT' else self.lp_contract1
        deposit_token_decimals = self.deposit_token_decimals if theusdt_theusdc == 'THEUSDT' else self.deposit_token_decimals1
        deposit_token_adress = self.deposit_token_adress if theusdt_theusdc == 'THEUSDT' else self.deposit_token_adress1
        # deposit_token_decimals = self.deposit_token_decimals if theusdt_theusdc == 'THEUSDT' else self.deposit_token_decimals1
        # deposit_token_decimals = self.deposit_token_decimals if theusdt_theusdc == 'THEUSDT' else self.deposit_token_decimals1
        # deposit_token_amount - NO DECIMAL
        if with_decimal:
            deposit_token_amount_with_decimals = deposit_token_amount
        else:
            precision = 4
            deposit_token_amount_with_decimals = int(deposit_token_amount * 10**precision) * 10**(deposit_token_decimals-precision) # decimals should be dynamic
        deposit_receipt = self._deposit(deposit_token_amount_with_decimals, theusdt_theusdc)
        time.sleep(4)
        
        lp_balance_with_decimals = lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        if lp_balance_with_decimals <= 0:
            logger.warning("LP balance is zero after deposit. Let's wait a bit more.")
            for i in range(5):
                lp_balance_with_decimals = lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
                logger.warning(f"{i} iteration. LP balance {lp_balance_with_decimals:.4f}")
                if lp_balance_with_decimals > 0:
                    break
                time.sleep(2)

        balance_deposit_before = self.get_balance('deposit', theusdt_theusdc)  # decimals included
        balance_paired_before  = self.get_balance('paired', theusdt_theusdc)
        withdraw_receipt = self._withdraw(lp_balance_with_decimals, theusdt_theusdc)
         ######## theusdt_theusdc
        tokens_get = self.fetch_output(withdraw_receipt)
        deposit_amnt_returned_with_decimals = tokens_get.get(deposit_token_adress, 0)
        paired_amnt_returned_with_decimals  = tokens_get.get(self.paired_token_adress, 0)
        if deposit_amnt_returned_with_decimals == 0 and paired_amnt_returned_with_decimals == 0:
            logger.warning("Withdraw returned zero by events. Waiting for real balance update...")
            for i in range(5):
                balance_deposit_after = self.get_balance('deposit', theusdt_theusdc)
                balance_paired_after  = self.get_balance('paired', theusdt_theusdc)

                delta_d = balance_deposit_after - balance_deposit_before
                delta_p = balance_paired_after - balance_paired_before

                logger.warning(
                    f"{i} iteration. Δdeposit={delta_d:.4f} Δpaired={delta_p:.4f}"
                )
                if delta_d > 0 or delta_p > 0:
                    deposit_returned = max(delta_d, 0)
                    paired_returned  = max(delta_p, 0)
                    break
                time.sleep(2)

        realized_price = ((deposit_token_amount_with_decimals - deposit_amnt_returned_with_decimals) / 10**deposit_token_decimals) / (paired_amnt_returned_with_decimals / 10**self.paired_token_decimals)
        price = self.get_price(theusdt_theusdc)
        paired_returned_in_deposit = paired_amnt_returned_with_decimals/10**self.paired_token_decimals * price
        paired_returned_pct = paired_returned_in_deposit / (deposit_amnt_returned_with_decimals/10**deposit_token_decimals + paired_returned_in_deposit) * 100
        logger.debug(f'realized_price {realized_price:.4f} (true:{price:.4f}) в {self.paired_token_name} вернулось {paired_returned_pct:.2f} %')
        return (deposit_amnt_returned_with_decimals, paired_amnt_returned_with_decimals, realized_price, deposit_receipt, withdraw_receipt)
    
    def get_price(self, theusdt_theusdc): # NOT GENERAL
        if theusdt_theusdc == 'THEUSDT':
            sqrtPrice = self.pool_contract.functions.globalState().call()[0]
            if self.t0_deposit:
                price = 1 / (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals)
            else:
                price = (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals)
            self.last_price = price
        elif theusdt_theusdc == 'THEUSDC':
            sqrtPrice = self.pool_contract1.functions.globalState().call()[0]
            if self.t0_deposit1:
                price = 1 / (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals1)
            else:
                price = (sqrtPrice/2**96)**2 * 10 ** (self.paired_token_decimals - self.deposit_token_decimals1)
            self.last_price1 = price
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
        except Exception:
            gas_est = 300_000

        tx["gas"] = int(gas_est * 1.05)

        signed = self.w3.eth.account.sign_transaction(tx, self.PRIVATE_KEY)

        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        logger.info(f"TX sent: {tx_hash.hex()}")

        receipt = self.wait_for_inclusion(tx_hash)

        if receipt.status != 1:
            raise RuntimeError(f"TX reverted: {tx_hash.hex()}")

        logger.info(
            f"TX included: {tx_hash.hex()} | block={receipt.blockNumber}"
        )

        return receipt


    def deposit_to_binance(self, deposit_or_paired, theusdt_theusdc):
        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть deposit или paired")
        token_name = self.paired_token_name if deposit_or_paired == 'paired' else self.deposit_token_name
        token_decimals = self.paired_token_decimals if deposit_or_paired == 'paired' else self.deposit_token_decimals


        token_balance_with_decimals = self.get_balance(deposit_or_paired, theusdt_theusdc)
        token_balance = token_balance_with_decimals / 10 ** token_decimals
        token_balance_in_deposit = token_balance if deposit_or_paired == 'deposit' else token_balance * self.last_price # лучше сделать in STABLE!
        if token_balance_in_deposit > 2:
            if deposit_or_paired == 'paired':
                transfer_func = self.paired_token_contract.functions.transfer(self.DEPOSIT_ADDRESS, token_balance_with_decimals)
            receipt = self._build_sign_send(transfer_func)
            logger.info(f'{token_balance:.4f} {token_name} отправлен на Binance')
        else:
            logger.info(f'Нет токенов. Нечего заводить')

    def get_total_amounts_in_vault(self, theusdt_theusdc):
        if theusdt_theusdc == 'THEUSDT':
            if self.t0_deposit:
                total_deposit_amount, total_paired_amount = self.vault_contract.functions.getTotalAmounts().call()
            else:
                total_paired_amount, total_deposit_amount = self.vault_contract.functions.getTotalAmounts().call()
            return total_deposit_amount / 10 ** self.deposit_token_decimals, total_paired_amount / 10 ** self.paired_token_decimals
        elif theusdt_theusdc == 'THEUSDC':
            if self.t0_deposit1:
                total_deposit_amount, total_paired_amount = self.vault_contract1.functions.getTotalAmounts().call()
            else:
                total_paired_amount, total_deposit_amount = self.vault_contract1.functions.getTotalAmounts().call()
            return total_deposit_amount / 10 ** self.deposit_token_decimals1, total_paired_amount / 10 ** self.paired_token_decimals

    
    def approve_deposit_token(self, theusdt_theusdc, amount=None):  # not tested
        if amount is None:
            amount = 2**256 - 1
        if theusdt_theusdc == 'THEUSDT':
            func = self.deposit_token_contract.functions.approve(
                Web3.to_checksum_address(self.vault_address),
                int(amount)
            )
            receipt = self._build_sign_send(func)
            logger.info(f"Approved {self.deposit_token_name}: {amount/10**self.deposit_token_decimals:.4f} to vault")
            return receipt
        elif theusdt_theusdc == 'THEUSDC':
            func = self.deposit_token_contract1.functions.approve(
                Web3.to_checksum_address(self.vault_address),
                int(amount)
            )
            receipt = self._build_sign_send(func)
            logger.info(f"Approved {self.deposit_token_name1}: {amount/10**self.deposit_token_decimals1:.4f} to vault")
            return receipt


