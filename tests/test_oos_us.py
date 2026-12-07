"""POSTBOX 000013 미국 기간 나눠 검증: 가짜 패널(2015~)로 끝까지 돌려 경계·결측 규칙·판정 문구를 확인."""
import json

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyarrow")
from seed import oos_us as ou  # noqa: E402
from seed import quant  # noqa: E402


def make(tmp_path, n_codes=140, hole=None):
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2015-06-01", "2026-11-30").strftime("%Y-%m-%d")
    n = len(dates)
    rows = []
    for k in range(n_codes):
        c = 40 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, n)))
        o = c * (1 + rng.normal(0, 0.003, n))
        d = pd.DataFrame({"code": f"S{k:04d}", "date": dates, "close": c, "open": o,
                          "value": rng.uniform(2e7, 9e7, n)})
        if hole is not None and k == 0:
            d = d[d["date"] != hole]
        rows.append(d)
    panel = tmp_path / "p.parquet"
    quant.save_panel(pd.concat(rows, ignore_index=True), str(panel))
    info = tmp_path / "i.csv"
    pd.DataFrame({"code": [f"S{k:04d}" for k in range(n_codes)], "shares": 1e6,
                  "ind": [f"I{k % 6}" for k in range(n_codes)]}).to_csv(info, index=False)
    return panel, info


def test_end_to_end(tmp_path):
    panel, info = make(tmp_path)
    res = ou.run(str(panel), str(info), str(tmp_path / "o"), {"commit": "abc"})
    A = res["A"]
    v = A[A["valid_complete"] == 1]
    assert len(v) > 40
    assert v["신호일"].min() >= ou.BACK_START and v["청산일"].max() <= ou.BACK_END
    assert (v["진입일"] > v["신호일"]).all()
    assert np.allclose(v["e"], v["a"] - v["b"] - 0.30)
    assert (v["선택결측"] == 0).all() and (v["전체결측"] == 0).all()
    fr = json.loads((tmp_path / "o" / "앞판정.json").read_text(encoding="utf-8"))
    assert fr["기간"][0] >= ou.FRONT_START and fr["기간"][1] <= ou.FRONT_END
    assert len(fr["판정"]) == 18 and "mom" in fr["판정"] and "resmom" in fr["판정"]
    md = res["md"]
    for t in ("표 A", "표 B", "표 D", res["final"], "walk_forward"):
        assert t in md
    assert res["full"]["A 기존 같은 날 종가(전기간)"]["n"] > res["S"]["A 익일 종가 (공식)"]["n"]
    s = res["S"]
    assert np.isclose(s["A 비용 0.8%"]["e"], s["A 익일 종가 (공식)"]["e"] - 0.5)


def test_missing_round_excluded(tmp_path):
    # 기준군 한 종목의 청산일 가격을 비우면 그 회차는 공식 집계에서 빠지고 관측 평균에는 남는다
    panel, info = make(tmp_path)
    res = ou.run(str(panel), str(info), str(tmp_path / "o"), {})
    A = res["A"]
    target = A[A["valid_complete"] == 1].iloc[3]
    panel2, info2 = make(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, hole=target["청산일"])
    res2 = ou.run(str(panel2), str(info2), str(tmp_path / "o2"), {})
    A2 = res2["A"].set_index("신호일")
    r = A2.loc[target["신호일"]]
    assert r["valid_complete"] == 0 and r["valid_observed"] == 1 and r["제외이유"] in ("전체군 결측", "양군 결측")
    assert res2["S"]["A 익일 종가 (공식)"]["n"] in (res["S"]["A 익일 종가 (공식)"]["n"] - 1, res["S"]["A 익일 종가 (공식)"]["n"] - 2)  # 청산일=다음 회차 진입일
    assert res2["obs"]["n"] == res["obs"]["n"]


def test_verdict_and_holm():
    ok, f = ou.verdict({"n": 60, "recent_n": 36, "e": 0.30, "hit": 55.0, "recent": 0.01})
    assert ok == [True, True, True] and f.startswith("쓸 만함")
    ok, f = ou.verdict({"n": 60, "recent_n": 36, "e": 0.31, "hit": 54.9, "recent": 1.0})
    assert ok[1] is False and f == "근거 부족"
    assert ou.verdict({"n": 60, "recent_n": 0, "e": 1, "hit": 60, "recent": None})[1] == "근거 부족"
    h = ou.holm({"a": 0.01, "b": 0.02, "c": 0.5})
    assert np.isclose(h["a"], 0.03) and np.isclose(h["b"], 0.04) and np.isclose(h["c"], 0.5)
