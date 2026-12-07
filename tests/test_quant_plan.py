"""국내 새 방식(복합안2 + 야간 수익률 상위 10% 빼기): 자료가 있으면 새 방식, 없으면 예전 방식으로 보고서가 나오는지."""
import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyarrow")
from seed import quant  # noqa: E402
from tests.test_candidate_check import make  # noqa: E402


def fake_plan(df, C, info, fin, idx):
    rng = np.random.default_rng(1)
    g = {k: pd.DataFrame(rng.normal(size=C.shape), index=C.index, columns=C.columns)
         for k in ("fip", "overnight_mom", "cfo_ev", "f_score")}
    g["sue"] = g["fip"].where(rng.random(C.shape) < 0.1)
    return g, ""


def test_new_method_used_and_excluded(tmp_path, monkeypatch):
    panel, info = make(tmp_path, n_codes=120)
    monkeypatch.setattr(quant, "kr_plan_inputs", fake_plan)
    out, log = tmp_path / "o.md", tmp_path / "log.csv"
    md = quant.analyze("KR", str(panel), "2020-06-01", str(log), str(out), info=str(info), fin="x", idx="y")
    assert quant.PLAN_NAME in md and "새 점수 성적" in md and "예전 방식" not in md
    picks = pd.read_csv(log, dtype={"code": str})
    assert len(picks) == quant.PICKS
    # 오늘 고른 종목에 야간 수익률 상위 10% 종목이 없어야 함
    df = quant.load_panel(str(panel))
    C, V, f, U, fwd = quant.factors(df, "KR")
    d = C.index[-1]
    g, _ = fake_plan(df, C, None, None, None)
    o = g["overnight_mom"].loc[d][U.loc[d]].dropna()
    top = set(o[o >= o.quantile(0.9)].index)
    assert not (set(picks["code"]) & top)


def test_falls_back_without_data(tmp_path):
    panel, info = make(tmp_path, n_codes=80)
    out = tmp_path / "o.md"
    md = quant.analyze("KR", str(panel), "2020-06-01", "", str(out), info=str(info), fin=None, idx=None)
    assert "예전 방식으로 냄: 재무 자료 없음" in md
    us = quant.analyze("US", str(panel), "2020-06-01", "", str(out))
    assert "예전 방식" not in us
