# infra/bsc_client.py
from web3 import Web3
from dotenv import load_dotenv
import os
import json
from loguru import logger

from adapters.chain.evm.rpc_action_service import RpcActionService
from adapters.chain.evm.http_provider import build_rpc_http_provider
from adapters.chain.evm.rpc_read_service import RpcReadService


class rpcClient(RpcReadService, RpcActionService):
    def __init__(self, config, action_guard=None):
        self.action_guard = action_guard
        self.MY_ADDRESS = Web3.to_checksum_address(config.MY_ADDRESS)

        load_dotenv()
        if config.SECOND_ADDRESS:
            self.SECOND_ADDRESS = Web3.to_checksum_address(config.SECOND_ADDRESS)
        self.PRIVATE_KEY = os.getenv("PRIVATE_KEY")
        self.DEPOSIT_ADDRESS = Web3.to_checksum_address(config.DEPOSIT_ADDRESS)

        logger.info(f"Подключаюсь к {config.network} RPC")
        provider = build_rpc_http_provider(
            network=config.network,
            expected_chain_id=config.CHAIN_ID,
        )
        self.w3 = Web3(provider)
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
        self.wrapped_native_deposit = bool(getattr(config, "wrapped_native_deposit", False))
        self.native_gas_reserve = float(getattr(config, "native_gas_reserve", 0.0))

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
            with open("abis/0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38.json", "r") as f:
                ws_abi = json.load(f)
            self.paired_token_contract = self.w3.eth.contract(address=self.paired_token_adress, abi=ws_abi)
        self.gas_contract = self.w3.eth.contract(address=self.gas_token_adress, abi=erc_20_abi)

        self.deposit_token_decimals = self.deposit_token_contract.functions.decimals().call()
        self.paired_token_decimals = self.paired_token_contract.functions.decimals().call()
        self.lp_token_decimals = self.lp_contract.functions.decimals().call()

        with open(self.pool_abi_path, "r") as f:
            pool_abi = json.load(f)
        self.pool_contract = self.w3.eth.contract(address=self.pool_id, abi=pool_abi)

        self.paired_last = self.get_balance("paired") / 10**self.paired_token_decimals
        logger.info("ABIs загружены")

        self.t0_deposit = self.vault_contract.functions.allowToken0().call()

        self.last_price = self.get_price()
        self.tx_sender = self._create_tx_sender()
