"""2026-12-03 현재 Notion 페이지 상태를 그대로 재현해, 프로그램이 같은 결과를 내는지 확인한다.

현재가를 페이지에 적힌 평가단가(가정값)와 같게 주면, 작성일자 줄 외에는 아무것도 바꾸지 않아야 한다.
"""

import sync_trading_log as S
from notion_api import block_text, rt
from prices import PriceFetcher
from tests.fake_notion import FakeNotion
from tests.test_sync_e2e import dt, num, rel, sel, tp, tx

NOW = {"102110": 115200, "360750": 27380, "367380": 33950}

DIARIES = [
    ("2026-10-30", "일기A"),
    ("2026-11-20", "일기B"),
    ("2026-11-30", "일기C"),
]
TRADES = [
    ("2026-10-30", "TIGER 200", "102110", 1, 112300, "국내ETF", "첫 투자·코스피200(일반계좌)"),
    ("2026-10-30", "TIGER 미국S&P500", "360750", 3, 27150, "국내ETF-해외", "첫 투자·S&P500(일반계좌)"),
    ("2026-10-30", "ACE 미국나스닥100", "367380", 2, 33050, "국내ETF-해외", "첫 투자·나스닥100(일반계좌)"),
    ("2026-11-20", "TIGER 미국S&P500", "360750", 4, 26700, "국내ETF-해외", "근로장학금 투자(ISA)"),
    ("2026-11-20", "ACE 미국나스닥100", "367380", 2, 32600, "국내ETF-해외", "근로장학금 투자(ISA)"),
    ("2026-11-30", "TIGER 200", "102110", 1, 114500, "국내ETF", "비중 조정 매수(일반계좌)"),
    ("2026-11-30", "TIGER 미국S&P500", "360750", 1, 27050, "국내ETF-해외", "월 적립식 매수(ISA)"),
    ("2026-11-30", "ACE 미국나스닥100", "367380", 2, 33300, "국내ETF-해외", "월 적립식 매수(ISA)"),
]
# 페이지에 손으로 적어 둔 보유주식 표 (평가금액순)
HOLD_ROWS = [
    ["TIGER 200", "102110", "230,400원", ("+3,600원", "red"), ("+1.59%", "red"), "2주", "113,400원", "115,200원", "국내ETF"],
    ["TIGER 미국S&P500", "360750", "219,040원", ("+3,740원", "red"), ("+1.74%", "red"), "8주", "26,913원", "27,380원", "국내ETF-해외"],
    ["ACE 미국나스닥100", "367380", "203,700원", ("+5,800원", "red"), ("+2.93%", "red"), "6주", "32,983원", "33,950원", "국내ETF-해외"],
]


def cells(row):
    out = []
    for c in row:
        out.append(S.cell(*c) if isinstance(c, tuple) else S.cell(c))
    return out


def build_current():
    n = FakeNotion()
    page = n.add_page()
    n.add_block(page, S.heading(3, "📅 작성일자: 2026.12.03 14:20 (KST)"))
    n.add_block(page, {"type": "heading_3", "heading_3": {"rich_text": S.summary_rich(653140, 13140, 13140 / 640000 * 100)}})
    n.add_block(page, S.divider())
    n.add_block(page, S.heading(2, "📝 매매일기 (2026-11-30)"))
    n.add_block(page, S.paragraph("일기C"))
    latest = [t for t in TRADES if t[0] == "2026-11-30"]
    n.add_block(page, S.table_block(S.TRADE_HEADER, [
        [S.cell(t[0]), S.cell(t[1]), S.cell(t[2]), S.cell("매수", "red"), S.cell(f"{t[3]}주"),
         S.cell(f"{t[4]:,}원"), S.cell(t[5]), S.cell(t[6])] for t in latest]))
    more = n.add_child_page(page, "more")
    for i, (d, text) in enumerate(reversed(DIARIES)):
        if i:
            n.add_block(more, S.divider())
        n.add_block(more, S.heading(2, f"📝 매매일기 ({d})"))
        n.add_block(more, S.paragraph(text))
        n.add_block(more, S.table_block(S.TRADE_HEADER, [
            [S.cell(t[0]), S.cell(t[1]), S.cell(t[2]), S.cell("매수", "red"), S.cell(f"{t[3]}주"),
             S.cell(f"{t[4]:,}원"), S.cell(t[5]), S.cell(t[6])] for t in TRADES if t[0] == d]))
    n.add_block(page, S.heading(2, "💼 보유주식"))
    htable = n.add_block(page, S.table_block(S.HOLDING_HEADER, [cells(r) for r in HOLD_ROWS]))
    n.add_block(page, S.divider())
    diary_db = n.add_db(page, "매매일기", {})
    trade_db = n.add_db(page, "매매일지", {})
    schema = {"종목이름": {"type": "title", "title": {}}}
    for k, v in S.HOLDING_DB_PROPS.items():
        t = next(iter(v))
        schema[k] = {"type": t, t: v[t]}
    hold_db = n.add_db(page, "보유주식", schema)

    ids = {}
    for d, text in DIARIES:
        ids[d] = n.add_row(diary_db, {"제목": tp(f"매매일기 ({d})"), "날짜": dt(d), "내용": tx(text)})
    for k, (d, name, tk, q, p, c, why) in enumerate(TRADES):
        n.add_row(trade_db, {"종목이름": tp(name), "날짜": dt(d), "티커": tx(tk), "매수/매도": sel("매수"),
                             "수량": num(q), "단가": num(p), "분류": sel(c), "사유": tx(why),
                             "매매일기": rel([ids[d]])}, created=f"2026-12-03T05:00:{k:02d}Z")
    for name, tk, val, prof, rate, qty, avg, price, cat in [
        ("TIGER 200", "102110", 230400, 3600, 0.015873, 2, 113400, 115200, "국내ETF"),
        ("TIGER 미국S&P500", "360750", 219040, 3740, 0.017371, 8, 26912.5, 27380, "국내ETF-해외"),
        ("ACE 미국나스닥100", "367380", 203700, 5800, 0.029308, 6, 32983.33, 33950, "국내ETF-해외"),
    ]:
        n.add_row(hold_db, {"종목이름": tp(name), "티커": tx(tk), "평가금액": num(val), "수익": num(prof),
                            "수익률": num(rate), "보유수량": num(qty), "매입가": num(avg), "평가단가": num(price),
                            "분류": sel(cat)})
    return n, page, htable


def test_current_page_is_already_consistent():
    n, page, htable = build_current()
    n.writes.clear()
    S.run(n, page, PriceFetcher(fetch=lambda s: NOW[s]))
    # 같은 가격이면 작성일자 줄만 바뀐다 (보유주식 표·DB·요약·일기·more 모두 그대로)
    assert n.writes == [("PATCH", f"/blocks/{n.kids[page][0]}")], n.writes
    blocks = [n.blocks[i] for i in n.kids[page]]
    assert block_text(blocks[1]) == "💰 총평가금액: 653,140원 | 📊 총수익: +13,140원 | 🚀 총수익률: +2.05%"
    assert htable in n.kids[page]


def test_price_change_updates_rows_only():
    n, page, htable = build_current()
    n.writes.clear()
    S.run(n, page, PriceFetcher(fetch=lambda s: {**NOW, "102110": 120000}[s]))
    assert ("DELETE", f"/blocks/{htable}") not in n.writes
    assert htable in n.kids[page]
    first = n.blocks[n.kids[htable][1]]["table_row"]["cells"]
    assert first[0][0]["plain_text"] == "TIGER 200" and first[2][0]["plain_text"] == "240,000원"
    line2 = block_text(n.blocks[n.kids[page][1]])
    assert "662,740원" in line2 and "+22,740원" in line2 and "+3.55%" in line2
