from types import SimpleNamespace

from app.services.pre_trade_orchestrator import PreTradeOrchestrator


def _build_orchestrator(
    *,
    state_ref,
    vol_skip=False,
    reset_result="ok",
    deposit_ratio=0.5,
    ensure_wallet=False,
    recover=False,
):
    sleeps = []

    def _set_state(v):
        state_ref.value = v

    orchestrator = PreTradeOrchestrator(
        get_balance_state_fn=lambda: state_ref.value,
        set_balance_state_fn=_set_state,
        run_volatility_gate_fn=lambda: vol_skip,
        reset_state_fn=lambda: reset_result,
        get_current_deposit_ratio_fn=lambda: deposit_ratio,
        sleep_fn=lambda sec: sleeps.append(sec),
        ensure_wallet_deposit_minimum_fn=lambda: ensure_wallet,
        try_recover_unhealthy_balance_state_fn=lambda: recover,
        deposit_ratio_threshold=0.8,
        deposit_ratio_sleep_sec=3600,
    )
    return orchestrator, sleeps


def test_orchestrator_stops_when_volatility_gate_requests_skip():
    state = SimpleNamespace(value="ok")
    orchestrator, sleeps = _build_orchestrator(
        state_ref=state,
        vol_skip=True,
    )

    result = orchestrator.run()

    assert result.should_stop is True
    assert result.balance_state == "ok"
    assert sleeps == []


def test_orchestrator_recovers_changed_state_before_volatility_skip():
    state = SimpleNamespace(value="changed")
    orchestrator, _ = _build_orchestrator(
        state_ref=state,
        vol_skip=True,
        reset_result="ok",
    )

    result = orchestrator.run()

    assert result.should_stop is True
    assert result.balance_state == "ok"
    assert state.value == "ok"


def test_orchestrator_resets_when_state_is_changed():
    state = SimpleNamespace(value="changed")
    orchestrator, _ = _build_orchestrator(
        state_ref=state,
        reset_result="ok",
    )

    result = orchestrator.run()

    assert result.should_stop is False
    assert result.balance_state == "ok"
    assert state.value == "ok"


def test_orchestrator_stops_before_new_trade_when_reset_is_incomplete():
    state = SimpleNamespace(value="changed")
    orchestrator, sleeps = _build_orchestrator(
        state_ref=state,
        reset_result="changed",
    )

    result = orchestrator.run()

    assert result.should_stop is True
    assert result.balance_state == "changed"
    assert state.value == "changed"
    assert sleeps == []


def test_orchestrator_sleeps_and_stops_when_deposit_ratio_is_high():
    state = SimpleNamespace(value="ok")
    orchestrator, sleeps = _build_orchestrator(
        state_ref=state,
        deposit_ratio=0.95,
    )

    result = orchestrator.run()

    assert result.should_stop is True
    assert sleeps == [3600]


def test_orchestrator_stops_on_wallet_minimum_guard():
    state = SimpleNamespace(value="ok")
    orchestrator, _ = _build_orchestrator(
        state_ref=state,
        ensure_wallet=True,
    )

    result = orchestrator.run()

    assert result.should_stop is True


def test_orchestrator_stops_on_unhealthy_balance_recovery():
    state = SimpleNamespace(value=False)
    orchestrator, _ = _build_orchestrator(
        state_ref=state,
        recover=True,
    )

    result = orchestrator.run()

    assert result.should_stop is True
