"""기말 프로젝트 추가 블록 3개 (분류별 비율 아래).

① 🎯 목표 비중 점검 (11강 기본 포트폴리오 40:30:30, 한 상품 50% 이하)
② 📈 내 수익률 vs 한 종목만 샀다면 (같은 날 같은 돈을 한 ETF에만 넣었을 때와 비교)
③ 💸 계좌별 세금 비교 (13강 종목별 사용계좌: ISA vs 일반계좌, 지금 팔 때·목표 8% 달성 때)

모두 Notion·네트워크와 무관한 순수 계산과 그림 그리기만 한다.
"""

from __future__ import annotations

import io
import math
import warnings
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from holdings import BUY, SELL, Holding, Trade, compute_holdings, round_half_up, sort_trades

# ---------------------------------------------------------------- 내 투자 규칙 (매매일기에 적은 내용)

# 11강 기본 포트폴리오: 코스피200 40%, S&P500 30%, 나스닥100 30%
TARGETS: dict[str, tuple[str, float]] = {
    "102110": ("코스피200", 40.0),
    "360750": ("S&P500", 30.0),
    "367380": ("나스닥100", 30.0),
}
MAX_WEIGHT = 50.0        # 한 상품이 50%를 넘지 않기
BAND = 5.0               # 목표와 5%p 넘게 벌어지면 다음 매수에서 조정
MONTHLY_BUDGET = 280_000  # 9강 가계부: 잉여자금 30만원 − 청약 2만원
REBALANCE_MONTHS = 6     # 리밸런싱은 6개월마다
GOAL_RATE = 8.0          # 목표수익률 연 8% (10강)

ISA = "ISA"
GENERAL = "일반계좌"
ISA_TAX_FREE = 2_000_000  # 일반형 비과세 한도
ISA_RATE = 0.099
DIVIDEND_RATE = 0.154     # 일반계좌의 국내상장 해외ETF 매매차익(배당소득세)
OVERSEAS_RATE = 0.22      # 해외 직접투자 양도소득세
OVERSEAS_DEDUCTION = 2_500_000

PALETTE = {"target": "#B0BEC5", "now": "#1E88E5", "after": "#43A047",
           "mine": "#D81B60", "others": ["#1E88E5", "#FB8C00", "#43A047", "#8E24AA", "#6D4C41"]}


def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from category_chart import _korean_font

    font = _korean_font()
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _png(fig, subtitle: str) -> bytes:
    if subtitle:
        fig.text(0.99, 0.012, subtitle, ha="right", va="bottom", fontsize=8.5, color="#757575")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fig.tight_layout(rect=(0, 0.03, 1, 1))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    import matplotlib.pyplot as plt

    plt.close(fig)
    return buf.getvalue()


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    last = [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return date(y, m, min(d.day, last))


# ================================================================ ① 목표 비중 점검

@dataclass
class WeightRow:
    label: str
    name: str
    ticker: str
    price: float
    value: float
    target: float      # %
    now: float         # %
    buy_qty: int = 0
    after: float = 0.0  # 다음 매수 후 %

    @property
    def gap(self) -> float:
        return self.now - self.target

    @property
    def status(self) -> str:
        if self.now > MAX_WEIGHT:
            return "🚨 50% 초과"
        if self.gap < -BAND:
            return "⬆️ 부족"
        if self.gap > BAND:
            return "⬇️ 초과"
        return "✅ 적정"


@dataclass
class Rebalance:
    rows: list[WeightRow]
    total: float
    budget: float
    spent: float
    next_check: date | None

    @property
    def max_row(self) -> WeightRow | None:
        return max(self.rows, key=lambda r: r.now) if self.rows else None


def rebalance(holdings: list[Holding], trades: list[Trade], budget: float = MONTHLY_BUDGET) -> Rebalance:
    rows: list[WeightRow] = []
    for h in holdings:
        label, target = TARGETS.get(h.ticker, (h.name, 0.0))
        price = h.price if h.price is not None else h.avg_price
        rows.append(WeightRow(label, h.name, h.ticker, price, h.value, target, 0.0))
    total = sum(r.value for r in rows)
    for r in rows:
        r.now = r.value / total * 100 if total else 0.0

    # 다음 정기 매수: 1주씩, 목표 금액과의 차이(제곱합)를 가장 많이 줄이는 종목을 고른다 (예산 안에서)
    final_total = total + budget
    planned = {r.ticker: r.value for r in rows}
    left = budget
    while True:
        cands = [r for r in rows if r.target > 0 and 0 < r.price <= left]
        if not cands:
            break
        best = max(cands, key=lambda r: (final_total * r.target / 100 - planned[r.ticker]) - r.price / 2)
        best.buy_qty += 1
        planned[best.ticker] += best.price
        left -= best.price
    after_total = sum(planned.values())
    for r in rows:
        r.after = planned[r.ticker] / after_total * 100 if after_total else 0.0
    rows.sort(key=lambda r: (-r.target, -r.value))

    first = min((t.date for t in trades if t.side == BUY), default=None)
    next_check = None
    if first:
        from timeutil import now_kst

        today = now_kst().date()
        k = 1
        while add_months(first, REBALANCE_MONTHS * k) < today:
            k += 1
        next_check = add_months(first, REBALANCE_MONTHS * k)
    return Rebalance(rows, total, budget, budget - left, next_check)


def rebalance_summary(rb: Rebalance) -> str:
    if not rb.rows:
        return "보유주식이 없어 비중을 계산하지 않았다."
    cap = rb.max_row
    cap_txt = (f"한 상품 50% 이하 규칙 ✅ 지킴 (가장 큰 {cap.label} {cap.now:.1f}%)" if cap.now <= MAX_WEIGHT
               else f"🚨 {cap.label}이 {cap.now:.1f}%로 50%를 넘음")
    off = [r for r in rb.rows if abs(r.gap) > BAND]
    gap_txt = ("모든 종목이 목표 ±5%p 안에 있다" if not off
               else ", ".join(f"{r.label} {r.gap:+.1f}%p" for r in off) + " 벌어져 있다")
    buys = [f"{r.label} {r.buy_qty}주" for r in rb.rows if r.buy_qty]
    buy_txt = (f"다음 달 {round_half_up(rb.budget):,}원은 " + " · ".join(buys)
               + f" 사면 된다(약 {round_half_up(rb.spent):,}원)") if buys else "다음 달 예산으로 살 수 있는 종목이 없다"
    nxt = f" 다음 리밸런싱 점검일: {rb.next_check.isoformat()}." if rb.next_check else ""
    return f"{cap_txt}. {gap_txt}. 팔지 않고 {buy_txt}.{nxt}"


def render_rebalance(rb: Rebalance, subtitle: str = "") -> bytes:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(11, 4.4), dpi=150)
    labels = [r.label for r in rb.rows]
    y = list(range(len(labels)))
    h = 0.26
    series = [("목표", [r.target for r in rb.rows], PALETTE["target"], -h),
              ("현재", [r.now for r in rb.rows], PALETTE["now"], 0),
              ("다음 매수 후", [r.after for r in rb.rows], PALETTE["after"], h)]
    for name, vals, color, off in series:
        bars = ax.barh([v + off for v in y], vals, height=h, color=color, label=name)
        for b, v in zip(bars, vals):
            ax.text(b.get_width() + 0.6, b.get_y() + b.get_height() / 2, f"{v:.1f}%",
                    va="center", fontsize=9, color="#424242")
    ax.axvline(MAX_WEIGHT, color="#E53935", ls="--", lw=1.2)
    ax.text(MAX_WEIGHT + 0.5, 0.98, "상한 50%", color="#E53935", fontsize=9, va="top",
            transform=ax.get_xaxis_transform())
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=11)
    ax.invert_yaxis()
    ax.set_xlim(0, max(60, max([r.now for r in rb.rows] + [0]) + 8))
    ax.set_xlabel("비중(%)")
    ax.set_title("목표 비중(40:30:30) vs 현재 vs 다음 정기 매수 후", fontsize=13, fontweight="bold")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(axis="x", color="#EEEEEE")
    ax.set_axisbelow(True)
    return _png(fig, subtitle)


# ================================================================ ② 내 수익률 vs 한 종목만 샀다면

@dataclass
class Scenario:
    name: str
    dates: list[date]
    rates: list[float]   # 투자원금 대비 수익률(%)
    value: float         # 마지막 평가금액
    invested: float      # 들어간 돈(매수 합계)

    @property
    def rate(self) -> float:
        return self.rates[-1] if self.rates else 0.0

    @property
    def worst(self) -> float:
        return min(self.rates) if self.rates else 0.0


@dataclass
class Performance:
    mine: Scenario
    others: list[Scenario]
    buy_dates: list[date]


def performance(trades: list[Trade], closes: dict[str, dict[date, float]]) -> Performance:
    """closes: 티커 → {날짜: 원화 종가}. 거래일마다 보유수량 × 종가로 평가한다."""
    ts = [t for t in sort_trades(trades) if t.qty and t.price is not None and t.side in (BUY, SELL)]
    if not ts:
        raise ValueError("매매일지가 없어 수익률 추이를 계산할 수 없습니다.")
    start = ts[0].date
    days = sorted({d for c in closes.values() for d in c if d >= start})
    if not days:
        raise ValueError("가격 기록이 없습니다.")

    def close_on(tk: str, d: date) -> float | None:
        c = closes.get(tk) or {}
        ks = [k for k in c if k <= d]
        return c[max(ks)] if ks else None

    names = {}
    for t in ts:
        names.setdefault(t.key, t.name)

    def run(convert_to: str | None) -> Scenario:
        units: dict[str, float] = {}
        invested = 0.0
        cash = 0.0  # 매도로 돌아온 돈
        out_d, out_r, i, value = [], [], 0, 0.0
        for d in days:
            while i < len(ts) and ts[i].date <= d:
                t = ts[i]
                amount = t.qty * t.price
                tk = convert_to or t.key
                px = t.price if convert_to is None else close_on(convert_to, t.date)
                if t.side == BUY:
                    invested += amount
                    units[tk] = units.get(tk, 0.0) + (amount / px if convert_to else t.qty)
                else:
                    sell_units = amount / px if convert_to else t.qty
                    units[tk] = max(units.get(tk, 0.0) - sell_units, 0.0)
                    cash += amount
                i += 1
            value = sum(u * (close_on(k, d) or 0.0) for k, u in units.items())
            out_d.append(d)
            out_r.append((value + cash - invested) / invested * 100 if invested else 0.0)
        label = "내 포트폴리오(실제)" if convert_to is None else f"{names.get(convert_to, convert_to)}만 샀다면"
        return Scenario(label, out_d, out_r, value + cash, invested)

    mine = run(None)
    others = [run(tk) for tk in sorted(names) if closes.get(tk)]
    return Performance(mine, others, sorted({t.date for t in ts if t.side == BUY}))


def performance_summary(p: Performance) -> str:
    best = max(p.others, key=lambda s: s.rate, default=None)
    worst = min(p.others, key=lambda s: s.rate, default=None)
    txt = (f"첫 투자({p.mine.dates[0].isoformat()}) 이후 내 수익률은 {p.mine.rate:+.2f}%, "
           f"가장 많이 빠졌을 때는 {p.mine.worst:+.2f}%였다.")
    if best and worst and best is not worst:
        b, w = best.name.replace("만 샀다면", ""), worst.name.replace("만 샀다면", "")
        txt += (f" 같은 날 같은 돈을 {b} 한 종목에만 넣었다면 {best.rate:+.2f}%, "
                f"{w}에만 넣었다면 {worst.rate:+.2f}%였다.")
        if worst.rate <= p.mine.rate <= best.rate:
            txt += (f" 세 지수로 나눈 덕분에 최고와 최악 사이에 머물렀다. "
                    f"최악({w})보다 {p.mine.rate - worst.rate:.2f}%p 덜 잃은 셈이다 — 10강 분산투자 효과.")
        elif p.mine.rate < worst.rate:
            txt += (" 이번 기간에는 한 종목에만 넣은 경우보다도 낮았다. 비중을 맞추려고 산 종목이 더 많이 빠졌기 때문이다. "
                    "기간이 짧아 결론 내리기 이르니 6개월 리밸런싱 때 다시 비교한다.")
        else:
            txt += " 이번 기간에는 어느 한 종목에만 넣은 경우보다도 높았다."
    return txt


def render_performance(p: Performance, subtitle: str = "") -> bytes:
    plt = _plt()
    fig, ax = plt.subplots(figsize=(11, 4.8), dpi=150)
    for s, color in zip(p.others, PALETTE["others"]):
        ax.plot(s.dates, s.rates, color=color, lw=1.4, alpha=0.85, ls="--", label=f"{s.name} {s.rate:+.1f}%")
    m = p.mine
    ax.plot(m.dates, m.rates, color=PALETTE["mine"], lw=2.8, label=f"{m.name} {m.rate:+.1f}%")
    ax.scatter([m.dates[-1]], [m.rates[-1]], color=PALETTE["mine"], zorder=5)
    ax.axhline(0, color="#616161", lw=1)
    ax.axhline(GOAL_RATE, color="#2E7D32", lw=1, ls=":")
    ax.text(m.dates[0], GOAL_RATE + 0.4, f"목표수익률 {GOAL_RATE:g}%", color="#2E7D32", fontsize=9)
    for d in p.buy_dates:
        ax.axvline(d, color="#BDBDBD", lw=0.8, ls=":")
        ax.text(d, ax.get_ylim()[0], " 매수", rotation=90, va="bottom", fontsize=8, color="#9E9E9E")
    ax.set_ylabel("투자원금 대비 수익률(%)")
    ax.set_title("내 포트폴리오 vs 같은 날 같은 돈을 한 종목에만 넣었다면", fontsize=13, fontweight="bold")
    ax.legend(loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False, fontsize=9.5)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(color="#EEEEEE")
    fig.autofmt_xdate()
    return _png(fig, subtitle)


# ================================================================ ③ 계좌별 세금 비교

def account_of(t: Trade) -> str:
    return ISA if "ISA" in (t.reason or "").upper() else GENERAL


@dataclass
class TaxRow:
    account: str
    name: str
    category: str
    cost: float
    value: float
    tax_now: float = 0.0
    tax_goal: float = 0.0

    @property
    def profit(self) -> float:
        return self.value - self.cost


@dataclass
class TaxReport:
    rows: list[TaxRow]
    isa_now: float
    isa_goal: float
    isa_as_general_now: float
    isa_as_general_goal: float
    isa_profit: float

    @property
    def saved_now(self) -> float:
        return self.isa_as_general_now - self.isa_now

    @property
    def saved_goal(self) -> float:
        return self.isa_as_general_goal - self.isa_goal

    @property
    def isa_room(self) -> float:
        return max(ISA_TAX_FREE - max(self.isa_profit, 0.0), 0.0)


def general_tax(items: list[tuple[str, float]]) -> list[float]:
    """일반계좌: (분류, 수익) 목록 → 종목별 세금."""
    overseas_gain = sum(g for c, g in items if c in ("해외종목", "해외ETF"))
    overseas_tax = max(overseas_gain - OVERSEAS_DEDUCTION, 0.0) * OVERSEAS_RATE
    out = []
    for c, g in items:
        if c == "국내ETF-해외":
            out.append(max(g, 0.0) * DIVIDEND_RATE)
        elif c in ("해외종목", "해외ETF"):
            out.append(overseas_tax * (max(g, 0.0) / overseas_gain) if overseas_gain > 0 else 0.0)
        else:  # 국내주식·국내주식형 ETF 매매차익은 비과세
            out.append(0.0)
    return out


def isa_tax(gains: list[float]) -> float:
    """ISA: 손익을 합산(손익통산)한 뒤 200만원 넘는 부분만 9.9%."""
    return max(sum(gains) - ISA_TAX_FREE, 0.0) * ISA_RATE


def _split(rows: list[TaxRow], tax: float, attr: str) -> None:
    pos = sum(max(r.profit if attr == "tax_now" else r.cost * GOAL_RATE / 100, 0) for r in rows)
    for r in rows:
        g = max(r.profit if attr == "tax_now" else r.cost * GOAL_RATE / 100, 0)
        setattr(r, attr, tax * g / pos if pos else 0.0)


def tax_report(trades: list[Trade], holdings: list[Holding]) -> TaxReport:
    price = {h.key: (h.price if h.price is not None else h.avg_price) for h in holdings}
    rows: list[TaxRow] = []
    isa_rows: list[TaxRow] = []
    gen_rows: list[TaxRow] = []
    for acct in (ISA, GENERAL):
        sub = [t for t in trades if account_of(t) == acct]
        for h in compute_holdings(sub, warn=lambda _m: None):
            r = TaxRow(acct, h.name, h.category, h.cost, price.get(h.key, h.avg_price) * h.qty)
            (isa_rows if acct == ISA else gen_rows).append(r)
    # 일반계좌
    for r, t in zip(gen_rows, general_tax([(r.category, r.profit) for r in gen_rows])):
        r.tax_now = t
    for r, t in zip(gen_rows, general_tax([(r.category, r.cost * GOAL_RATE / 100) for r in gen_rows])):
        r.tax_goal = t
    # ISA (손익통산이므로 계좌 전체로 계산 후 이익 비율로 나눠 표시)
    isa_now = isa_tax([r.profit for r in isa_rows])
    isa_goal = isa_tax([r.cost * GOAL_RATE / 100 for r in isa_rows])
    _split(isa_rows, isa_now, "tax_now")
    _split(isa_rows, isa_goal, "tax_goal")
    as_gen_now = sum(general_tax([(r.category, r.profit) for r in isa_rows]))
    as_gen_goal = sum(general_tax([(r.category, r.cost * GOAL_RATE / 100) for r in isa_rows]))
    rows = isa_rows + gen_rows
    return TaxReport(rows, isa_now, isa_goal, as_gen_now, as_gen_goal, sum(r.profit for r in isa_rows))


def tax_summary(tr: TaxReport) -> str:
    if not tr.rows:
        return "보유주식이 없어 세금을 계산하지 않았다."
    now_total = sum(r.tax_now for r in tr.rows)
    goal_total = sum(r.tax_goal for r in tr.rows)
    return (f"지금 전부 판다면 세금은 {round_half_up(now_total):,}원"
            f"{'(손실 중이라 0원)' if round_half_up(now_total) == 0 and sum(r.profit for r in tr.rows) < 0 else ''}, "
            f"목표수익률 {GOAL_RATE:g}%를 달성하면 {round_half_up(goal_total):,}원이다. "
            f"ISA에 넣은 미국 지수 ETF를 일반계좌에서 샀다면 목표 달성 때 {round_half_up(tr.isa_as_general_goal):,}원(15.4%)을 냈을 텐데, "
            f"ISA라서 {round_half_up(tr.isa_goal):,}원, 즉 {round_half_up(tr.saved_goal):,}원을 아낀다. "
            f"ISA 비과세 한도 200만원 중 {round_half_up(tr.isa_room):,}원이 남아 있다. "
            f"코스피200 ETF는 일반계좌에서도 매매차익이 비과세라 일반계좌에 둔다(13강). ※ 매매차익만 단순 계산, 분배금 제외.")
