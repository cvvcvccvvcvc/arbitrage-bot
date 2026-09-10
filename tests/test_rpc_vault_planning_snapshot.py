from types import SimpleNamespace

import pytest

from adapters.chain.evm.rpc_read_service import RpcReadService


class _Call:
    def __init__(self, value, observed_blocks):
        self.value = value
        self.observed_blocks = observed_blocks

    def call(self, *, block_identifier):
        self.observed_blocks.append(block_identifier)
        return self.value


def test_vault_planning_snapshot_pins_inventory_and_oracles_to_one_block():
    blocks = []
    plugin_address = "0x20430c07dfef00391b72f00ae865d3aa31f723d1"
    seconds_seen = []
    vault_calls = SimpleNamespace(
        getTotalAmounts=lambda: _Call(
            (22842396167223677382733, 12298585401),
            blocks,
        ),
        twapPeriod=lambda: _Call(1200, blocks),
        auxTwapPeriod=lambda: _Call(60, blocks),
    )
    pool_calls = SimpleNamespace(
        globalState=lambda: _Call(
            (13725254296056723297666, -311388, 2000, 197, 170, True),
            blocks,
        ),
        plugin=lambda: _Call(plugin_address, blocks),
    )

    def _get_timepoints(seconds_agos):
        seconds_seen.append(seconds_agos)
        return _Call(
            ([373680000, 18678000, 0], [0, 0, 0]),
            blocks,
        )

    oracle = SimpleNamespace(
        functions=SimpleNamespace(getTimepoints=_get_timepoints)
    )
    eth = SimpleNamespace(
        block_number=78942478,
        contract=lambda **_kwargs: oracle,
    )
    service = RpcReadService()
    service.w3 = SimpleNamespace(eth=eth)
    service.vault_contract = SimpleNamespace(functions=vault_calls)
    service.pool_contract = SimpleNamespace(functions=pool_calls)
    service.t0_deposit = False
    service.deposit_token_decimals = 6
    service.paired_token_decimals = 18
    service.deposit_token_adress = (
        "0x29219dd400f2Bf60E5a23d13Be72B486D4038894"
    )
    service.paired_token_adress = (
        "0x039e2fB66102314Ce7b64Ce5Ce3E5183bc94aD38"
    )

    snapshot = service.get_vault_planning_snapshot()

    assert blocks and set(blocks) == {78942478}
    assert seconds_seen == [[1200, 60, 0]]
    assert snapshot.block_number == 78942478
    assert snapshot.oracle_config_block == 78942478
    assert snapshot.vault_deposit_amount == pytest.approx(12298.585401)
    assert snapshot.vault_paired_amount == pytest.approx(22842.396167223676)
    assert snapshot.pool_spot_price == pytest.approx(0.03001108050064427)
    assert snapshot.spot_tick_price == pytest.approx(0.030010)
    assert snapshot.twap_price == pytest.approx(0.029974)
    assert snapshot.aux_twap_price == pytest.approx(0.030275)
    assert snapshot.valuation_price == pytest.approx(0.030275)
