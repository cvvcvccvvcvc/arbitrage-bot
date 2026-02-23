import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.volatility_gate_orchestrator import (
    VolatilityGateInput,
    VolatilityGateOrchestrator,
)


def test_orchestrator_returns_skip_disabled_gate_without_reading_market():
    sleeps = []
    vol_service = SimpleNamespace(
        compute=lambda *_args: (_ for _ in ()).throw(
            AssertionError("compute should not be called")
        )
    )
    orchestrator = VolatilityGateOrchestrator(
        vol_service=vol_service,
        get_price_fn=lambda: (_ for _ in ()).throw(
            AssertionError("get_price should not be called")
        ),
        sleep_fn=lambda seconds: sleeps.append(seconds),
    )
    gate_input = VolatilityGateInput(
        skip_vol_check=True,
        first_step=True,
        additional_pair=None,
        vol_window_seconds=1200,
        twap_period=300,
        vol_threshold=2.0,
        twap_drawdown_limit=-0.1,
    )

    result = orchestrator.run(gate_input)

    assert result.should_skip is False
    assert result.first_step is False
    assert result.last_vol == 0.0
    assert result.last_twap == 0.0
    assert sleeps == []


def test_orchestrator_sleeps_on_first_step_and_can_skip_on_high_volatility():
    sleeps = []
    orchestrator = VolatilityGateOrchestrator(
        vol_service=SimpleNamespace(compute=lambda *_args: (3.0, 1.0)),
        get_price_fn=lambda: 1.0,
        sleep_fn=lambda seconds: sleeps.append(seconds),
    )
    gate_input = VolatilityGateInput(
        skip_vol_check=False,
        first_step=True,
        additional_pair=None,
        vol_window_seconds=1200,
        twap_period=300,
        vol_threshold=2.0,
        twap_drawdown_limit=-0.1,
    )

    result = orchestrator.run(gate_input)

    assert sleeps == [1700]
    assert result.should_skip is True
    assert result.reason == "high_vol"
    assert result.first_step is False


def test_orchestrator_uses_additional_pair_mode_to_disable_twap_check():
    orchestrator = VolatilityGateOrchestrator(
        vol_service=SimpleNamespace(compute=lambda *_args: (1.0, 100.0)),
        get_price_fn=lambda: 1.0,
        sleep_fn=lambda _seconds: None,
    )
    gate_input = VolatilityGateInput(
        skip_vol_check=False,
        first_step=False,
        additional_pair="ETHUSDC",
        vol_window_seconds=1200,
        twap_period=300,
        vol_threshold=2.0,
        twap_drawdown_limit=-0.1,
    )

    result = orchestrator.run(gate_input)

    assert result.should_skip is False
    assert result.last_twap == 0.0

