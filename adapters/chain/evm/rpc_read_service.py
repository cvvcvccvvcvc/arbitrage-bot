"""
Read-only RPC service: balances, prices, and decoded outputs.
"""

import math
import time

from web3 import Web3

from domain.models.vault import VaultPlanningSnapshot
from domain.planners.vault_valuation import average_tick, quote_at_tick


class RpcReadService:
    WRAPPED_NATIVE_SPECIAL_PAIRED = "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"
    VAULT_ORACLE_CONFIG_CACHE_SECONDS = 60.0
    _ORACLE_ABI = [
        {
            "name": "getTimepoints",
            "type": "function",
            "stateMutability": "view",
            "inputs": [{"name": "secondsAgos", "type": "uint32[]"}],
            "outputs": [
                {"name": "tickCumulatives", "type": "int56[]"},
                {"name": "volatilityCumulatives", "type": "uint88[]"},
            ],
        }
    ]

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

    @staticmethod
    def _call_at_block(contract_function, block_number: int):
        return contract_function.call(block_identifier=block_number)

    def _get_vault_oracle_config(
        self,
        block_number: int,
    ) -> tuple[str, int, int, int]:
        now = time.monotonic()
        cached = getattr(self, "_vault_oracle_config_cache", None)
        if cached is not None and cached[0] > now:
            _, plugin_address, twap_period, aux_twap_period, observed_block = cached
            return plugin_address, twap_period, aux_twap_period, observed_block

        plugin_address = self._call_at_block(
            self.pool_contract.functions.plugin(),
            block_number,
        )
        twap_period = int(
            self._call_at_block(
                self.vault_contract.functions.twapPeriod(),
                block_number,
            )
        )
        aux_twap_period = int(
            self._call_at_block(
                self.vault_contract.functions.auxTwapPeriod(),
                block_number,
            )
        )
        if twap_period <= 0 or aux_twap_period < 0:
            raise ValueError("Invalid ICHI Vault TWAP periods")
        self._vault_oracle_config_cache = (
            now + self.VAULT_ORACLE_CONFIG_CACHE_SECONDS,
            plugin_address,
            twap_period,
            aux_twap_period,
            block_number,
        )
        return plugin_address, twap_period, aux_twap_period, block_number

    def get_vault_planning_snapshot(self) -> VaultPlanningSnapshot:
        """Read SUSDC inventory and the ICHI valuation oracle at one block."""
        if bool(self.t0_deposit):
            raise ValueError(
                "Vault planning snapshot supports only the validated token1 deposit"
            )
        block_number = int(self.w3.eth.block_number)
        raw_paired, raw_deposit = self._call_at_block(
            self.vault_contract.functions.getTotalAmounts(),
            block_number,
        )
        pool_state = self._call_at_block(
            self.pool_contract.functions.globalState(),
            block_number,
        )
        sqrt_price = int(pool_state[0])
        current_tick = int(pool_state[1])
        plugin_address, twap_period, aux_twap_period, config_block = (
            self._get_vault_oracle_config(block_number)
        )

        seconds_agos = [twap_period]
        if aux_twap_period > 0:
            seconds_agos.append(aux_twap_period)
        seconds_agos.append(0)
        oracle = self.w3.eth.contract(
            address=Web3.to_checksum_address(plugin_address),
            abi=self._ORACLE_ABI,
        )
        tick_cumulatives, _ = self._call_at_block(
            oracle.functions.getTimepoints(seconds_agos),
            block_number,
        )
        if len(tick_cumulatives) != len(seconds_agos):
            raise ValueError("Invalid Algebra oracle timepoint response")
        current_cumulative = int(tick_cumulatives[-1])
        twap_tick = average_tick(
            current_cumulative - int(tick_cumulatives[0]),
            twap_period,
        )
        aux_twap_tick = (
            average_tick(
                current_cumulative - int(tick_cumulatives[1]),
                aux_twap_period,
            )
            if aux_twap_period > 0
            else twap_tick
        )

        base_amount = 10**self.paired_token_decimals
        quote_kwargs = {
            "base_amount": base_amount,
            "base_token_address": self.paired_token_adress,
            "quote_token_address": self.deposit_token_adress,
        }
        spot_tick_price = quote_at_tick(tick=current_tick, **quote_kwargs)
        twap_price = quote_at_tick(tick=twap_tick, **quote_kwargs)
        aux_twap_price = quote_at_tick(tick=aux_twap_tick, **quote_kwargs)
        price_scale = 10**self.deposit_token_decimals
        spot_tick_price /= price_scale
        twap_price /= price_scale
        aux_twap_price /= price_scale
        valuation_price = max(spot_tick_price, twap_price, aux_twap_price)
        pool_spot_price = (sqrt_price / 2**96) ** 2 * 10 ** (
            self.paired_token_decimals - self.deposit_token_decimals
        )
        values = (
            pool_spot_price,
            spot_tick_price,
            twap_price,
            aux_twap_price,
            valuation_price,
        )
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError("Invalid ICHI Vault valuation price")

        return VaultPlanningSnapshot(
            block_number=block_number,
            oracle_config_block=config_block,
            vault_deposit_amount=int(raw_deposit) / price_scale,
            vault_paired_amount=int(raw_paired) / 10**self.paired_token_decimals,
            pool_spot_price=pool_spot_price,
            spot_tick_price=spot_tick_price,
            twap_price=twap_price,
            aux_twap_price=aux_twap_price,
            valuation_price=valuation_price,
            twap_period=twap_period,
            aux_twap_period=aux_twap_period,
            captured_at_monotonic=time.monotonic(),
        )
