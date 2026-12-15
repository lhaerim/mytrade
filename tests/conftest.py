"""기존 테스트(보유주식·분류별 비율)는 추가 블록 없이 검증하고,
추가 블록은 @pytest.mark.insights 가 붙은 테스트에서만 실행한다."""

import pytest

import sync_trading_log as S


@pytest.fixture(autouse=True)
def _insights_off_by_default(request, monkeypatch):
    if request.node.get_closest_marker("insights") is None:
        monkeypatch.setattr(S, "update_insights", lambda *a, **k: None)
        monkeypatch.setattr(S, "UPDATE_MORE_TEXT", True)  # 예전 방식(more 본문 갱신)도 계속 검증
