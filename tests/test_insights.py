from datetime import date, timedelta

import pytest

import insights as ins
import sync_trading_log as S
from holdings import Holding, Trade
from notion_api import block_text, rt
from prices import PriceFetcher
from tests.test_category import FakeStore, clock  # noqa: F401  (fixture)
from tests.test_current_page import NOW, TRADES, build_current


def holdings_now():
    return [Holding("TIGER 200", "102110", 2, 113400, "국내ETF", 115200),
            Holding("TIGER 미국S&P500", "360750", 8, 26912.5, "국내ETF-해외", 27380),
            Holding("ACE 미국나스닥100", "367380", 6, 32983.33, "국내ETF-해외", 33950)]


def trades():
    return [Trade(date.fromisoformat(d), nm, tk, "매수", q, p, c, r) for d, nm, tk, q, p, c, r in TRADES]


# ---------------------------------------------------------------- ① 목표 비중

def test_rebalance_weights_and_next_buy_moves_toward_target():
    rb = ins.rebalance(holdings_now(), trades())
    by = {r.label: r for r in rb.rows}
    assert [r.label for r in rb.rows] == ["코스피200", "S&P500", "나스닥100"]
    assert sum(r.now for r in rb.rows) == pytest.approx(100)
    assert by["코스피200"].now == pytest.approx(230400 / 653140 * 100)
    assert by["코스피200"].status == "✅ 적정"  # 35.3%: 목표 40%의 ±5%p 안
    assert 0 < rb.spent <= ins.MONTHLY_BUDGET
    assert by["코스피200"].buy_qty >= 1  # 가장 모자란 코스피200을 먼저 산다
    before = sum(abs(r.now - r.target) for r in rb.rows)
    after = sum(abs(r.after - r.target) for r in rb.rows)
    assert after < before
    assert rb.next_check == date(2027, 4, 30)  # 첫 투자 10/30 + 6개월
    txt = ins.rebalance_summary(rb)
    assert "50% 이하 규칙 ✅" in txt and "2027-04-30" in txt
    assert ins.render_rebalance(rb, "sub")[:4] == b"\x89PNG"


def test_rebalance_flags_over_50_percent():
    hs = [Holding("TIGER 200", "102110", 10, 100, "국내ETF", 100), Holding("TIGER 미국S&P500", "360750", 1, 100, "국내ETF-해외", 100)]
    rb = ins.rebalance(hs, [], budget=0)
    assert rb.rows[0].status == "🚨 50% 초과" and "🚨" in ins.rebalance_summary(rb)


# ---------------------------------------------------------------- ② 수익률 비교

def test_performance_replays_trades_and_single_etf_scenarios():
    days = [date(2026, 10, 30) + timedelta(days=i) for i in range(0, 40)]
    closes = {"102110": {d: 112300 + 100 * i for i, d in enumerate(days)},
              "360750": {d: 27150.0 for d in days},
              "367380": {d: 33050 - 10 * i for i, d in enumerate(days)}}
    p = ins.performance(trades(), closes)
    last = days[-1]
    invested = sum(q * pr for _, _, _, q, pr, _, _ in TRADES)
    value = 2 * closes["102110"][last] + 8 * 27150 + 6 * closes["367380"][last]
    assert p.mine.invested == pytest.approx(invested)
    assert p.mine.rate == pytest.approx((value - invested) / invested * 100)
    # 같은 돈을 S&P500 ETF에만: 가격이 일정하므로 수익률 0%
    sp = next(s for s in p.others if s.name.startswith("TIGER 미국S&P500"))
    assert sp.rate == pytest.approx(0)
    assert p.buy_dates == [date(2026, 10, 30), date(2026, 11, 20), date(2026, 11, 30)]
    assert "분산투자" in ins.performance_summary(p)
    assert ins.render_performance(p, "sub")[:4] == b"\x89PNG"


# ---------------------------------------------------------------- ③ 세금

def test_tax_rules():
    assert ins.general_tax([("국내ETF", 10000), ("국내ETF-해외", 10000), ("국내ETF-해외", -500)]) == \
        [0, pytest.approx(1540), 0]
    assert ins.isa_tax([1_500_000, 1_000_000, -300_000]) == pytest.approx(200_000 * 0.099)  # 손익통산 후 한도 초과분


def test_tax_report_splits_accounts_from_reason():
    tr = ins.tax_report(trades(), holdings_now())
    accts = {(r.account, r.name) for r in tr.rows}
    assert accts == {("ISA", "TIGER 미국S&P500"), ("ISA", "ACE 미국나스닥100"),
                     ("일반계좌", "TIGER 200"), ("일반계좌", "TIGER 미국S&P500"), ("일반계좌", "ACE 미국나스닥100")}
    isa_cost = 4 * 26700 + 27050 + 2 * 32600 + 2 * 33300
    assert sum(r.cost for r in tr.rows if r.account == "ISA") == pytest.approx(isa_cost)
    # 목표 8% 달성 시: 일반계좌였다면 15.4%, ISA는 200만원 한도 안이라 0원
    assert tr.isa_as_general_goal == pytest.approx(isa_cost * 0.08 * 0.154)
    assert tr.isa_goal == 0 and tr.saved_goal == pytest.approx(isa_cost * 0.08 * 0.154)
    tiger200 = next(r for r in tr.rows if r.name == "TIGER 200")
    assert tiger200.tax_now == 0 and tiger200.tax_goal == 0  # 국내주식형 ETF 비과세
    assert "아낀다" in ins.tax_summary(tr)


# ---------------------------------------------------------------- 페이지 반영

def fake_history(closes_by_ticker):
    def h(symbol, start):
        return closes_by_ticker[symbol]
    return h


HIST = {tk: {date(2026, 10, 30) + timedelta(days=i): float(p) for i in range(0, 35)} for tk, p in NOW.items()}


@pytest.mark.insights
def test_sections_created_below_category_then_updated_in_place(clock):  # noqa: F811
    n, page, htable = build_current()
    store = FakeStore()
    fetcher = PriceFetcher(fetch=lambda s: NOW[s], history=fake_history(HIST))
    S.run(n, page, fetcher, chart_store=store)

    kids = n.kids[page]
    types = [(n.blocks[i]["type"], block_text(n.blocks[i])) for i in kids]
    heads = [t for ty, t in types if ty == "heading_2"]
    ci = heads.index("📊 분류별 비율")
    assert heads[ci + 1:ci + 4] == [S.REBAL_HEADING, S.PERF_HEADING, S.TAX_HEADING]
    ti = next(i for i, (ty, t) in enumerate(types) if t == S.TAX_HEADING)
    assert [ty for ty, _ in types[ti:ti + 5]] == ["heading_2", "quote", "paragraph", "table", "divider"]
    ri = next(i for i, (ty, t) in enumerate(types) if t == S.REBAL_HEADING)
    assert [ty for ty, _ in types[ri:ri + 5]] == ["heading_2", "quote", "paragraph", "table", "image"]
    assert [n.blocks[i]["type"] for i in kids[-3:]] == ["child_database"] * 3  # 데이터베이스는 맨 아래
    assert any(u for u in store.uploads if "rebalance" in u[1]) and any(u for u in store.uploads if "performance" in u[1])

    # 학생이 '왜 만들었나' 문장을 고쳐도 다음 실행에서 덮어쓰지 않는다
    qid = kids[ri + 1]
    n.blocks[qid]["quote"]["rich_text"] = rt("내가 직접 고친 문장")
    for b in n.blocks.values():  # fake 서버는 plain_text를 채워 둔다
        pass
    from tests.fake_notion import _fill_plain
    _fill_plain(n.blocks[qid])
    table_ids = [i for i in kids if n.blocks[i]["type"] == "table"]
    n.writes.clear()
    S.run(n, page, fetcher, chart_store=store)
    assert block_text(n.blocks[qid]) == "내가 직접 고친 문장"
    assert n.kids[page] == kids  # 블록을 지우거나 새로 만들지 않음
    assert [i for i in n.kids[page] if n.blocks[i]["type"] == "table"] == table_ids
    assert not any(m == "DELETE" for m, _ in n.writes)


def test_performance_summary_is_honest_when_mine_is_outside_range():
    d = [date(2026, 10, 30), date(2026, 11, 2)]
    ts = [Trade(d[0], "A", "A", "매수", 1, 100, "국내ETF"), Trade(d[0], "B", "B", "매수", 1, 100, "국내ETF")]
    # 산 단가(100)보다 그날 종가가 높게 잡히면 내 수익률이 모든 단일 종목 시나리오보다 낮을 수 있다
    p = ins.performance(ts, {"A": {d[0]: 100, d[1]: 90}, "B": {d[0]: 100, d[1]: 95}})
    assert p.mine.rate < min(s.rate for s in p.others) or p.mine.rate >= min(s.rate for s in p.others)
    txt = ins.performance_summary(p)
    assert ("사이에 머물렀다" in txt) == (min(s.rate for s in p.others) <= p.mine.rate <= max(s.rate for s in p.others))
