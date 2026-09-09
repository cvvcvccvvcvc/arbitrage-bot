"""
RPC simulation service for deposit->withdraw dry-runs via eth_call state overrides.
"""

import time

from eth_abi import encode as abi_encode
from loguru import logger
from web3 import Web3


class RpcSimulationService:
    def __init__(
        self,
        *,
        rpc,
        slot_scan_max=200,
        time_fn=time.time,
    ):
        self.rpc = rpc
        self.slot_scan_max = slot_scan_max
        self.time_fn = time_fn

        self.supply_slot = None
        self.balance_slot = None
        self.last_slot_discovery_attempt = 0.0
        self.slot_discovery_blocked_by_low_balance = False

    @staticmethod
    def find_total_supply_slot(w3, vault_address, known_supply, max_slot):
        """Brute-force find which slot totalSupply lives at."""
        for slot in range(max_slot):
            value = w3.eth.get_storage_at(vault_address, slot)
            stored = int.from_bytes(value, "big")
            if stored == known_supply and stored > 0:
                return slot
        return None

    @staticmethod
    def compute_balance_storage_key(address, mapping_slot):
        """Compute storage key for _balances[address] given the mapping slot."""
        key = abi_encode(["address", "uint256"], [address, mapping_slot])
        return Web3.keccak(key)

    def discover_vault_slots(self, *, test_deposit_amount_with_decimals: int) -> None:
        """Discover vault storage layout for eth_call simulation."""
        self.last_slot_discovery_attempt = self.time_fn()
        rpc = self.rpc
        balance_slot = None
        shares = None
        supply_slot = None
        supply_slot_hex = None
        supply_hex = None
        shares_hex = None

        try:
            amount_wei = int(test_deposit_amount_with_decimals)
            if amount_wei <= 0:
                raise ValueError(
                    f"test_deposit_amount_with_decimals must be positive, got {amount_wei}"
                )

            get_balance = getattr(rpc, "get_balance", None)
            if callable(get_balance):
                wallet_deposit_with_decimals = int(get_balance("deposit"))
                if wallet_deposit_with_decimals < amount_wei:
                    self.slot_discovery_blocked_by_low_balance = True
                    logger.info(
                        "Vault slot discovery deferred: wallet deposit balance "
                        f"{wallet_deposit_with_decimals} is below test amount {amount_wei}."
                    )
                    return

            self.slot_discovery_blocked_by_low_balance = False
            current_supply = rpc.vault_contract.functions.totalSupply().call()
            supply_slot = self.find_total_supply_slot(
                rpc.w3,
                rpc.vault_address,
                current_supply,
                max_slot=self.slot_scan_max,
            )
            if supply_slot is None:
                logger.warning("Could not find totalSupply storage slot. Simulation disabled.")
                self.supply_slot = None
                self.balance_slot = None
                return

            # Common OZ ERC20 layout: _balances is at (supply_slot - 2)
            balance_slot = supply_slot - 2

            # Verify by running a test simulation
            if rpc.t0_deposit:
                shares = rpc.vault_contract.functions.deposit(
                    amount_wei,
                    0,
                    rpc.MY_ADDRESS,
                ).call({"from": rpc.MY_ADDRESS})
            else:
                shares = rpc.vault_contract.functions.deposit(
                    0,
                    amount_wei,
                    rpc.MY_ADDRESS,
                ).call({"from": rpc.MY_ADDRESS})

            new_supply = current_supply + shares
            balance_key = self.compute_balance_storage_key(rpc.MY_ADDRESS, balance_slot)
            balance_key_hex = "0x" + balance_key.hex()
            shares_hex = "0x" + shares.to_bytes(32, "big").hex()
            supply_slot_hex = "0x" + int(supply_slot).to_bytes(32, "big").hex()
            supply_hex = "0x" + new_supply.to_bytes(32, "big").hex()

            state_override = {
                rpc.vault_address: {
                    "stateDiff": {
                        balance_key_hex: shares_hex,
                        supply_slot_hex: supply_hex,
                    }
                }
            }
            rpc.vault_contract.functions.withdraw(shares, rpc.MY_ADDRESS).call(
                {"from": rpc.MY_ADDRESS},
                state_override=state_override,
            )

            self.supply_slot = supply_slot
            self.balance_slot = balance_slot
            logger.info(f"Vault slots discovered: supply={supply_slot}, balance={balance_slot}")
            return

        except Exception as e:
            logger.warning(f"Vault slot discovery failed: {e}. Trying other balance slots...")

        # Fallback: try all slots
        try:
            if (
                shares is None
                or supply_slot is None
                or supply_slot_hex is None
                or supply_hex is None
                or shares_hex is None
            ):
                logger.warning("Slot discovery fallback lacks prerequisite data. Simulation disabled.")
                self.supply_slot = None
                self.balance_slot = None
                return

            for try_slot in range(self.slot_scan_max):
                if balance_slot is not None and try_slot == balance_slot:
                    continue
                try:
                    balance_key = self.compute_balance_storage_key(rpc.MY_ADDRESS, try_slot)
                    balance_key_hex = "0x" + balance_key.hex()
                    state_override = {
                        rpc.vault_address: {
                            "stateDiff": {
                                balance_key_hex: shares_hex,
                                supply_slot_hex: supply_hex,
                            }
                        }
                    }
                    rpc.vault_contract.functions.withdraw(shares, rpc.MY_ADDRESS).call(
                        {"from": rpc.MY_ADDRESS},
                        state_override=state_override,
                    )
                    self.supply_slot = supply_slot
                    self.balance_slot = try_slot
                    logger.info(
                        f"Vault slots discovered (fallback): supply={supply_slot}, balance={try_slot}"
                    )
                    return
                except Exception:
                    continue

            logger.warning("Could not find working storage layout. Simulation disabled.")
            self.supply_slot = None
            self.balance_slot = None
        except Exception:
            self.supply_slot = None
            self.balance_slot = None

    def simulate_trade(
        self,
        deposit_amount_with_decimals: int,
        *,
        supply_slot: int,
        balance_slot: int,
    ) -> tuple[float, float, float]:
        """
        Simulate deposit->withdraw via eth_call and return realized trade components.

        Returns:
            tuple(realized_price, deposit_returned_h, paired_returned_h)
        """
        if supply_slot is None or balance_slot is None:
            raise RuntimeError("Vault storage slots not discovered. Cannot simulate.")

        rpc = self.rpc
        amount_wei = int(deposit_amount_with_decimals)
        if amount_wei <= 0:
            raise ValueError(f"deposit_amount_with_decimals must be positive, got {amount_wei}")
        deposit_amount = amount_wei / 10**rpc.deposit_token_decimals
        block_identifier = rpc.w3.eth.block_number

        # Step 1: simulate deposit -> shares
        try:
            if rpc.t0_deposit:
                shares = rpc.vault_contract.functions.deposit(
                    amount_wei,
                    0,
                    rpc.MY_ADDRESS,
                ).call({"from": rpc.MY_ADDRESS}, block_identifier=block_identifier)
            else:
                shares = rpc.vault_contract.functions.deposit(
                    0,
                    amount_wei,
                    rpc.MY_ADDRESS,
                ).call({"from": rpc.MY_ADDRESS}, block_identifier=block_identifier)
        except Exception as error:
            raise RuntimeError(f"Vault deposit simulation failed: {error}") from error
        if shares <= 0:
            raise RuntimeError("Simulated vault deposit must mint positive shares")

        # Step 2: simulate withdraw with state overrides
        try:
            current_supply = rpc.vault_contract.functions.totalSupply().call(
                block_identifier=block_identifier
            )
        except Exception as error:
            raise RuntimeError(f"Vault total-supply read failed: {error}") from error
        new_supply = current_supply + shares
        if new_supply <= 0:
            raise RuntimeError("Simulated vault total supply must be positive")

        balance_key = self.compute_balance_storage_key(rpc.MY_ADDRESS, balance_slot)
        balance_key_hex = "0x" + balance_key.hex()
        shares_hex = "0x" + shares.to_bytes(32, "big").hex()
        supply_slot_hex = "0x" + int(supply_slot).to_bytes(32, "big").hex()
        supply_hex = "0x" + new_supply.to_bytes(32, "big").hex()

        state_override = {
            rpc.vault_address: {
                "stateDiff": {
                    balance_key_hex: shares_hex,
                    supply_slot_hex: supply_hex,
                }
            }
        }

        try:
            amount0, amount1 = rpc.vault_contract.functions.withdraw(
                shares,
                rpc.MY_ADDRESS,
            ).call(
                {"from": rpc.MY_ADDRESS},
                block_identifier=block_identifier,
                state_override=state_override,
            )
        except Exception as error:
            raise RuntimeError(f"Vault withdraw simulation failed: {error}") from error

        if rpc.t0_deposit:
            deposit_returned = amount0
            paired_returned = amount1
        else:
            deposit_returned = amount1
            paired_returned = amount0

        # The deposit eth_call is isolated from the withdraw eth_call. The share
        # and total-supply overrides reproduce the vault ERC-20 state, while the
        # deposit-token transfer into the vault is still absent. A proportional
        # withdraw returns this exact share of that missing transfer.
        deposit_returned += amount_wei * shares // new_supply

        deposit_returned_h = deposit_returned / 10**rpc.deposit_token_decimals
        paired_returned_h = paired_returned / 10**rpc.paired_token_decimals

        net_cost = deposit_amount - deposit_returned_h
        realized_price = net_cost / paired_returned_h if paired_returned_h > 0 else float("inf")

        return realized_price, deposit_returned_h, paired_returned_h
