"""분류별 비율: 보유주식을 분류별로 합산해 원형 차트와 표를 한 장의 이미지로 그리고,
공개 저장소(mychart)의 같은 경로에 덮어쓴다.

- mytrade (Private): 프로그램 코드와 실행
- mychart (Public) : 차트 이미지만 보관 (매매 데이터 없음)
"""

from __future__ import annotations

import base64
import io
import warnings
from dataclasses import dataclass
from typing import Iterable

import requests

from holdings import Holding, round_half_up, won

# 분류별 고정 색 (차트와 표가 같은 색을 쓴다)
CATEGORY_ORDER = ["국내종목", "국내ETF", "해외종목", "국내ETF-해외", "해외ETF"]
COLORS = {
    "국내종목": "#9C27B0",
    "국내ETF": "#2196F3",
    "해외종목": "#FF9800",
    "국내ETF-해외": "#4CAF50",
    "해외ETF": "#E91E63",
    "기타": "#9E9E9E",
}
FONT_CANDIDATES = ["NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic", "AppleGothic"]


@dataclass
class CategoryRow:
    category: str
    value: float
    ratio: float  # 0~100


def aggregate(holdings: Iterable[Holding]) -> list[CategoryRow]:
    """분류별 평가금액 합산. 평가금액이 0원인 분류는 제외하고 평가금액 큰 순으로 정렬한다."""
    sums: dict[str, float] = {}
    for h in holdings:
        cat = h.category or "기타"
        sums[cat] = sums.get(cat, 0.0) + h.value
    sums = {k: v for k, v in sums.items() if round_half_up(v) > 0}
    total = sum(sums.values())
    rows = [CategoryRow(k, v, v / total * 100 if total else 0.0) for k, v in sums.items()]
    return sorted(rows, key=lambda r: -r.value)


def _korean_font() -> str | None:
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    return next((f for f in FONT_CANDIDATES if f in names), None)


def _tint(hex_color: str, amount: float = 0.82) -> tuple:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    return (r + (1 - r) * amount, g + (1 - g) * amount, b + (1 - b) * amount)


def render_png(rows: list[CategoryRow], subtitle: str = "") -> bytes:
    """왼쪽에 원형 차트, 오른쪽에 분류·평가금액·비율 표를 그린 PNG 한 장."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    font = _korean_font()
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False

    fig, (ax_pie, ax_tbl) = plt.subplots(1, 2, figsize=(11, 4.6), dpi=150,
                                         gridspec_kw={"width_ratios": [1, 1.15]})
    fig.patch.set_facecolor("white")

    if rows:
        colors = [COLORS.get(r.category, COLORS["기타"]) for r in rows]
        ax_pie.pie(
            [r.value for r in rows],
            labels=[r.category for r in rows],
            colors=colors,
            autopct=lambda p: f"{p:.1f}%",
            startangle=90,
            counterclock=False,
            pctdistance=0.68,
            labeldistance=1.08,
            wedgeprops={"edgecolor": "white", "linewidth": 2},
            textprops={"fontsize": 10},
        )
        for t in ax_pie.texts:
            if t.get_text().endswith("%"):
                t.set_color("white")
                t.set_fontweight("bold")
    else:
        ax_pie.text(0.5, 0.5, "보유주식 없음", ha="center", va="center", fontsize=12)
    ax_pie.set_title("보유주식 분류별 비율", fontsize=13, fontweight="bold", pad=12)
    ax_pie.axis("equal")

    ax_tbl.axis("off")
    ax_tbl.set_title("분류별 평가금액", fontsize=13, fontweight="bold", pad=12)
    total = sum(r.value for r in rows)
    body = [[r.category, won(r.value), f"{r.ratio:.1f}%"] for r in rows]
    body.append(["합계", won(total), "100%" if rows else "0%"])
    tbl = ax_tbl.table(cellText=body, colLabels=["분류", "평가금액", "비율"],
                       cellLoc="center", loc="center", colWidths=[0.36, 0.36, 0.22])
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(10.5)
    tbl.scale(1, 1.9)
    for (r, c), cell in tbl.get_celld().items():
        cell.set_edgecolor("#BDBDBD")
        if r == 0:
            cell.set_facecolor("#37474F")
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif r == len(body):  # 합계
            cell.set_facecolor("#EEEEEE")
            cell.get_text().set_fontweight("bold")
        else:
            cell.set_facecolor(_tint(COLORS.get(rows[r - 1].category, COLORS["기타"])))

    if subtitle:
        fig.text(0.99, 0.015, subtitle, ha="right", va="bottom", fontsize=8.5, color="#757575")
    with warnings.catch_warnings():  # 보유주식이 없을 때의 여백 경고는 무시
        warnings.simplefilter("ignore")
        fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


class GitHubImageStore:
    """공개 저장소의 한 파일 경로에 이미지를 덮어쓴다 (GitHub Contents API)."""

    API = "https://api.github.com"

    def __init__(self, token: str, repo: str, path: str = "category-ratio.png", timeout: int = 30):
        self.repo = repo  # "owner/mychart"
        self.path = path
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self.timeout = timeout

    def _url(self, suffix: str = "") -> str:
        return f"{self.API}/repos/{self.repo}{suffix}"

    def default_branch(self) -> str:
        r = self.s.get(self._url(), timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"mychart 저장소 조회 실패 {r.status_code}: {r.text[:300]}")
        return r.json().get("default_branch") or "main"

    def exists(self, path: str) -> bool:
        r = self.s.get(self._url(f"/contents/{path}"), timeout=self.timeout)
        return r.status_code == 200

    def upload(self, png: bytes, message: str, path: str | None = None) -> str:
        """같은 경로에 덮어쓰고, 공개(raw) 링크를 돌려준다."""
        path = path or self.path
        branch = self.default_branch()
        contents = self._url(f"/contents/{path}")
        sha, empty_repo = None, False
        r = self.s.get(contents, params={"ref": branch}, timeout=self.timeout)
        if r.status_code == 200:
            sha = r.json().get("sha")
        elif r.status_code == 409:  # 커밋이 하나도 없는 새 저장소
            empty_repo = True
        elif r.status_code != 404:  # 404: 아직 파일 없음
            raise RuntimeError(f"mychart 파일 조회 실패 {r.status_code}: {r.text[:300]}")
        body = {"message": message, "content": base64.b64encode(png).decode()}
        if not empty_repo:  # 빈 저장소는 첫 커밋이 기본 브랜치로 만들어지므로 브랜치를 지정하지 않는다
            body["branch"] = branch
        if sha:
            body["sha"] = sha
        r = self.s.put(contents, json=body, timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"mychart 업로드 실패 {r.status_code}: {r.text[:300]}")
        return f"https://raw.githubusercontent.com/{self.repo}/{branch}/{path}"
