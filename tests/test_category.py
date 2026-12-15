from datetime import datetime, timedelta

import pytest

import sync_trading_log as S
from category_chart import GitHubImageStore, aggregate, render_png
from holdings import Holding
from notion_api import block_text
from prices import PriceFetcher
from tests.test_current_page import NOW, build_current
from timeutil import KST


class FakeStore:
    repo = "me/mychart"

    def __init__(self, fail=False):
        self.uploads = []
        self.fail = fail

    def exists(self, path):
        return path in getattr(self, "paths", set())

    def upload(self, png, message, path=None):
        self.paths = getattr(self, "paths", set()) | {path or "category-ratio.png"}
        if self.fail:
            raise RuntimeError("403 Resource not accessible by personal access token")
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        self.uploads.append((len(png), message))
        return f"https://raw.githubusercontent.com/me/mychart/main/{path or 'category-ratio.png'}"


@pytest.fixture
def clock(monkeypatch):
    t = [datetime(2026, 12, 3, 14, 30, 0, tzinfo=KST)]

    def now():
        t[0] += timedelta(hours=1)
        return t[0]
    monkeypatch.setattr(S, "now_kst", now)
    return t


def H(name, cat, qty, price, avg=None):
    return Holding(name, name, qty, avg or price, cat, price)


def test_aggregate_sums_by_category_and_drops_zero():
    rows = aggregate([H("A", "국내ETF", 2, 100), H("B", "국내ETF-해외", 3, 100), H("C", "국내ETF-해외", 1, 200),
                      H("D", "해외ETF", 5, 0)])  # 평가금액 0원 → 제외
    assert [(r.category, r.value) for r in rows] == [("국내ETF-해외", 500), ("국내ETF", 200)]
    assert sum(r.ratio for r in rows) == pytest.approx(100)


def test_render_png_is_one_image():
    png = render_png(aggregate([H("A", "국내ETF", 1, 100)]), "sub")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 10_000
    assert render_png([])[:4] == b"\x89PNG"  # 보유주식이 없어도 이미지 생성


def page_types(n, page):
    return [(n.blocks[i]["type"], block_text(n.blocks[i])[:8]) for i in n.kids[page]]


def test_first_run_creates_section_below_holdings_then_only_link_changes(clock):
    n, page, htable = build_current()
    store = FakeStore()
    S.run(n, page, PriceFetcher(fetch=lambda s: NOW[s]), chart_store=store)

    kids = n.kids[page]
    hi = kids.index(htable)
    heading, image = n.blocks[kids[hi + 1]], n.blocks[kids[hi + 2]]
    assert heading["type"] == "heading_2" and block_text(heading) == "📊 분류별 비율"
    assert image["type"] == "image"
    url1 = image["image"]["external"]["url"]
    assert url1 == "https://raw.githubusercontent.com/me/mychart/main/category-ratio.png?t=20261203153000"
    # 섹션은 보유주식 표 바로 아래, 구분선·데이터베이스보다 위
    assert n.blocks[kids[hi + 3]]["type"] == "divider"
    assert [n.blocks[i]["type"] for i in kids[-3:]] == ["child_database"] * 3

    image_id = image["id"]
    n.writes.clear()
    S.run(n, page, PriceFetcher(fetch=lambda s: NOW[s]), chart_store=store)
    assert len(store.uploads) == 2  # 매 실행마다 같은 경로에 새 이미지 덮어쓰기
    assert image_id in n.kids[page] and ("DELETE", f"/blocks/{image_id}") not in n.writes
    url2 = n.blocks[image_id]["image"]["external"]["url"]
    assert url2.endswith("?t=20261203163000") and url2 != url1  # 링크만 실행 시각으로 교체
    # 이미지 링크(+ 분이 바뀌었다면 작성일자 줄) 외에는 바꾸지 않는다(가격 동일)
    assert ("PATCH", f"/blocks/{image_id}") in n.writes
    assert set(n.writes) <= {("PATCH", f"/blocks/{kids[0]}"), ("PATCH", f"/blocks/{image_id}")}


def test_chart_failure_keeps_other_updates_and_fails_run(clock):
    n, page, htable = build_current()
    with pytest.raises(S.ChartError):
        S.run(n, page, PriceFetcher(fetch=lambda s: {**NOW, "102110": 120000}[s]), chart_store=FakeStore(fail=True))
    line2 = block_text(n.blocks[n.kids[page][1]])
    assert "662,740원" in line2  # 보유주식·요약 갱신은 그대로 진행


def test_without_chart_token_section_is_skipped(clock):
    n, page, _ = build_current()
    S.run(n, page, PriceFetcher(fetch=lambda s: NOW[s]), chart_store=None)
    assert all(block_text(n.blocks[i]) != "📊 분류별 비율" for i in n.kids[page])


class FakeResp:
    def __init__(self, code, data=None):
        self.status_code, self._d, self.text = code, data or {}, ""

    def json(self):
        return self._d


class FakeSession:
    def __init__(self, contents_status, sha=None):
        self.headers, self.calls = {}, []
        self.contents_status, self.sha = contents_status, sha

    def get(self, url, params=None, timeout=None):
        self.calls.append(("GET", url, params))
        if url.endswith("/repos/me/mychart"):
            return FakeResp(200, {"default_branch": "main"})
        return FakeResp(self.contents_status, {"sha": self.sha} if self.sha else {})

    def put(self, url, json=None, timeout=None):
        self.calls.append(("PUT", url, json))
        return FakeResp(201, {})


@pytest.mark.parametrize("status,sha,expect_branch", [(409, None, False), (404, None, True), (200, "abc", True)])
def test_github_store_overwrites_same_path(status, sha, expect_branch):
    st = GitHubImageStore("tok", "me/mychart")
    st.s = FakeSession(status, sha)
    url = st.upload(b"\x89PNGdata", "msg")
    assert url == "https://raw.githubusercontent.com/me/mychart/main/category-ratio.png"
    method, put_url, body = st.s.calls[-1]
    assert method == "PUT" and put_url.endswith("/repos/me/mychart/contents/category-ratio.png")
    assert ("branch" in body) == expect_branch
    assert body.get("sha") == sha
