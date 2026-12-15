"""My Trading Log 동기화.

매시 30분(GitHub Actions)에 실행되어 다음을 수행한다.
1. 매매일기·매매일지 데이터베이스를 읽는다(읽기 전용, 수정·삭제하지 않음).
2. 매매일지 전체를 날짜순으로 다시 적용해 보유주식을 재계산한다.
3. FinanceDataReader로 최신 가격을 조회해 평가금액·수익·수익률을 계산한다.
4. '보유주식' 데이터베이스(없으면 생성)와 페이지 본문의 보유주식 표(없으면 생성)를 갱신한다.
5. 상단 요약(작성일자·총평가금액·총수익·총수익률), 최근 매매일기 섹션, more 페이지를 갱신한다.
6. 분류별 비율 이미지(mychart) 아래에 추가 블록 3개를 갱신한다(insights.py).
   🎯 목표 비중 점검 · 📈 내 수익률 vs 한 종목만 샀다면 · 💸 계좌별 세금 비교

환경 변수
- NOTION_TOKEN   : Notion Integration Token (GitHub Secrets)
- NOTION_PAGE_ID : My Trading Log 페이지 ID (선택, 기본값은 아래 상수)
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import date

from holdings import (
    BUY,
    SELL,
    Holding,
    Trade,
    compute_holdings,
    pct,
    round_half_up,
    qty_str,
    signed_won,
    summarize,
    won,
)
from notion_api import Notion, block_text, norm_id, plain, rich_sig, rt
from prices import PriceFetcher
from timeutil import now_kst, stamp, stamp_long
from category_chart import GitHubImageStore, aggregate, render_png
import insights as ins

DEFAULT_PAGE_ID = "42b69a578cf281978418d3a0c61f2a39"

DIARY_DB_TITLE = "매매일기"
TRADE_DB_TITLE = "매매일지"
HOLDING_DB_TITLE = "보유주식"
UPDATE_MORE_TEXT = False  # more 페이지를 본문 텍스트로 갱신할지 (지금은 DB 보기 방식이라 끔)
MORE_PAGE_TITLE = "more"  # 하위 페이지 제목이 more로 시작하면 된다 (예: "more · 지난 매매일기 전체 보기")

SUMMARY_DATE_PREFIX = "📅 작성일자"
SUMMARY_TOTAL_PREFIX = "💰 총평가금액"
DIARY_HEADING_PREFIX = "📝 매매일기"
HOLDING_HEADING = "💼 보유주식"
CATEGORY_HEADING = "📊 분류별 비율"
CHART_PATH = "category-ratio.png"  # mychart 저장소 안의 고정 경로(매번 덮어씀)

TRADE_HEADER = ["날짜", "종목이름", "티커", "매수/매도", "수량", "단가", "분류", "사유"]
HOLDING_HEADER = ["종목이름", "티커", "평가금액", "수익", "수익률", "보유수량", "매입가", "평가단가", "분류"]
CATEGORIES = ["국내종목", "국내ETF", "해외종목", "국내ETF-해외", "해외ETF"]

HOLDING_DB_PROPS = {
    "티커": {"rich_text": {}},
    "평가금액": {"number": {"format": "won"}},
    "수익": {"number": {"format": "won"}},
    "수익률": {"number": {"format": "percent"}},
    "보유수량": {"number": {"format": "number"}},
    "매입가": {"number": {"format": "won"}},
    "평가단가": {"number": {"format": "won"}},
    "분류": {"select": {"options": [{"name": c} for c in CATEGORIES]}},
}


def log(msg: str) -> None:
    print(f"[{stamp()}] {msg}", flush=True)


# ---------------------------------------------------------------- 읽기

def prop_text(p: dict | None) -> str:
    if not p:
        return ""
    t = p.get("type")
    if t in ("title", "rich_text"):
        return plain(p[t])
    if t == "select":
        return (p["select"] or {}).get("name", "")
    if t == "number":
        return "" if p["number"] is None else str(p["number"])
    return ""


def prop_number(p: dict | None) -> float | None:
    return p.get("number") if p and p.get("type") == "number" else None


def prop_date(p: dict | None) -> date | None:
    d = (p or {}).get("date") or {}
    s = d.get("start")
    return date.fromisoformat(s[:10]) if s else None


def prop_relation(p: dict | None) -> list[str]:
    return [norm_id(x["id"]) for x in (p or {}).get("relation", [])]


@dataclass
class Diary:
    id: str
    title: str
    date: date
    text: str
    created_time: str


def read_diaries(rows: list[dict]) -> list[Diary]:
    out = []
    for r in rows:
        p = r["properties"]
        d = prop_date(p.get("날짜"))
        if d is None:
            continue
        out.append(Diary(norm_id(r["id"]), prop_text(p.get("제목")), d, prop_text(p.get("내용")), r["created_time"]))
    return sorted(out, key=lambda x: (x.date, x.created_time), reverse=True)  # 최근순


def read_trades(rows: list[dict]) -> list[Trade]:
    out = []
    for r in rows:
        p = r["properties"]
        d = prop_date(p.get("날짜"))
        if d is None:
            log(f"[건너뜀] 날짜 없는 매매일지: {r['id']}")
            continue
        out.append(
            Trade(
                date=d,
                name=prop_text(p.get("종목이름")),
                ticker=prop_text(p.get("티커")).strip(),
                side=prop_text(p.get("매수/매도")),
                qty=prop_number(p.get("수량")),
                price=prop_number(p.get("단가")),
                category=prop_text(p.get("분류")),
                reason=prop_text(p.get("사유")),
                created_time=r["created_time"],
                page_id=norm_id(r["id"]),
                diary_ids=prop_relation(p.get("매매일기")),
            )
        )
    return out


# ---------------------------------------------------------------- 블록 생성 도우미

def cell(text: str, color: str | None = None) -> list[dict]:
    return rt(text, color)


def row_block(cells: list[list[dict]]) -> dict:
    return {"type": "table_row", "table_row": {"cells": cells}}


def table_block(header: list[str], rows: list[list[list[dict]]]) -> dict:
    return {
        "type": "table",
        "table": {
            "table_width": len(header),
            "has_column_header": True,
            "has_row_header": False,
            "children": [row_block([cell(h) for h in header])] + [row_block(r) for r in rows],
        },
    }


def heading(level: int, text: str) -> dict:
    k = f"heading_{level}"
    return {"type": k, k: {"rich_text": rt(text)}}


def paragraph(text: str) -> dict:
    return {"type": "paragraph", "paragraph": {"rich_text": rt(text)}}


def divider() -> dict:
    return {"type": "divider", "divider": {}}


def trade_cells(t: Trade) -> list[list[dict]]:
    side_color = "red" if t.side == BUY else "blue" if t.side == SELL else None
    return [
        cell(t.date.isoformat()),
        cell(t.name),
        cell(t.ticker),
        cell(t.side, side_color),
        cell(qty_str(t.qty) if t.qty is not None else ""),
        cell(won(t.price) if t.price is not None else ""),
        cell(t.category),
        cell(t.reason),
    ]


def holding_cells(h: Holding) -> list[list[dict]]:
    color = "red" if round_half_up(h.profit) > 0 else "blue" if round_half_up(h.profit) < 0 else None
    return [
        cell(h.name),
        cell(h.ticker),
        cell(won(h.value)),
        cell(signed_won(h.profit), color),
        cell(pct(h.profit_rate), color),
        cell(qty_str(h.qty)),
        cell(won(h.avg_price)),
        cell(won(h.price if h.price is not None else h.avg_price)),
        cell(h.category),
    ]


def trades_of(diary: Diary, trades: list[Trade]) -> list[Trade]:
    ts = [t for t in trades if diary.id in t.diary_ids]
    return sorted(ts, key=lambda t: (t.date, t.created_time))


# ---------------------------------------------------------------- 갱신 도우미

def set_text(n: Notion, block: dict, text: str) -> None:
    """블록 글자가 다를 때만 바꾼다(제목·문단 등)."""
    if block_text(block) == text:
        return
    t = block["type"]
    n.update_block(block["id"], {t: {"rich_text": rt(text)}})


def sync_table_rows(n: Notion, table_id: str, rows: list[list[list[dict]]]) -> None:
    """표 블록은 그대로 두고 행 내용만 맞춘다(첫 행은 머리글로 유지)."""
    existing = n.children(table_id)
    data_rows = existing[1:] if existing else []
    to_append = []
    for i, cells in enumerate(rows):
        if i < len(data_rows):
            cur = data_rows[i]["table_row"]["cells"]
            if [rich_sig(c) for c in cur] != [rich_sig(c) for c in cells]:
                n.update_block(data_rows[i]["id"], {"table_row": {"cells": cells}})
        else:
            to_append.append(row_block(cells))
    if to_append:
        n.append(table_id, to_append)
    for extra in data_rows[len(rows):]:
        n.delete_block(extra["id"])


def find_after(blocks: list[dict], start: int, btype: str, stop_types=("heading_1", "heading_2")) -> int | None:
    for j in range(start + 1, len(blocks)):
        if blocks[j]["type"] == btype:
            return j
        if blocks[j]["type"] in stop_types:
            return None
    return None


# ---------------------------------------------------------------- 보유주식 데이터베이스

def ensure_holding_db(n: Notion, page_id: str, db_block: dict | None) -> str:
    if db_block is None:
        log("보유주식 데이터베이스가 없어 새로 만듭니다.")
        db = n.create_db(page_id, HOLDING_DB_TITLE, {"Name": {"title": {}}})
        db_id = db["id"]
    else:
        db_id = db_block["id"]
    n.allow_write(db_id)

    # 만든 직후(그리고 매 실행마다) 실제 열 구성을 확인하고 빠진 열을 채운다
    db = n.retrieve_db(db_id)
    props = db.get("properties", {})
    title_name = next((k for k, v in props.items() if v.get("type") == "title"), None)
    patch: dict = {}
    if title_name and title_name != "종목이름":
        patch[title_name] = {"name": "종목이름"}  # 새 열을 만들지 않고 기본 제목 열 이름만 바꾼다
    for name, spec in HOLDING_DB_PROPS.items():
        if name not in props:
            patch[name] = spec
    if patch:
        log(f"보유주식 데이터베이스 열 보완: {', '.join(patch)}")
        n.update_db(db_id, {"properties": patch})
        props = n.retrieve_db(db_id).get("properties", {})
    missing = [c for c in HOLDING_HEADER if c not in props]
    if missing:
        raise RuntimeError(f"보유주식 데이터베이스에 열이 없습니다: {missing}")
    return db_id


def holding_props(h: Holding) -> dict:
    price = h.price if h.price is not None else h.avg_price
    return {
        "종목이름": {"title": rt(h.name)},
        "티커": {"rich_text": rt(h.ticker)},
        "평가금액": {"number": round_half_up(h.value)},
        "수익": {"number": round_half_up(h.profit)},
        "수익률": {"number": round_half_up(h.profit_rate / 100, 6)},  # percent 형식: 0.1048 → 10.48%
        "보유수량": {"number": h.qty},
        "매입가": {"number": round_half_up(h.avg_price, 2)},
        "평가단가": {"number": round_half_up(price, 2)},
        "분류": {"select": {"name": h.category} if h.category else None},
    }


def props_equal(row: dict, want: dict) -> bool:
    p = row["properties"]
    for k, v in want.items():
        cur = p.get(k)
        if cur is None:
            return False
        if "number" in v:
            if cur.get("number") != v["number"]:
                return False
        elif "select" in v:
            if prop_text(cur) != ((v["select"] or {}).get("name", "")):
                return False
        else:
            key = "title" if "title" in v else "rich_text"
            if prop_text(cur) != plain(v[key]):
                return False
    return True


def row_key(row: dict) -> str:
    p = row["properties"]
    return (prop_text(p.get("티커")) or prop_text(p.get("종목이름"))).strip()


def sync_holding_db(n: Notion, db_id: str, holdings: list[Holding], rows: list[dict]) -> None:
    by_key: dict[str, dict] = {}
    for r in rows:
        k = row_key(r)
        if k in by_key or not k:
            n.update_row(r, archived=True)  # 중복·빈 행 정리
        else:
            by_key[k] = r
    for h in holdings:
        want = holding_props(h)
        r = by_key.pop(h.key, None)
        if r is None:
            n.create_row(db_id, want)
        elif not props_equal(r, want):
            n.update_row(r, properties=want)
    for r in by_key.values():  # 전량 매도된 종목
        n.update_row(r, archived=True)


# ---------------------------------------------------------------- 페이지 섹션

def summary_rich(total_value: float, total_profit: float, total_rate: float, total_cost: float | None = None) -> list[dict]:
    """💰 총평가금액: … | 📊 총수익: (색) | 🚀 총수익률: (색)  — 수익은 빨강(+)/파랑(-)"""
    c = "red" if round_half_up(total_profit) > 0 else "blue" if round_half_up(total_profit) < 0 else None
    head = f"💵 총매입금액: {won(total_cost)} | " if total_cost is not None else ""
    return (rt(f"{head}{SUMMARY_TOTAL_PREFIX}: {won(total_value)} | 📊 총수익: ") + rt(signed_won(total_profit), c)
            + rt(" | 🚀 총수익률: ") + rt(pct(total_rate), c))


def set_rich(n: Notion, block: dict, rich: list[dict]) -> None:
    t = block["type"]
    if rich_sig(block[t].get("rich_text")) == rich_sig(rich):
        return
    n.update_block(block["id"], {t: {"rich_text": rich}})


def update_summary(n: Notion, blocks: list[dict], holdings: list[Holding]) -> None:
    s = summarize(holdings)
    line1 = f"{SUMMARY_DATE_PREFIX}: {stamp_long()}"
    rich2 = summary_rich(s.total_value, s.total_profit, s.total_rate)
    line2 = plain(rich2)
    found = 0
    for b in blocks:
        txt = block_text(b)
        if txt.startswith(SUMMARY_DATE_PREFIX):
            set_text(n, b, line1)
            found += 1
        elif txt.startswith(SUMMARY_TOTAL_PREFIX):
            set_rich(n, b, rich2)
            found += 1
    if found < 2:
        log("[경고] 상단 요약 두 줄(📅 작성일자 / 💰 총평가금액)을 찾지 못했습니다.")
    log(f"요약: {line2}")


def update_latest_diary(n: Notion, page_id: str, blocks: list[dict], diary: Diary | None, trades: list[Trade]) -> str | None:
    """최근 매매일기 섹션을 갱신하고 섹션의 마지막 블록 id를 돌려준다."""
    if diary is None:
        return None
    rows = [trade_cells(t) for t in trades_of(diary, trades)]
    title = f"{DIARY_HEADING_PREFIX} ({diary.date.isoformat()})"
    hi = next((i for i, b in enumerate(blocks) if b["type"] == "heading_2" and block_text(b).startswith(DIARY_HEADING_PREFIX)), None)
    if hi is None:
        anchor = next((b["id"] for b in blocks if block_text(b).startswith(SUMMARY_TOTAL_PREFIX)), None)
        log("최근 매매일기 섹션이 없어 새로 만듭니다.")
        res = n.append(page_id, [divider(), heading(2, title), paragraph(diary.text), table_block(TRADE_HEADER, rows)], after=anchor)
        return res[-1]["id"] if res else None
    set_text(n, blocks[hi], title)
    pi = find_after(blocks, hi, "paragraph")
    ti = find_after(blocks, hi, "table")
    if pi is not None and (ti is None or pi < ti):
        set_text(n, blocks[pi], diary.text)
    else:
        res = n.append(page_id, [paragraph(diary.text)], after=blocks[hi]["id"])
        pi_id = res[0]["id"]
    if ti is not None:
        sync_table_rows(n, blocks[ti]["id"], rows)
        return blocks[ti]["id"]
    after = blocks[pi]["id"] if pi is not None else pi_id
    res = n.append(page_id, [table_block(TRADE_HEADER, rows)], after=after)
    return res[-1]["id"]


def update_holding_section(n: Notion, page_id: str, blocks: list[dict], holdings: list[Holding], anchor_id: str | None) -> None:
    rows = [holding_cells(h) for h in sorted(holdings, key=lambda h: -h.value)]
    hi = next((i for i, b in enumerate(blocks) if b["type"] == "heading_2" and block_text(b).startswith(HOLDING_HEADING)), None)
    if hi is None:
        log("본문에 보유주식 표가 없어 새로 만듭니다.")
        n.append(page_id, [heading(2, HOLDING_HEADING), table_block(HOLDING_HEADER, rows)], after=anchor_id)
        return
    ti = find_after(blocks, hi, "table")
    if ti is None:
        log("보유주식 제목 아래 표가 없어 새로 만듭니다.")
        n.append(page_id, [table_block(HOLDING_HEADER, rows)], after=blocks[hi]["id"])
        return
    # 이미 있는 표는 지우지 않고 행 내용만 갱신
    sync_table_rows(n, blocks[ti]["id"], rows)


def update_more_page(n: Notion, more_id: str, diaries: list[Diary], trades: list[Trade]) -> None:
    """more 페이지: 매매일기를 최근순으로, 각 일기 아래 매매일지 표를 붙여 보여준다.
    기존 섹션은 제자리에서 내용만 바꾸고(표 열 너비 유지), 모자라면 끝에 추가, 남으면 삭제한다."""
    blocks = n.children(more_id)
    sections: list[dict] = []
    cur: dict | None = None
    for b in blocks:
        t = b["type"]
        if t == "heading_2":
            cur = {"heading": b, "paragraph": None, "table": None, "divider": None, "extra": []}
            sections.append(cur)
        elif cur is None:
            cur = {"heading": None, "paragraph": None, "table": None, "divider": None, "extra": [b]}
            sections.append(cur)
        elif t == "paragraph" and cur["paragraph"] is None and cur["table"] is None:
            cur["paragraph"] = b
        elif t == "table" and cur["table"] is None:
            cur["table"] = b
        elif t == "divider" and cur["divider"] is None:
            cur["divider"] = b
        else:
            cur["extra"].append(b)

    well_formed = all(s["heading"] and s["paragraph"] and s["table"] and not s["extra"] for s in sections)
    if not well_formed:
        log("more 페이지 구조가 예상과 달라 전체를 다시 만듭니다.")
        for b in blocks:
            n.delete_block(b["id"])
        sections = []

    for i, d in enumerate(diaries):
        title = f"{DIARY_HEADING_PREFIX} ({d.date.isoformat()})"
        rows = [trade_cells(t) for t in trades_of(d, trades)]
        last = i == len(diaries) - 1
        if i < len(sections):
            s = sections[i]
            set_text(n, s["heading"], title)
            set_text(n, s["paragraph"], d.text)
            sync_table_rows(n, s["table"]["id"], rows)
            if not last and s["divider"] is None:
                s["divider"] = n.append(more_id, [divider()], after=s["table"]["id"])[0]
            if last and s["divider"] is not None:
                n.delete_block(s["divider"]["id"])
                s["divider"] = None
        else:
            # 앞 섹션의 구분선은 위 분기(기존 섹션)나 직전 반복(새 섹션)에서 이미 붙였다
            new = [heading(2, title), paragraph(d.text), table_block(TRADE_HEADER, rows)]
            if not last:
                new.append(divider())
            n.append(more_id, new)
    for s in sections[len(diaries):]:
        for k in ("heading", "paragraph", "table", "divider"):
            if s[k]:
                n.delete_block(s[k]["id"])
        for b in s["extra"]:
            n.delete_block(b["id"])


# ---------------------------------------------------------------- 가격

def attach_prices(holdings: list[Holding], prev_rows: list[dict], fetcher: PriceFetcher) -> None:
    prev = {row_key(r): prop_number(r["properties"].get("평가단가")) for r in prev_rows}
    for h in holdings:
        try:
            h.price = fetcher.price_krw(h.ticker, h.category)
        except Exception as e:  # 조회 실패 시 직전 평가단가 → 매입가 순으로 대체
            fallback = prev.get(h.key) or h.avg_price
            log(f"[경고] 가격 조회 실패 {h.name}({h.ticker}): {e} → {won(fallback)} 사용")
            h.price = fallback


# ---------------------------------------------------------------- 분류별 비율

def publish_category_chart(holdings: list[Holding], store) -> str:
    """이미지를 새로 만들어 mychart의 같은 경로에 덮어쓰고, 실행 시각을 붙인 링크를 돌려준다."""
    rows = aggregate(holdings)  # 평가금액 0원인 분류는 제외
    now = now_kst()
    png = render_png(rows, subtitle=f"{stamp(now)} 기준")
    base = store.upload(png, message=f"Update category ratio {stamp(now)}")
    url = f"{base}?t={now.strftime('%Y%m%d%H%M%S')}"
    log(f"분류별 비율 이미지 업로드: {url}")
    return url


def image_block(url: str) -> dict:
    return {"type": "image", "image": {"type": "external", "external": {"url": url}}}


def image_url(block: dict) -> str:
    img = block.get("image", {})
    return (img.get("external") or img.get("file") or {}).get("url", "")


def update_category_section(n: Notion, page_id: str, blocks: list[dict], url: str) -> None:
    """보유주식 표 아래 '📊 분류별 비율' 섹션. 이미지 블록이 없으면 만들고, 있으면 링크만 바꾼다."""
    ci = next((i for i, b in enumerate(blocks) if b["type"] == "heading_2" and block_text(b).startswith(CATEGORY_HEADING)), None)
    if ci is None:
        hi = next((i for i, b in enumerate(blocks) if b["type"] == "heading_2" and block_text(b).startswith(HOLDING_HEADING)), None)
        ti = find_after(blocks, hi, "table") if hi is not None else None
        if ti is None:
            raise RuntimeError("보유주식 표를 찾지 못해 분류별 비율 섹션을 놓을 위치를 정할 수 없습니다.")
        log("분류별 비율 섹션이 없어 보유주식 표 아래에 새로 만듭니다.")
        n.append(page_id, [heading(2, CATEGORY_HEADING), image_block(url)], after=blocks[ti]["id"])
        return
    ii = find_after(blocks, ci, "image")
    if ii is None:
        log("분류별 비율 제목 아래 이미지가 없어 새로 만듭니다.")
        n.append(page_id, [image_block(url)], after=blocks[ci]["id"])
        return
    if image_url(blocks[ii]) != url:  # 블록은 그대로 두고 링크만 교체
        n.update_block(blocks[ii]["id"], {"image": {"external": {"url": url}}})


# ---------------------------------------------------------------- 추가 블록 3개 (기말 프로젝트)

REBAL_HEADING = "🎯 목표 비중 점검"
PERF_HEADING = "📈 내 수익률 vs 한 종목만 샀다면"
TAX_HEADING = "💸 계좌별 세금 비교"
SECTION_END_TYPES = ("heading_1", "heading_2", "divider", "child_database", "child_page")

REBAL_WHY = ("왜 만들었나: 11강에서 정한 기본 포트폴리오(코스피200 40%·S&P500 30%·나스닥100 30%, 한 상품 50% 이하)를 "
             "내가 잘 지키고 있는지 매번 계산하기 귀찮아서. 리밸런싱은 6개월마다 하고, 그 사이에는 팔지 않고 "
             "다음 달 매수 대상과 수량만 조정하기로 했다.")
PERF_WHY = ("왜 만들었나: 10강에서 개별종목 하나보다 지수 여러 개로 나누는 게 낫다고 배웠는데, 정말 그런지 내 돈으로 확인하고 싶어서. "
            "내가 산 날 같은 금액을 한 ETF에만 넣었다면 어땠을지와 내 실제 수익률을 매일 비교한다.")
TAX_WHY = ("왜 만들었나: 13강을 듣고 코스피200 ETF는 일반계좌, 미국 지수 ETF는 ISA로 나눠 샀다. "
           "이렇게 나눈 게 세금을 실제로 얼마나 줄여 주는지 숫자로 보고 싶어서.")

REBAL_HEADER = ["지수", "종목이름", "목표", "현재", "차이", "상태", "다음 매수", "매수 후"]
PERF_HEADER = ["시나리오", "투자원금", "평가금액", "수익률", "최저 수익률", "내 실제와 차이"]
TAX_HEADER = ["계좌", "종목이름", "매입금액", "평가금액", "수익", "지금 팔면 세금", f"목표 {ins.GOAL_RATE:g}% 때 세금"]


def quote(text: str) -> dict:
    return {"type": "quote", "quote": {"rich_text": rt(text)}}


def color_of(x: float) -> str | None:
    r = round_half_up(x, 2)
    return "red" if r > 0 else "blue" if r < 0 else None


def rebal_rows(rb) -> list[list[list[dict]]]:
    out = []
    for r in rb.rows:
        st_color = None if r.status.startswith("✅") else "red" if r.status.startswith("🚨") else "orange"
        out.append([cell(r.label), cell(r.name), cell(f"{r.target:.0f}%"), cell(f"{r.now:.1f}%"),
                    cell(f"{r.gap:+.1f}%p", color_of(r.gap)), cell(r.status, st_color),
                    cell(f"{r.buy_qty}주" if r.buy_qty else "-"), cell(f"{r.after:.1f}%")])
    return out


def perf_rows(p) -> list[list[list[dict]]]:
    out = []
    for s in [p.mine] + p.others:
        diff = "기준" if s is p.mine else f"{s.rate - p.mine.rate:+.2f}%p"
        out.append([cell(s.name), cell(won(s.invested)), cell(won(s.value)),
                    cell(pct(s.rate), color_of(s.rate)), cell(pct(s.worst), color_of(s.worst)),
                    cell(diff, None if s is p.mine else color_of(s.rate - p.mine.rate))])
    return out


def tax_rows(tr) -> list[list[list[dict]]]:
    out = [[cell(r.account), cell(r.name), cell(won(r.cost)), cell(won(r.value)),
            cell(signed_won(r.profit), color_of(r.profit)), cell(won(r.tax_now)), cell(won(r.tax_goal))]
           for r in tr.rows]
    out.append([cell("비교"), cell("ISA 종목을 일반계좌에서 샀다면"), cell(""), cell(""), cell(""),
                cell(won(tr.isa_as_general_now)), cell(won(tr.isa_as_general_goal))])
    out.append([cell("절약"), cell("ISA로 아낀 세금"), cell(""), cell(""), cell(""),
                cell(won(tr.saved_now), "red" if round_half_up(tr.saved_now) > 0 else None),
                cell(won(tr.saved_goal), "red" if round_half_up(tr.saved_goal) > 0 else None)])
    return out


def section_end(blocks: list[dict], start: int) -> int:
    j = start
    while j + 1 < len(blocks) and blocks[j + 1]["type"] not in SECTION_END_TYPES:
        j += 1
    return j


def find_heading(blocks: list[dict], text: str) -> int | None:
    return next((i for i, b in enumerate(blocks) if b["type"] == "heading_2" and block_text(b).startswith(text)), None)


def update_section(n: Notion, page_id: str, heading_text: str, after_heading: str | tuple, why: str,
                   summary: str, header: list[str], rows: list, url: str | None) -> None:
    """제목 → 인용(왜 만들었나, 처음 한 번만 쓰고 이후 건드리지 않음) → 결과 문단 → 표 → 이미지.
    섹션이 없으면 after_heading 섹션 끝에 만들고, 있으면 글·표 행·이미지 링크만 갱신한다."""
    blocks = n.children(page_id)
    hi = find_heading(blocks, heading_text)
    if hi is None:
        cands = (after_heading,) if isinstance(after_heading, str) else after_heading
        pi = next((i for i in (find_heading(blocks, a) for a in cands) if i is not None), None)
        if pi is None:
            raise RuntimeError(f"'{cands[0]}' 섹션을 찾지 못해 '{heading_text}' 섹션을 놓을 위치를 정할 수 없습니다.")
        new = [heading(2, heading_text), quote(why), paragraph(summary), table_block(header, rows)]
        if url:
            new.append(image_block(url))
        log(f"'{heading_text}' 섹션을 새로 만듭니다.")
        n.append(page_id, new, after=blocks[section_end(blocks, pi)]["id"])
        return
    cursor = blocks[hi]["id"]
    qi = find_after(blocks, hi, "quote")
    if qi is None:
        n.append(page_id, [quote(why)], after=cursor)
        blocks = n.children(page_id)
        hi = find_heading(blocks, heading_text)
        qi = find_after(blocks, hi, "quote")
    cursor = blocks[qi]["id"]
    pi = find_after(blocks, qi, "paragraph")
    if pi is None:
        n.append(page_id, [paragraph(summary)], after=cursor)
        blocks = n.children(page_id)
        hi = find_heading(blocks, heading_text)
        pi = find_after(blocks, find_after(blocks, hi, "quote"), "paragraph")
    else:
        set_text(n, blocks[pi], summary)
    cursor = blocks[pi]["id"]
    ti = find_after(blocks, pi, "table")
    if ti is None:
        n.append(page_id, [table_block(header, rows)], after=cursor)
        blocks = n.children(page_id)
        hi = find_heading(blocks, heading_text)
        ti = find_after(blocks, hi, "table")
    else:
        head = n.children(blocks[ti]["id"])[:1]
        if head and [plain(c) for c in head[0]["table_row"]["cells"]] != header:
            n.update_block(head[0]["id"], {"table_row": {"cells": [cell(h) for h in header]}})
        sync_table_rows(n, blocks[ti]["id"], rows)
    if url:
        ii = find_after(blocks, ti, "image")
        if ii is None:
            n.append(page_id, [image_block(url)], after=blocks[ti]["id"])
        elif image_url(blocks[ii]) != url:
            n.update_block(blocks[ii]["id"], {"image": {"external": {"url": url}}})


def publish_png(store, png: bytes, path: str, what: str) -> str | None:
    if store is None:
        return None
    now = now_kst()
    base = store.upload(png, message=f"Update {what} {stamp(now)}", path=path)
    return f"{base}?t={now.strftime('%Y%m%d%H%M%S')}"


LAST_CLOSES: dict = {}  # 일기 스냅샷 이미지에 다시 쓰려고 보관


def compute_insights(holdings: list[Holding], trades: list[Trade], fetcher: PriceFetcher):
    rb = ins.rebalance(holdings, trades)
    tr = ins.tax_report(trades, holdings)
    perf = None
    valid = [t for t in trades if t.qty and t.price is not None]
    if valid:
        start = min(t.date for t in valid)
        closes, cats = {}, {}
        for t in valid:
            cats.setdefault(t.key, t.category)
        for k, c in cats.items():
            try:
                closes[k] = fetcher.history_krw(k, c, start)
            except Exception as e:
                log(f"[경고] 가격 기록 조회 실패 {k}: {e}")
        if closes:
            perf = ins.performance(valid, closes)
        LAST_CLOSES.clear()
        LAST_CLOSES.update(closes)
    return rb, perf, tr


def snapshot_holdings(trades: list[Trade], day: date, closes: dict) -> list[Holding]:
    """day 종가 기준 보유주식 (그날까지의 매매만 반영)."""
    hs = compute_holdings([t for t in trades if t.date <= day], warn=lambda _m: None)
    for h in hs:
        c = closes.get(h.key) or {}
        ks = [k for k in c if k <= day]
        h.price = c[max(ks)] if ks else h.avg_price
    return hs


def publish_snapshots(diaries: list[Diary], trades: list[Trade], closes: dict, store) -> None:
    """매매일기마다 그날 종가 기준 분류별 비율 이미지를 mychart/snapshots/에 한 번만 올린다 (과거 기록이라 고정)."""
    if store is None or not closes:
        return
    for d in diaries:
        path = f"snapshots/category-{d.date.isoformat()}.png"
        if store.exists(path):
            continue
        rows = aggregate(snapshot_holdings(trades, d.date, closes))
        png = render_png(rows, subtitle=f"{d.date:%Y.%m.%d} 종가 기준 스냅샷")
        store.upload(png, message=f"Add snapshot {d.date.isoformat()}", path=path)
        log(f"스냅샷 이미지 업로드: {path}")


def update_insights(n: Notion, page_id: str, holdings: list[Holding], trades: list[Trade],
                    fetcher: PriceFetcher, store) -> None:
    rb, perf, tr = compute_insights(holdings, trades, fetcher)
    sub = f"{stamp()} 기준"
    url = publish_png(store, ins.render_rebalance(rb, sub), "rebalance.png", "rebalance")
    update_section(n, page_id, REBAL_HEADING, (CATEGORY_HEADING, HOLDING_HEADING), REBAL_WHY,
                   ins.rebalance_summary(rb), REBAL_HEADER, rebal_rows(rb), url)
    if perf is not None:
        url = publish_png(store, ins.render_performance(perf, sub), "performance.png", "performance")
        update_section(n, page_id, PERF_HEADING, REBAL_HEADING, PERF_WHY,
                       ins.performance_summary(perf), PERF_HEADER, perf_rows(perf), url)
    else:
        log("[경고] 가격 기록이 없어 수익률 비교 섹션을 건너뜁니다.")
    update_section(n, page_id, TAX_HEADING, (PERF_HEADING, REBAL_HEADING), TAX_WHY, ins.tax_summary(tr), TAX_HEADER, tax_rows(tr), None)


# ---------------------------------------------------------------- main

def child_databases(blocks: list[dict]) -> dict[str, dict]:
    return {b["child_database"]["title"]: b for b in blocks if b["type"] == "child_database"}


class ChartError(RuntimeError):
    pass


def run(n: Notion, page_id: str, fetcher: PriceFetcher, dry_run: bool = False,
        chart_store=None) -> list[Holding]:
    blocks = n.children(page_id)
    dbs = child_databases(blocks)
    for need in (DIARY_DB_TITLE, TRADE_DB_TITLE):
        if need not in dbs:
            raise RuntimeError(f"My Trading Log 페이지 아래에 '{need}' 데이터베이스가 없습니다.")

    # 1) 읽기 전용 데이터베이스 읽기
    diaries = read_diaries(n.query(dbs[DIARY_DB_TITLE]["id"]))
    trades = read_trades(n.query(dbs[TRADE_DB_TITLE]["id"]))
    log(f"매매일기 {len(diaries)}건, 매매일지 {len(trades)}건 읽음")

    # 2) 보유주식 재계산 + 3) 가격 조회
    holdings = compute_holdings(trades, warn=log)
    prev_rows = n.query(dbs[HOLDING_DB_TITLE]["id"]) if HOLDING_DB_TITLE in dbs else []
    attach_prices(holdings, prev_rows, fetcher)
    for h in holdings:
        log(f"  {h.name}({h.ticker}) {qty_str(h.qty)} 매입가 {won(h.avg_price)} 평가단가 {won(h.price)} "
            f"평가금액 {won(h.value)} 수익 {signed_won(h.profit)} ({pct(h.profit_rate)})")
    if dry_run:
        s = summarize(holdings)
        log(f"[dry-run] 총평가금액 {won(s.total_value)} 총수익 {signed_won(s.total_profit)} 총수익률 {pct(s.total_rate)}")
        for r in aggregate(holdings):
            log(f"[dry-run] 분류별 비율 {r.category}: {won(r.value)} ({r.ratio:.1f}%)")
        rb, perf, tr = compute_insights(holdings, trades, fetcher)
        log("[dry-run] " + ins.rebalance_summary(rb))
        if perf:
            log("[dry-run] " + ins.performance_summary(perf))
        log("[dry-run] " + ins.tax_summary(tr))
        return holdings

    # 4) 보유주식 데이터베이스
    db_id = ensure_holding_db(n, page_id, dbs.get(HOLDING_DB_TITLE))
    sync_holding_db(n, db_id, holdings, n.query(db_id))

    # 5) 페이지 본문
    update_summary(n, blocks, holdings)
    diary_end = update_latest_diary(n, page_id, blocks, diaries[0] if diaries else None, trades)
    blocks = n.children(page_id)  # 위에서 블록이 추가됐을 수 있으므로 다시 읽기
    more = next((b for b in blocks if b["type"] == "child_page" and b["child_page"]["title"].strip().lower().startswith(MORE_PAGE_TITLE)), None)
    anchor = more["id"] if more else diary_end
    update_holding_section(n, page_id, blocks, holdings, anchor)

    # 6) 분류별 비율: 이미지 생성 → mychart에 덮어쓰기 → 보유주식 표 아래 이미지 블록 갱신
    chart_error = None
    if chart_store is None:
        log("[경고] GH_CHART_TOKEN이 없어 분류별 비율 이미지를 건너뜁니다.")
    else:
        try:
            url = publish_category_chart(holdings, chart_store)
            update_category_section(n, page_id, n.children(page_id), url)
        except Exception as e:  # 이미지 실패가 나머지 갱신을 막지 않도록 하고, 실행은 실패로 표시
            chart_error = e
            log(f"[오류] 분류별 비율 갱신 실패: {e}")

    # 7) 추가 블록 3개: 목표 비중 점검 · 수익률 비교 · 계좌별 세금 (분류별 비율 아래)
    try:
        update_insights(n, page_id, holdings, trades, fetcher, chart_store)
        publish_snapshots(diaries, trades, LAST_CLOSES, chart_store)
    except Exception as e:
        chart_error = chart_error or e
        log(f"[오류] 추가 블록 갱신 실패: {e}")

    if more and UPDATE_MORE_TEXT:
        update_more_page(n, more["id"], diaries, trades)
    elif more:
        log("more 페이지는 매매일기·매매일지 데이터베이스 보기로 운영합니다 (본문은 건드리지 않음).")
    else:
        log("[경고] 'more' 하위 페이지가 없어 건너뜁니다.")
    if chart_error:
        raise ChartError(str(chart_error))
    log("완료")
    return holdings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="계산 결과만 출력하고 Notion에 쓰지 않음")
    args = ap.parse_args()
    # 붙여넣을 때 섞인 앞뒤 공백·줄바꿈은 제거한다 (헤더에 들어가면 요청이 거부됨)
    token = (os.environ.get("NOTION_TOKEN") or "").strip()
    if not token:
        print("NOTION_TOKEN 환경 변수가 없습니다(GitHub Secrets에 NOTION_TOKEN으로 등록).", file=sys.stderr)
        return 1
    page_id = (os.environ.get("NOTION_PAGE_ID") or "").strip() or DEFAULT_PAGE_ID

    chart_store = None
    chart_token = (os.environ.get("GH_CHART_TOKEN") or "").strip()
    if chart_token:
        # 기본값: 이 워크플로우를 실행하는 GitHub 계정의 mychart 저장소
        repo = (os.environ.get("CHART_REPO") or "").strip() or f"{os.environ.get('GITHUB_REPOSITORY_OWNER', '')}/mychart"
        if repo.startswith("/"):
            print("CHART_REPO(예: 계정이름/mychart)를 알 수 없습니다.", file=sys.stderr)
            return 1
        chart_store = GitHubImageStore(chart_token, repo, os.environ.get("CHART_PATH") or CHART_PATH)
    try:
        run(Notion(token), page_id, PriceFetcher(), dry_run=args.dry_run, chart_store=chart_store)
    except ChartError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
