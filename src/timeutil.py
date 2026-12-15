"""시간은 모두 한국 표준시(KST, UTC+9) 기준으로 표기한다."""

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), "KST")


def now_kst() -> datetime:
    return datetime.now(KST)


def stamp(dt: datetime | None = None) -> str:
    dt = (dt or now_kst()).astimezone(KST)
    return dt.strftime("%Y.%m.%d %H:%M (KST)")


WEEKDAYS = "월화수목금토일"


def stamp_long(dt: datetime | None = None) -> str:
    """상단 작성일자용: 2026.12.16 (수) 00:30 KST"""
    dt = (dt or now_kst()).astimezone(KST)
    return f"{dt:%Y.%m.%d} ({WEEKDAYS[dt.weekday()]}) {dt:%H:%M} KST"
