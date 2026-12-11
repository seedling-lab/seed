"""관찰·매매 가능 성과(합성 자료)."""
import numpy as np
import pandas as pd

from seed.quant import track_trade


def mk():
    d = [f"2026-12-0{i}" for i in range(1, 6)]
    cols = [f"{i:06d}" for i in range(60)]
    C = pd.DataFrame(100.0, index=d, columns=cols)
    O = pd.DataFrame(100.0, index=d, columns=cols)
    C.iloc[-1, :] = 110.0          # 전체 +10%
    C.iloc[-1, 0] = 121.0          # 선정 종목 0: +21%
    O.iloc[1, 0] = 110.0           # 다음 날 시가 110 → 121 = +10%
    U = pd.DataFrame(True, index=d, columns=cols)
    U.iloc[:, 55:] = False         # 유동성 미통과 5개(비교 대상에서 빠짐)
    C.iloc[-1, 55:] = 300.0
    log = pd.DataFrame({"date": [d[0], d[0]], "code": [cols[0], cols[1]], "kind": "pick"})
    return C, O, U, log


def test_values():
    C, O, U, log = mk()
    r = track_trade(log, C, O, U, cost=0.3)
    assert len(r) == 1
    x = r[0]
    assert abs(x["obs_mine"] - 15.5) < 1e-9                 # (21+10)/2
    assert abs(x["obs_all"] - (21 + 10 * 54) / 55) < 1e-9   # 유동성 통과 55개만
    assert abs(x["trd_mine"] - (10 + 10) / 2 + 0.3) < 1e-9
    assert x["trd_days"] == x["days"] - 1 and x["trd_miss"] == 0


def test_missing_open_and_none():
    C, O, U, log = mk()
    O.iloc[1, 1] = np.nan          # 거래정지 등
    x = track_trade(log, C, O, U)[0]
    assert x["trd_n"] == 1 and x["trd_miss"] == 1
    assert track_trade(log, C, None, U) == []
    assert track_trade(pd.DataFrame(), C, O, U) == []
