from scripts.capital_manager import calculate_capital_targets


def test_calculate_capital_targets_skips_avnt_when_provisional_target_is_too_small():
    targets = calculate_capital_targets(
        total_capital=4000,
        symbols=["THEUSDT", "AVNTUSDC"],
        deposit_ratios={"THEUSDT": 0.5, "AVNTUSDC": 0.7},
    )

    assert targets["AVNTUSDC"] == 0
    assert targets["THEUSDT"] == 4000.0


def test_calculate_capital_targets_skips_avnt_when_deposit_ratio_is_too_high():
    targets = calculate_capital_targets(
        total_capital=6000,
        symbols=["THEUSDT", "AVNTUSDC"],
        deposit_ratios={"THEUSDT": 0.94, "AVNTUSDC": 0.85},
    )

    assert targets["AVNTUSDC"] == 0
    assert targets["THEUSDT"] == 6000.0


def test_calculate_capital_targets_keeps_avnt_when_it_clears_both_gates():
    targets = calculate_capital_targets(
        total_capital=5000,
        symbols=["THEUSDT", "AVNTUSDC"],
        deposit_ratios={"THEUSDT": 0.94, "AVNTUSDC": 0.5},
    )

    assert targets["AVNTUSDC"] > 3000
    assert targets["AVNTUSDC"] == 4345.95
    assert targets["THEUSDT"] == 654.05
