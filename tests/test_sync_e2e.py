"""실제 My Trading Log 구조를 흉내 낸 가짜 Notion으로 전체 동기화를 검증한다."""

import pytest

import sync_trading_log as S
from notion_api import ReadOnlyViolation, block_text, rt
from prices import PriceFetcher
from tests.fake_notion import FakeNotion

PRICES = {"005935": 50000, "102110": 120000, "360750": 30000, "367380": 35000}


def tp(v):
    return {"type": "title", "title": rt(v)}


def tx(v):
    return {"type": "rich_text", "rich_text": rt(v)}


def num(v):
    return {"type": "number", "number": v}


def sel(v):
    return {"type": "select", "select": {"name": v}}


def dt(v):
    return {"type": "date", "date": {"start": v}}


def rel(ids):
    return {"type": "relation", "relation": [{"id": i} for i in ids]}


def build():
    n = FakeNotion()
    page = n.add_page()
    n.add_block(page, S.heading(3, "📅 작성일자: 2026.12.03"))
    n.add_block(page, S.heading(3, "💰 총평가금액: 52,480,000원 · 📊 총수익: +4,980,000원 · 🚀 총수익률: +10.48%"))
    n.add_block(page, S.divider())
    n.add_block(page, S.heading(2, "📝 매매일기 (2026-10-06)"))
    n.add_block(page, S.paragraph("old text"))
    n.add_block(page, S.table_block(S.TRADE_HEADER, []))
    more = n.add_child_page(page, "more")
    n.add_block(page, S.divider())
    diary_db = n.add_db(page, "매매일기", {})
    trade_db = n.add_db(page, "매매일지", {})

    d1 = n.add_row(diary_db, {"제목": tp("매매일기 (2026-09-15)"), "날짜": dt("2026-09-15"), "내용": tx("일기1")})
    d2 = n.add_row(diary_db, {"제목": tp("매매일기 (2026-10-06)"), "날짜": dt("2026-10-06"), "내용": tx("일기2")})
    rows = [
        ("2026-09-01", "삼성전자우", "005935", 5, 194980, "국내종목", d1),
        ("2026-09-01", "TIGER 200", "102110", 5, 113089, "국내ETF", d1),
        ("2026-09-01", "TIGER 미국S&P500", "360750", 17, 27290, "국내ETF-해외", d1),
        ("2026-09-01", "ACE 미국나스닥100", "367380", 15, 33640, "국내ETF-해외", d1),
        ("2026-10-06", "TIGER 200", "102110", 2, 111885, "국내ETF", d2),
        ("2026-10-06", "TIGER 미국S&P500", "360750", 3, 25965, "국내ETF-해외", d2),
        ("2026-10-06", "ACE 미국나스닥100", "367380", 6, 31845, "국내ETF-해외", d2),
    ]
    for d, name, tk, q, p, c, did in rows:
        n.add_row(trade_db, {"종목이름": tp(name), "날짜": dt(d), "티커": tx(tk), "매수/매도": sel("매수"),
                             "수량": num(q), "단가": num(p), "분류": sel(c), "사유": tx("월 정기 적립식 매수"),
                             "매매일기": rel([did])})
    return n, page, more, diary_db, trade_db, d1, d2


def fetcher():
    return PriceFetcher(fetch=lambda s: PRICES[s])


def top(n, page):
    return [n.blocks[i] for i in n.kids[page]]


def table_rows(n, table_id):
    return [[c[0]["plain_text"] if c else "" for c in n.blocks[r]["table_row"]["cells"]] for r in n.kids[table_id]]


def test_first_run_creates_db_table_and_updates_page():
    n, page, more, diary_db, trade_db, d1, d2 = build()
    before = {k: dict(v) for k, v in n.rows.items()}
    S.run(n, page, fetcher())

    # 보유주식 DB: 생성 후 빠진 열을 채우고 제목 열 이름을 '종목이름'으로
    hdb = next(i for i, d in n.dbs.items() if d["title"] == "보유주식")
    props = n.dbs[hdb]["properties"]
    assert set(S.HOLDING_HEADER) <= set(props)
    assert props["종목이름"]["type"] == "title" and "Name" not in props
    hrows = {r["properties"]["티커"]["rich_text"][0]["plain_text"]: r for r in n.rows.values()
             if r["parent"]["database_id"] == hdb and not r["archived"]}
    assert {k: v["properties"]["보유수량"]["number"] for k, v in hrows.items()} == \
        {"005935": 5, "102110": 7, "360750": 20, "367380": 21}
    tiger = hrows["102110"]["properties"]
    assert tiger["매입가"]["number"] == pytest.approx((5 * 113089 + 2 * 111885) / 7, abs=0.01)
    assert tiger["평가금액"]["number"] == 7 * 120000

    # 매매일기·매매일지 행은 그대로
    for k, v in before.items():
        assert n.rows[k] == v

    blocks = top(n, page)
    types = [b["type"] for b in blocks]
    # 순서: 요약 2줄, 구분선, 최근 일기(제목/문단/표), more, 보유주식(제목/표), 구분선, DB들
    assert types == ["heading_3", "heading_3", "divider", "heading_2", "paragraph", "table",
                     "child_page", "heading_2", "table", "divider",
                     "child_database", "child_database", "child_database"]
    assert block_text(blocks[0]).startswith("📅 작성일자: ") and block_text(blocks[0]).endswith(" KST")
    assert block_text(blocks[4]) == "일기2"
    assert table_rows(n, blocks[5]["id"])[1:] == [
        ["2026-10-06", "TIGER 200", "102110", "매수", "2주", "111,885원", "국내ETF", "월 정기 적립식 매수"],
        ["2026-10-06", "TIGER 미국S&P500", "360750", "매수", "3주", "25,965원", "국내ETF-해외", "월 정기 적립식 매수"],
        ["2026-10-06", "ACE 미국나스닥100", "367380", "매수", "6주", "31,845원", "국내ETF-해외", "월 정기 적립식 매수"],
    ]
    hrows_tbl = table_rows(n, blocks[8]["id"])
    assert hrows_tbl[0] == S.HOLDING_HEADER and len(hrows_tbl) == 5

    # 요약 합계 = 보유주식 합계
    cost = 5 * 194980 + (5 * 113089 + 2 * 111885) + (17 * 27290 + 3 * 25965) + (15 * 33640 + 6 * 31845)
    value = 5 * 50000 + 7 * 120000 + 20 * 30000 + 21 * 35000
    line2 = block_text(blocks[1])
    assert f"{value:,}원" in line2 and f"{value - cost:,}원" in line2
    assert f"{(value - cost) / cost * 100:.2f}%" in line2

    # more: 최근순
    mtypes = [n.blocks[i]["type"] for i in n.kids[more]]
    assert mtypes == ["heading_2", "paragraph", "table", "divider", "heading_2", "paragraph", "table"]
    heads = [block_text(n.blocks[i]) for i in n.kids[more] if n.blocks[i]["type"] == "heading_2"]
    assert heads == ["📝 매매일기 (2026-10-06)", "📝 매매일기 (2026-09-15)"]


def test_second_run_keeps_table_block_and_handles_new_trades():
    n, page, more, diary_db, trade_db, d1, d2 = build()
    S.run(n, page, fetcher())
    holding_table = top(n, page)[8]["id"]

    # 새 매매일기 + 삼성전자우 전량 매도 + 일부 매도
    d3 = n.add_row(diary_db, {"제목": tp("매매일기 (2026-11-03)"), "날짜": dt("2026-11-03"), "내용": tx("일기3")})
    n.add_row(trade_db, {"종목이름": tp("삼성전자우"), "날짜": dt("2026-11-03"), "티커": tx("005935"),
                         "매수/매도": sel("매도"), "수량": num(5), "단가": num(60000), "분류": sel("국내종목"),
                         "사유": tx("리밸런싱"), "매매일기": rel([d3])})
    n.add_row(trade_db, {"종목이름": tp("TIGER 200"), "날짜": dt("2026-11-03"), "티커": tx("102110"),
                         "매수/매도": sel("매도"), "수량": num(2), "단가": num(125000), "분류": sel("국내ETF"),
                         "사유": tx("리밸런싱"), "매매일기": rel([d3])})
    before_avg = (5 * 113089 + 2 * 111885) / 7
    n.writes.clear()
    S.run(n, page, fetcher())

    blocks = top(n, page)
    assert blocks[8]["id"] == holding_table  # 표 블록 유지
    assert ("DELETE", f"/blocks/{holding_table}") not in n.writes
    tbl = table_rows(n, holding_table)
    assert [r[0] for r in tbl[1:]] and "삼성전자우" not in [r[0] for r in tbl]
    tiger = next(r for r in tbl if r[1] == "102110")
    assert tiger[5] == "5주" and tiger[6] == S.won(before_avg)  # 매도로 매입가 변경 없음

    hdb = next(i for i, d in n.dbs.items() if d["title"] == "보유주식")
    live = [r for r in n.rows.values() if r["parent"]["database_id"] == hdb and not r["archived"]]
    assert len(live) == 3

    assert block_text(blocks[3]) == "📝 매매일기 (2026-11-03)"
    assert block_text(blocks[4]) == "일기3"
    assert table_rows(n, blocks[5]["id"])[1][3] == "매도"
    heads = [block_text(n.blocks[i]) for i in n.kids[more] if n.blocks[i]["type"] == "heading_2"]
    assert heads == ["📝 매매일기 (2026-11-03)", "📝 매매일기 (2026-10-06)", "📝 매매일기 (2026-09-15)"]
    mtypes = [n.blocks[i]["type"] for i in n.kids[more]]
    assert mtypes.count("divider") == 2 and mtypes[-1] == "table"


def test_unchanged_third_run_only_touches_timestamp():
    n, page, *_ = build()
    S.run(n, page, fetcher())
    n.writes.clear()
    S.run(n, page, fetcher())
    # 가격·기록이 그대로면 작성일자 줄(분 단위가 같으면 그것도 생략) 외에는 쓰지 않는다
    assert len(n.writes) <= 1


def test_readonly_guard():
    n, page, more, diary_db, trade_db, d1, d2 = build()
    S.run(n, page, fetcher())
    with pytest.raises(ReadOnlyViolation):
        n.update_row(n.rows[d1], archived=True)
    with pytest.raises(ReadOnlyViolation):
        n.create_row(trade_db, {})


def test_price_failure_falls_back():
    n, page, *_ = build()
    def bad(s):
        raise RuntimeError("network")
    hs = S.run(n, page, PriceFetcher(fetch=bad), dry_run=True)
    assert all(h.price == h.avg_price for h in hs)


def test_overseas_converts_with_usdkrw():
    f = PriceFetcher(fetch=lambda s: {"AAPL": 200.0, "USD/KRW": 1400.0}[s])
    assert f.price_krw("AAPL", "해외종목") == 280000.0
