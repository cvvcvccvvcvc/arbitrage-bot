"""
Read-only RPC service: balances, prices, and decoded outputs.
"""

from web3 import Web3


class RpcReadService:
    WRAPPED_NATIVE_SPECIAL_PAIRED = "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"

    def get_balance(self, deposit_or_paired):
        if deposit_or_paired == "deposit":
            balance = self.deposit_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "paired":
            balance = self.paired_token_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "lp":
            balance = self.lp_contract.functions.balanceOf(self.MY_ADDRESS).call()
        elif deposit_or_paired == "gas":
            balance = self.gas_contract.functions.balanceOf(self.MY_ADDRESS).call()
        else:
            raise ValueError("deposit_or_paired должен быть 'deposit' или 'paired' или 'lp' или 'gas'")
        return balance

    def refresh_paired_cache(self):
        paired_balance = self.get_balance("paired")
        self.paired_last = paired_balance / 10**self.paired_token_decimals

    def get_secondary_paired_balance(self):
        second_address = getattr(self, "SECOND_ADDRESS", None)
        if not second_address:
            return 0
        return self.paired_token_contract.functions.balanceOf(second_address).call()

    def get_native_gas_balance(self):
        return self.w3.eth.get_balance(self.MY_ADDRESS)

    def is_wrapped_native_paired_token(self) -> bool:
        paired_address = str(getattr(self, "paired_token_adress", "")).lower()
        return paired_address == self.WRAPPED_NATIVE_SPECIAL_PAIRED.lower()

    def is_wrapped_native_deposit_token(self) -> bool:
        return bool(getattr(self, "wrapped_native_deposit", False))

    def should_skip_gas_topup(self) -> bool:
        return self.is_wrapped_native_paired_token() or self.is_wrapped_native_deposit_token()

    def get_price(self):  # NOT GENERAL
        sqrtPrice = self.pool_contract.functions.globalState().call()[0]
        # NOT GENERAL!!!
        if self.t0_deposit:
            price = 1 / (sqrtPrice / 2**96) ** 2 * 10 ** (
                self.paired_token_decimals - self.deposit_token_decimals
            )
        else:
            price = (sqrtPrice / 2**96) ** 2 * 10 ** (
                self.paired_token_decimals - self.deposit_token_decimals
            )
        self.last_price = price
        return price

    def fetch_output(self, receipt):
        transfer_topic = Web3.keccak(text="Transfer(address,address,uint256)").hex()
        result = {}
        for log in receipt.logs:
            if log.topics[0].hex() == transfer_topic:
                to_addr = "0x" + log.topics[2].hex()[-40:]
                token_address = log.address
                value = int.from_bytes(log.data, byteorder="big")
                if to_addr.lower() == self.MY_ADDRESS.lower():
                    if token_address not in result:
                        result[token_address] = 0
                    result[token_address] += value
        return result

    def get_total_amounts_in_vault(self):
        if self.t0_deposit:
            total_deposit_amount, total_paired_amount = self.vault_contract.functions.getTotalAmounts().call()
        else:
            total_paired_amount, total_deposit_amount = self.vault_contract.functions.getTotalAmounts().call()
        return (
            total_deposit_amount / 10**self.deposit_token_decimals,
            total_paired_amount / 10**self.paired_token_decimals,
        )
