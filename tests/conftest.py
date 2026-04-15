import hashlib
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _install_web3_stub():
    if "web3" in sys.modules:
        return

    web3_mod = types.ModuleType("web3")

    class Web3:
        def __init__(self, provider=None):
            self.provider = provider
            self.eth = types.SimpleNamespace()

        @staticmethod
        def HTTPProvider(url):
            return url

        @staticmethod
        def to_checksum_address(address):
            return address

        @staticmethod
        def keccak(value=None, text=None):
            payload = value if value is not None else (text or "").encode()
            return hashlib.sha256(payload).digest()

        def is_connected(self):
            return True

    web3_mod.Web3 = Web3
    sys.modules["web3"] = web3_mod


def _install_eth_abi_stub():
    if "eth_abi" in sys.modules:
        return

    eth_abi_mod = types.ModuleType("eth_abi")
    eth_abi_mod.encode = lambda types_, values: repr((types_, values)).encode()
    sys.modules["eth_abi"] = eth_abi_mod


def _install_binance_stub():
    if "binance" in sys.modules:
        return

    binance_mod = types.ModuleType("binance")
    client_mod = types.ModuleType("binance.client")

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def get_trade_fee(self, symbol):
            return [{"takerCommission": "0.001"}]

        def get_symbol_ticker(self, symbol):
            return {"price": "1"}

        def get_asset_balance(self, asset):
            return {"free": "0"}

        def futures_position_information(self):
            return []

        def get_symbol_info(self, symbol):
            return {
                "baseAsset": "THE",
                "quoteAsset": "USDT",
                "quoteAssetPrecision": 8,
                "filters": [
                    {
                        "filterType": "LOT_SIZE",
                        "stepSize": "0.0001",
                        "minQty": "0.0001",
                        "maxQty": "1000000",
                    },
                    {
                        "filterType": "NOTIONAL",
                        "minNotional": "5",
                        "maxNotional": "1000000",
                    },
                ],
            }

        def create_order(self, **kwargs):
            return {
                "origQty": str(kwargs.get("quantity", kwargs.get("quoteOrderQty", 0))),
                "cummulativeQuoteQty": str(kwargs.get("quoteOrderQty", kwargs.get("quantity", 0))),
            }

        def withdraw(self, **kwargs):
            return {"id": "withdraw"}

    class ThreadedWebsocketManager:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return None

        def start_symbol_ticker_socket(self, *args, **kwargs):
            return "socket"

        def stop(self):
            return None

    client_mod.Client = Client
    binance_mod.client = client_mod
    binance_mod.Client = Client
    binance_mod.ThreadedWebsocketManager = ThreadedWebsocketManager

    sys.modules["binance"] = binance_mod
    sys.modules["binance.client"] = client_mod


def _install_dotenv_stub():
    if "dotenv" in sys.modules:
        return

    dotenv_mod = types.ModuleType("dotenv")
    dotenv_mod.load_dotenv = lambda *args, **kwargs: None
    sys.modules["dotenv"] = dotenv_mod


_install_web3_stub()
_install_eth_abi_stub()
_install_binance_stub()
_install_dotenv_stub()
