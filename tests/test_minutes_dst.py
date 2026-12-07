import pandas as pd

from seed import minutes_dst
from seed.minutes_dst import season_of, sessions, shifted_ts, to_et
from datetime import date


def _mins(rows):
    return pd.DataFrame(rows, columns=["d", "h", "o", "hi", "lo", "c", "v"])


def test_shift_moves_early_hours_to_next_day():
    d, h = pd.Series(["2026-07-01", "2026-07-01"]), pd.Series(["005900", "010000"])
    assert list(shifted_ts(d, h, 0).dt.day) == [1, 1]
    assert list(shifted_ts(d, h, 1).dt.day) == [2, 1]   # 00시대만 하루 뒤로


def test_et_conversion_follows_dst():
    s = pd.to_datetime(pd.Series(["2026-07-01 22:30:00", "2026-01-05 23:30:00"]))
    et = to_et(s)
    assert [(t.hour, t.minute) for t in et] == [(9, 30), (9, 30)]


def test_season_edges():
    assert season_of(date(2026, 7, 1)) == "여름"
    assert season_of(date(2026, 1, 5)) == "겨울"
    assert season_of(date(2026, 3, 8)) == "전환"


def test_sessions_group_one_regular_day():
    # 여름 한 세션: 한국 22:30(미국 09:30)부터 390분. 라벨은 한국일자·시각 그대로.
    idx = pd.date_range("2026-07-01 22:30", periods=390, freq="min")
    rows = [[t.strftime("%Y-%m-%d"), t.strftime("%H%M%S"), 10, 11, 9, 10, 100] for t in idx]
    g = sessions(_mins(rows).assign(**{c: lambda x, c=c: pd.to_numeric(x[c]) for c in ["o", "hi", "lo", "c", "v"]}), 0, False)
    assert len(g) == 1 and g.iloc[0]["n"] == 390 and g.iloc[0]["v"] == 39000


def test_offset_scan_finds_zero_offset():
    import datetime as dt
    import pandas as pd
    days = [d for d in (dt.date(2026, 7, 1) + dt.timedelta(days=i) for i in range(10)) if d.weekday() < 5]
    cl = [100 + 3 * i for i in range(len(days))]
    daily = pd.DataFrame({"o": 100.0, "hi": [c + 1 for c in cl], "lo": [c - 1 for c in cl], "c": cl, "v": 1000.0}, index=days)
    sess = daily.assign(v=500.0)
    res, n, vr = minutes_dst.offset_scan(sess, daily)
    assert n == len(days) and res[0][0] == 100 and res[1][0] == 0 and res[-1][0] == 0 and vr == 0.5
