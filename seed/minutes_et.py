"""미국 1분봉의 한국 라벨 → 미국 동부(뉴욕) 시각 바꾸기 (업무 000007 결론, 12-07).

API 가 주는 한국일자·체결시간은 (실측, QQQ·SOXL·SOXS 약 1년):
 · 겨울(미국 표준시): 뉴욕 시각 = 라벨 − 14시간. 날짜는 라벨 그대로.
 · 여름(서머타임):    API 시계가 한 시간 늦고(겨울 시차를 그대로 씀), 한국 0시대 줄의 날짜가 하루 앞서 붙음.
                      → 0시대 줄은 날짜를 하루 뒤로 옮긴 뒤, 뉴욕 시각 = 라벨 − 14시간.
 · 전환 앞뒤(3월·10~11월 초 며칠)는 확인하지 못해 결과가 비어(NaT) 나온다. 쓰지 말 것.
원본 CSV 는 고치지 않는다. 분석할 때 이 함수로 뉴욕 시각 열을 새로 만든다.

  from seed.minutes_et import eastern
  df["뉴욕시각"] = eastern(df["한국일자"], df["체결시간"])
"""
from datetime import date, timedelta

import pandas as pd

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None


def season(d):
    """date → '여름'|'겨울'|'전환'. 전환 = 서머타임 시작·끝 앞뒤 4일."""
    ny = ZoneInfo("America/New_York")
    from datetime import datetime
    def dst(x):
        return datetime(x.year, x.month, x.day, 12, tzinfo=ny).dst() != timedelta(0)
    here = dst(d)
    for k in (-4, -3, -2, -1, 1, 2, 3, 4):
        if dst(d + timedelta(days=k)) != here:
            return "전환"
    return "여름" if here else "겨울"


def eastern(day, hhmmss):
    """한국일자('YYYY-MM-DD' 또는 'YYYYMMDD') 열과 체결시간(HHMMSS) 열 → 뉴욕 시각(naive). 전환 구간은 NaT."""
    d = pd.to_datetime(day.astype(str).str.replace("-", ""), format="%Y%m%d")
    h = hhmmss.astype(str).str.strip().str.zfill(6)
    ts = d + pd.to_timedelta(h.str[:2].astype(int), unit="h") + pd.to_timedelta(h.str[2:4].astype(int), unit="m") \
        + pd.to_timedelta(h.str[4:].astype(int), unit="s")
    seas = d.dt.date.map(season)
    late = (seas == "여름") & (h.str[:2].astype(int) == 0)
    ts = ts + pd.to_timedelta(late.astype(int), unit="D")
    out = ts - pd.Timedelta(hours=14)
    return out.where(seas != "전환")
