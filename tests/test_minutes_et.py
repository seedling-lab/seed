import pandas as pd

from seed.minutes_et import eastern, season
from datetime import date


def test_season():
    assert season(date(2026, 7, 15)) == "여름" and season(date(2026, 1, 15)) == "겨울"
    assert season(date(2026, 3, 9)) == "전환" and season(date(2026, 11, 2)) == "전환"


def test_winter_regular_open_and_close():
    # 겨울: 뉴욕 09:30 = 한국 23:30(같은 날), 뉴욕 10:00 = 한국 00:00(다음 날)
    r = eastern(pd.Series(["2026-01-14", "2026-01-15"]), pd.Series(["233000", "000000"]))
    assert list(r) == [pd.Timestamp("2026-01-14 09:30"), pd.Timestamp("2026-01-14 10:00")]


def test_summer_zero_hour_gets_next_day_and_clock_minus_14h():
    # 여름: 라벨 한국 23:30(D) = 뉴욕 D 09:30, 라벨 00:00(D, 날짜가 하루 앞섬) = 뉴욕 D 10:00
    r = eastern(pd.Series(["2026-07-14", "2026-07-14", "2026-07-15"]), pd.Series(["233000", "000000", "050000"]))
    assert list(r) == [pd.Timestamp("2026-07-14 09:30"), pd.Timestamp("2026-07-14 10:00"), pd.Timestamp("2026-07-14 15:00")]
    assert eastern(pd.Series(["2026-03-09"]), pd.Series(["010000"])).isna().all()
