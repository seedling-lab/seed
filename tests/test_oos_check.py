"""POSTBOX 000012 기간 나눠 검증: 가짜 패널(2010~)로 끝까지 돌려 기간 경계·고정 선택·판정 문구를 확인."""
import json

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyarrow")
from seed import oos_check as oc  # noqa: E402
from seed import quant  # noqa: E402


def make(tmp_path, n_codes=130):
    rng = np.random.default_rng(5)
    dates = pd.bdate_range("2010-01-01", "2026-11-30").strftime("%Y-%m-%d")
    n = len(dates)
    rows = []
    for k in range(n_codes):
        c = 5000 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, n)))
        o = c * (1 + rng.normal(0, 0.003, n))
        rows.append(pd.DataFrame({"code": f"{k:06d}", "date": dates, "close": c, "open": o,
                                  "value": rng.uniform(2e9, 8e9, n), "frg": 0.0, "ins": 0.0}))
    panel = tmp_path / "p.parquet"
    quant.save_panel(pd.concat(rows, ignore_index=True), str(panel))
    info = tmp_path / "i.csv"
    pd.DataFrame({"code": [f"{k:06d}" for k in range(n_codes)], "shares": 1e6,
                  "ind": [f"I{k % 5}" for k in range(n_codes)]}).to_csv(info, index=False)
    return panel, info


def fake_pit(fin_long, C, MCAP, IND, codes, extra=0):
    rng = np.random.default_rng(7 + extra)
    g = {k: pd.DataFrame(rng.normal(size=C.shape), index=C.index, columns=C.columns)
         for k in ("gpa", "accruals", "asset_growth", "cfo_ev", "f_score")}
    g["sue"] = g["cfo_ev"].where(rng.random(C.shape) < 0.5)
    return g


def test_end_to_end(tmp_path, monkeypatch):
    panel, info = make(tmp_path)
    monkeypatch.setattr(oc, "pit_factors", fake_pit)
    monkeypatch.setattr(oc, "load_fin_long", lambda *a, **k: None)
    monkeypatch.setattr(oc, "fin_codes_from_index", lambda p: {"I9"})
    res = oc.run(str(panel), str(info), "fin", "idx", str(tmp_path / "o"), {"commit": "abc"})
    A = res["A"]
    v = A[A["유효"] == 1]
    assert len(v) > 50
    assert v["신호일"].min() >= oc.BACK_START and v["청산일"].max() <= oc.BACK_END
    assert (v["진입일"] > v["신호일"]).all()                         # 다음 거래일 진입
    assert np.allclose(v["e"], v["a"] - v["b"] - 0.30)
    fr = json.loads((tmp_path / "o" / "앞판정.json").read_text(encoding="utf-8"))
    assert fr["기간"][1] < "2018-12-31" and "fip" in fr["판정"]
    md = res["md"]
    assert res["final"] in md and "표 A" in md and "표 B" in md and "표 D" in md
    assert res["final"] in ("근거 부족", "쓸 만함(현재 자료·가정 범위)")
    assert res["full"]["n"] > res["S"]["A 주 시험 익일 종가"]["n"]  # 전기간 재현 회차가 더 많음


def test_verdict_rules():
    ok, f = oc.verdict({"e": 0.30, "hit": 55.0, "recent": 0.01})
    assert ok == [True, True, True] and f.startswith("쓸 만함")
    ok, f = oc.verdict({"e": 0.31, "hit": 60.0, "recent": 0.0})   # 0 은 통과 아님
    assert ok[2] is False and f == "근거 부족"
    ok, f = oc.verdict({"e": 0.5, "hit": 60.0, "recent": None})   # 최근 구간 없음 → 판정불가
    assert ok[2] is None and f == "근거 부족"
