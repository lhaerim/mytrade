"""보유주식 계산 로직 (Notion·네트워크와 무관한 순수 함수).

규칙
- 매수: 이미 보유 중이면 수량을 더하고 매입가를 수량 가중평균으로 재계산, 없으면 새 행 추가
- 매도: 보유수량에서 차감, 0이 되면 행 제거, 매입가는 변경하지 않음
- 평가금액 = 평가단가 × 보유수량
- 수익 = 평가금액 − 매입가 × 보유수량
- 수익률 = 수익 ÷ (매입가 × 보유수량) × 100
- 총수익률 = 총수익 ÷ 총매입금액(매입가 × 보유수량의 합) × 100
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Iterable

BUY = "매수"
SELL = "매도"


@dataclass
class Trade:
    date: date
    name: str
    ticker: str
    side: str  # "매수" | "매도"
    qty: float
    price: float  # 1주당 단가(원)
    category: str = ""
    reason: str = ""
    created_time: str = ""  # 같은 날짜 안에서 입력 순서 정렬용
    page_id: str = ""
    diary_ids: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return (self.ticker or self.name).strip()


@dataclass
class Holding:
    name: str
    ticker: str
    qty: float
    avg_price: float  # 매입가(1주당)
    category: str = ""
    price: float | None = None  # 평가단가(현재 1주당 가격)

    @property
    def key(self) -> str:
        return (self.ticker or self.name).strip()

    @property
    def cost(self) -> float:
        return self.avg_price * self.qty

    @property
    def value(self) -> float:
        p = self.price if self.price is not None else self.avg_price
        return p * self.qty

    @property
    def profit(self) -> float:
        return self.value - self.cost

    @property
    def profit_rate(self) -> float:
        return self.profit / self.cost * 100 if self.cost else 0.0


def sort_trades(trades: Iterable[Trade]) -> list[Trade]:
    return sorted(trades, key=lambda t: (t.date, t.created_time, t.page_id))


def compute_holdings(trades: Iterable[Trade], warn: Callable[[str], None] = print) -> list[Holding]:
    """매매일지 전체를 날짜순으로 다시 적용해 보유주식을 만든다."""
    book: dict[str, Holding] = {}
    for t in sort_trades(trades):
        if t.qty is None or t.qty <= 0:
            warn(f"[건너뜀] 수량이 없거나 0 이하: {t.date} {t.name}")
            continue
        h = book.get(t.key)
        if t.side == BUY:
            if t.price is None:
                warn(f"[건너뜀] 단가 없음: {t.date} {t.name}")
                continue
            if h is None:
                book[t.key] = Holding(t.name, t.ticker, t.qty, float(t.price), t.category)
            else:
                new_qty = h.qty + t.qty
                h.avg_price = (h.avg_price * h.qty + t.price * t.qty) / new_qty
                h.qty = new_qty
                h.name = t.name or h.name
                h.category = t.category or h.category
        elif t.side == SELL:
            if h is None:
                warn(f"[경고] 보유하지 않은 종목 매도: {t.date} {t.name}")
                continue
            if t.qty > h.qty:
                warn(f"[경고] 보유수량({h.qty:g})보다 많은 매도({t.qty:g}): {t.date} {t.name} → 0으로 처리")
            h.qty = max(h.qty - t.qty, 0)
            if h.qty <= 1e-9:
                del book[t.key]
        else:
            warn(f"[건너뜀] 매수/매도 값이 없음: {t.date} {t.name}")
    return list(book.values())


@dataclass
class Summary:
    total_value: float
    total_cost: float

    @property
    def total_profit(self) -> float:
        return self.total_value - self.total_cost

    @property
    def total_rate(self) -> float:
        return self.total_profit / self.total_cost * 100 if self.total_cost else 0.0


def summarize(holdings: Iterable[Holding]) -> Summary:
    hs = list(holdings)
    return Summary(sum(h.value for h in hs), sum(h.cost for h in hs))


# ---------- 반올림·표시 형식 ----------
# 파이썬 round()는 .5를 짝수 쪽으로 보내므로(26912.5 → 26912) 사사오입으로 직접 처리한다.

def round_half_up(x: float, digits: int = 0) -> float:
    q = Decimal(1).scaleb(-digits)
    v = Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP)
    return int(v) if digits == 0 else float(v)


def won(x: float) -> str:
    return f"{round_half_up(x):,}원"


def signed_won(x: float) -> str:
    r = round_half_up(x)
    return f"{'+' if r > 0 else ''}{r:,}원"


def pct(x: float) -> str:
    r = round_half_up(x, 2)
    return f"{'+' if r > 0 else ''}{r:.2f}%"


def qty_str(q: float) -> str:
    return f"{q:g}주"
