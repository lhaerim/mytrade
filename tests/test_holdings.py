from datetime import date

import pytest

from holdings import BUY, SELL, Trade, compute_holdings, pct, signed_won, summarize, won


def T(d, name, side, qty, price, ticker=None, cat="국내ETF", created=""):
    return Trade(date.fromisoformat(d), name, ticker or name, side, qty, price, cat, "", created)


def test_buy_adds_and_weighted_average():
    hs = compute_holdings([T("2026-09-01", "A", BUY, 5, 100), T("2026-10-01", "A", BUY, 15, 200)])
    assert len(hs) == 1
    assert hs[0].qty == 20
    assert hs[0].avg_price == pytest.approx((5 * 100 + 15 * 200) / 20)


def test_new_ticker_adds_row():
    hs = compute_holdings([T("2026-09-01", "A", BUY, 1, 10), T("2026-09-01", "B", BUY, 2, 20)])
    assert sorted(h.key for h in hs) == ["A", "B"]


def test_sell_reduces_qty_and_keeps_avg():
    hs = compute_holdings([T("2026-09-01", "A", BUY, 10, 100), T("2026-09-02", "A", BUY, 10, 200),
                           T("2026-09-03", "A", SELL, 5, 999)])
    assert hs[0].qty == 15
    assert hs[0].avg_price == pytest.approx(150)


def test_sell_to_zero_removes_row():
    hs = compute_holdings([T("2026-09-01", "A", BUY, 3, 100), T("2026-09-02", "A", SELL, 3, 120)])
    assert hs == []


def test_trades_are_applied_in_date_order():
    # 입력 순서와 관계없이 날짜순 적용: 매도가 매수보다 늦으므로 정상 처리
    hs = compute_holdings([T("2026-09-05", "A", SELL, 2, 120), T("2026-09-01", "A", BUY, 5, 100)])
    assert hs[0].qty == 3


def test_profit_and_rates():
    hs = compute_holdings([T("2026-09-01", "A", BUY, 10, 100), T("2026-09-01", "B", BUY, 10, 200)])
    hs[0].price, hs[1].price = 110, 180  # A +100, B -200
    a, b = hs
    assert a.value == 1100 and a.profit == 100 and a.profit_rate == pytest.approx(10.0)
    assert b.profit == -200 and b.profit_rate == pytest.approx(-10.0)
    s = summarize(hs)
    assert s.total_value == 2900
    assert s.total_profit == -100
    assert s.total_rate == pytest.approx(-100 / 3000 * 100)


def test_half_up_rounding():
    from holdings import round_half_up
    assert won(26912.5) == "26,913원"  # 파이썬 round()라면 26,912원
    assert won(2.5) == "3원" and signed_won(-2.5) == "-3원"
    assert pct(1.005) == "+1.01%"
    assert round_half_up(0.0158725, 6) == 0.015873


def test_formats():
    assert won(1234567.4) == "1,234,567원"
    assert signed_won(4980000) == "+4,980,000원"
    assert signed_won(-12) == "-12원"
    assert pct(10.4812) == "+10.48%"
    assert pct(-6.26) == "-6.26%"


def test_main_strips_pasted_token_whitespace(monkeypatch):
    import sync_trading_log as S
    seen = {}

    class N:
        def __init__(self, token):
            seen["token"] = token
    monkeypatch.setattr(S, "Notion", N)
    monkeypatch.setattr(S, "run", lambda *a, **k: [])
    monkeypatch.setattr("sys.argv", ["x"])
    monkeypatch.setenv("NOTION_TOKEN", "ntn_abc \n")
    monkeypatch.delenv("GH_CHART_TOKEN", raising=False)
    assert S.main() == 0 and seen["token"] == "ntn_abc"
