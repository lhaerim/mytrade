"""FinanceDataReader로 최신 가격을 조회한다.

- 국내 종목/ETF(분류: 국내종목, 국내ETF, 국내ETF-해외): 6자리 티커, 원화 가격
- 해외 종목/ETF(분류: 해외종목, 해외ETF): 미국 티커(예: AAPL), 달러 가격을 USD/KRW 환율로 원화 환산
"""

from __future__ import annotations

from datetime import timedelta

from timeutil import now_kst

OVERSEAS = {"해외종목", "해외ETF"}


def _last_close(symbol: str) -> float:
    import FinanceDataReader as fdr  # pip 패키지 이름: finance-datareader

    start = (now_kst() - timedelta(days=14)).strftime("%Y-%m-%d")
    df = fdr.DataReader(symbol, start)
    if df is None or df.empty or "Close" not in df:
        raise ValueError(f"가격 데이터 없음: {symbol}")
    close = df["Close"].dropna()
    if close.empty:
        raise ValueError(f"종가 없음: {symbol}")
    return float(close.iloc[-1])


class PriceFetcher:
    def __init__(self, fetch=_last_close):
        self._fetch = fetch
        self._cache: dict[str, float] = {}

    def _get(self, symbol: str) -> float:
        if symbol not in self._cache:
            self._cache[symbol] = self._fetch(symbol)
        return self._cache[symbol]

    def price_krw(self, ticker: str, category: str) -> float:
        p = self._get(ticker)
        if category in OVERSEAS:
            p *= self._get("USD/KRW")
        return p
