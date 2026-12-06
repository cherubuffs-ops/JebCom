"""Price table and spend ledger."""
import pytest

from jebcom.prices import DEFAULT_PRICE_TABLE, SpendLedger, merge_prices, rates_for


def test_cheap_presets_have_the_december_2026_rates():
    assert DEFAULT_PRICE_TABLE["deepseek-flash"] == (0.30, 1.20)
    assert DEFAULT_PRICE_TABLE["gemini-3.5-flash-lite"] == (0.30, 2.50)
    assert DEFAULT_PRICE_TABLE["gpt-6-luna"] == (0.10, 0.50)


def test_exact_match_and_longest_key_wins():
    assert rates_for("gpt-4o", DEFAULT_PRICE_TABLE) == (2.50, 10.00)
    assert rates_for("gpt-4o-mini", DEFAULT_PRICE_TABLE) == (0.15, 0.60)          # not stolen by "gpt-4o"
    assert rates_for("gpt-4o-mini-2026-01-01", DEFAULT_PRICE_TABLE) == (0.15, 0.60)
    assert rates_for("gpt-4o-2026-01-01", DEFAULT_PRICE_TABLE) == (2.50, 10.00)
    assert rates_for("kimi-k3.1-pro", DEFAULT_PRICE_TABLE) == (2.00, 10.00)       # not stolen by "kimi-k3"
    assert rates_for("  DeepSeek-Flash ", DEFAULT_PRICE_TABLE) == (0.30, 1.20)    # case and spaces


def test_unknown_or_empty_model_is_never_free():
    assert rates_for("some-new-model", DEFAULT_PRICE_TABLE) is None
    assert rates_for("", DEFAULT_PRICE_TABLE) is None
    assert rates_for(None, DEFAULT_PRICE_TABLE) is None


def test_user_rows_win_and_bad_rows_are_ignored():
    table = merge_prices({"deepseek-flash": [0.5, 2.0], "my-model": [1, 2], "bad": ["x", 1], "neg": [-1, 1]})
    assert table["deepseek-flash"] == (0.5, 2.0)
    assert table["my-model"] == (1.0, 2.0)
    assert "bad" not in table and "neg" not in table
    assert table["gpt-6-luna"] == (0.10, 0.50)             # untouched defaults stay
    assert rates_for("my-model", table) == (1.0, 2.0)
    assert merge_prices(None) == DEFAULT_PRICE_TABLE


def test_ledger_cost_allow_and_cap():
    led = SpendLedger()
    rates = (0.30, 1.20)
    assert led.cost(rates, 1_000_000, 1_000_000) == pytest.approx(1.5)
    assert led.allow(1.00, rates, 2000, 120)
    cost = led.add(rates, 400, 50)
    assert cost == pytest.approx(0.00018) and led.spent == pytest.approx(0.00018)
    assert led.prompt_tokens == 400 and led.completion_tokens == 50
    # the worst case of the next call must fit: set the cap just above what is already spent
    assert not led.allow(0.00018 + 1e-7, rates, 2000, 120)
    assert led.allow(0.01, rates, 2000, 120)
    assert not led.allow(0.0, rates, 2000, 120)            # a $0 cap never calls


def test_ledger_survives_a_restart_and_can_be_reset(tmp_path):
    path = tmp_path / "spend.json"
    led = SpendLedger(path)
    led.add((1.0, 1.0), 1_000_000, 0)
    assert SpendLedger(path).spent == pytest.approx(1.0)    # a restart must not forget the spend
    led.reset()
    assert SpendLedger(path).spent == 0.0


def test_ledger_with_a_damaged_file_starts_at_zero(tmp_path):
    path = tmp_path / "spend.json"
    path.write_text("{not json", encoding="utf-8")
    assert SpendLedger(path).spent == 0.0
