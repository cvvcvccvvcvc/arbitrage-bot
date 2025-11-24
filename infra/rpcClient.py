# infra/bsc_client.py
from web3 import Web3
from dotenv import load_dotenv
import os
import json
from loguru import logger
import time

class rpcClient:
    def __init__(self, monitor_path, MY_ADDRESS): # not tested
        self.MY_ADDRESS = Web3.to_checksum_address(MY_ADDRESS)

        load_dotenv()
        self.PRIVATE_KEY = os.getenv("PRIVATE_KEY")
        self.DEPOSIT_ADDRESS = Web3.to_checksum_address(os.getenv("DEPOSIT_ADDRESS"))
        
        logger.info(f'Подключаюсь к BSC RPC')
        RPC_URL = os.getenv("BSC_RPC")
        self.w3 = Web3(Web3.HTTPProvider(RPC_URL))
        assert self.w3.is_connected(), "Не удалось подключиться к BSC RPC"

        with open(monitor_path, "r") as f:
            monitoringDict = json.load(f)
        self.pool_id = monitoringDict['pool_id']
        self.vault_address = monitoringDict['vault_address']
        self.paired_token_adress = monitoringDict['paired_token_adress']
        self.deposit_token_adress = monitoringDict['deposit_token_adress']
        self.gas_token_adress = monitoringDict['gas_token_adress']
        self.pool_abi_path = monitoringDict['pool_abi_path']
        self.vault_abi_path = monitoringDict['vault_abi_path']
        self.erc_20_abi_path = monitoringDict['token_abi_path']
        self.deposit_token_name = monitoringDict['deposit_token_name']
        self.paired_token_name = monitoringDict['paired_token_name']
        self.CHAIN_ID = monitoringDict['CHAIN_ID']

        logger.info("Loading  ABIs...")
        with open(self.vault_abi_path, "r") as f:
            contract_abi = json.load(f)
        self.vault_contract = self.w3.eth.contract(address=self.vault_address, abi=contract_abi)
        
        with open(self.erc_20_abi_path, "r") as f:
            erc_20_abi = json.load(f)
        self.lp_contract = self.w3.eth.contract(address=self.vault_address, abi=erc_20_abi)
        self.deposit_token_contract = self.w3.eth.contract(address=self.deposit_token_adress, abi=erc_20_abi)
        self.paired_token_contract = self.w3.eth.contract(address=self.paired_token_adress, abi=erc_20_abi)
        self.gas_contract = self.w3.eth.contract(address=self.gas_token_adress, abi=erc_20_abi)

        with open(self.pool_abi_path, "r") as f:
            pool_abi = json.load(f)
        self.pool_contract = self.w3.eth.contract(address=self.pool_id, abi=pool_abi)

        self.paired_last = self.get_balance('paired') / 10 ** 18
        logger.info("ABIs загружены")

        self.need_gas = False

    def get_balance(self, deposit_or_paired): # not tested
        if deposit_or_paired == "deposit":
            balance = self.deposit_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "paired":
            balance = self.paired_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
            self.paired_last = balance / 10 ** 18
        elif deposit_or_paired == "lp":
            balance = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == 'gas':
            if self.CHAIN_ID == 56:
                balance = self.gas_contract.functions.balanceOf(self.MY_ADDRESS).call()
        else:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired' или 'lp' или 'gas'")
        return balance
    
    def _deposit(self, amount_with_decimals): # not tested
        func = self.vault_contract.functions.deposit(amount_with_decimals, 0, Web3.to_checksum_address(self.MY_ADDRESS)) # test with 0
        receipt = self._build_sign_send(func)
        logger.info(f'deposit {amount_with_decimals / 10 ** 18} {self.deposit_token_name} to vault')
        return receipt

    def _withdraw(self, lp_amount_with_decimals): # not tested
        func = self.vault_contract.functions.withdraw(lp_amount_with_decimals, Web3.to_checksum_address(self.MY_ADDRESS))
        receipt = self._build_sign_send(func)
        logger.info(F'withdraw {lp_amount_with_decimals / 10**18:.2f} LP tokens from vault')
        return receipt
    
    def trade(self, deposit_token_amount, with_decimal=False): # not tested
        # deposit_token_amount - NO DECIMAL
        if with_decimal:
            deposit_token_amount_with_decimals = deposit_token_amount
        else:
            precision = 4
            deposit_token_amount_with_decimals = int(deposit_token_amount * 10**precision) * 10**(18-precision) # decimals should be dynamic
        deposit_receipt = self._deposit(deposit_token_amount_with_decimals)
        time.sleep(4)
        
        lp_balance_with_decimals = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        withdraw_receipt = self._withdraw(lp_balance_with_decimals)
        
        tokens_get = self.fetch_output(withdraw_receipt)

        deposit_amnt_returned_with_decimals = tokens_get.get(self.deposit_token_adress, 0)
        paired_amnt_returned_with_decimals  = tokens_get.get(self.paired_token_adress, 0)

        realized_price = (deposit_token_amount_with_decimals - deposit_amnt_returned_with_decimals) / paired_amnt_returned_with_decimals
        price = self.get_price()
        paired_returned_in_deposit = paired_amnt_returned_with_decimals/10**18 * price
        paired_returned_pct = paired_returned_in_deposit / (deposit_amnt_returned_with_decimals/10**18 + paired_returned_in_deposit) * 100
        logger.debug(f'realized_price {realized_price:.4f} (true:{price:.4f}) в {self.paired_token_name} вернулось {paired_returned_pct:.2f} %')
        return (deposit_amnt_returned_with_decimals, paired_amnt_returned_with_decimals, realized_price, deposit_receipt, withdraw_receipt)
    
    def get_price(self): # not tested
        sqrtPrice = self.pool_contract.functions.globalState().call()[0] # sqrtPriceX96
        price = 1 / (sqrtPrice/2**96)**2
        return price

    def fetch_output(self, receipt): # not tested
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
     
    def _build_sign_send(self, func_tx): # not tested
        tx_dict = {
            "from": self.MY_ADDRESS,
            "nonce": self.w3.eth.get_transaction_count(self.MY_ADDRESS),
            "value": 0,
            "chainId": self.CHAIN_ID,
            "gasPrice": self.w3.eth.generate_gas_price() or self.w3.eth.gas_price
        }
        try:
            tx = func_tx.build_transaction(tx_dict)
            gas_est = self.w3.eth.estimate_gas(tx)
        except:
            time.sleep(5)
            try:
                tx = func_tx.build_transaction(tx_dict)
                gas_est = self.w3.eth.estimate_gas(tx)
            except Exception as e:
                gas_est = 300_000
                logger.error("Gas estimation error:")
                logger.error(f'{e.args}')
                logger.error(f'{self.w3.eth.call(tx, "latest")}')
            
                # if "gas required exceeds allowance" in str(e):
                #     logger.warning(f'Кажется, нужен газ. Запрашиваю')
                #     self.need_gas = True

        tx["gas"] = int(gas_est * 1.05)
        signed = self.w3.eth.account.sign_transaction(tx, self.PRIVATE_KEY)
        try:
            tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        except Exception as e:
            logger.warning(f'Ошибка в отправке транзакции. {e}')
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=600)
        return receipt

    def deposit_to_binance(self, deposit_or_paired): # not tested
        if deposit_or_paired not in ["deposit", "paired"]:
            raise ValueError("deposit_or_paired должен быть deposit или paired")
        token_name = self.paired_token_name if deposit_or_paired == 'paired' else self.deposit_token_name

        token_balance_with_decimals = self.get_balance(deposit_or_paired)
        token_balance = token_balance_with_decimals / 10 ** 18
        transfer_func = self.paired_token_contract.functions.transfer(self.DEPOSIT_ADDRESS, token_balance_with_decimals)
        receipt = self._build_sign_send(transfer_func)
        logger.info(f'{token_balance:.4f} {token_name} отправлен на Binance')
    
    def get_total_amounts_in_vault(self):
        total_deposit_amount, total_paired_amount = self.vault_contract.functions.getTotalAmounts().call()
        return total_deposit_amount, total_paired_amount
    
    def approve_deposit_token(self, amount=None):  # not tested
        if amount is None:
            amount = 2**256 - 1

        func = self.deposit_token_contract.functions.approve(
            Web3.to_checksum_address(self.vault_address),
            int(amount)
        )

        receipt = self._build_sign_send(func)
        logger.info(f"Approved {self.deposit_token_name}: {amount/1e18:.4f} to vault")
        return receipt
