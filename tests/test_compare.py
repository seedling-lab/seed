"""업무 4번 비교·빼기 시험: 가짜 패널로 끝까지 돌려 표가 채워지는지, 빼기가 고르는 범위만 줄이는지 확인."""
import numpy as np
import pandas as pd
import pytest

pytest.importorskip("pyarrow")
from seed import compare as cp  # noqa: E402
from tests.test_candidate_check import make  # noqa: E402


def test_run_end_to_end(tmp_path):
    panel, info = make(tmp_path, n_codes=120)
    res = cp.run(str(panel), str(info), None, None, str(tmp_path / "c.md"))
    md = res["md"]
    assert "## 1. 복합안 비교" in md and "## 2. 맨 위 10% 빼기" in md
    assert "현재: 52주 고점" in res["plans"] and "안2: 안1 + F18 20%" in res["plans"]
    r = res["plans"]["안1: 2축"]
    assert r["n"] > 10 and np.isfinite(r["mean"]) and 0 < r["turnover"] <= 1
    ks = {k for k, _ in res["excl"]}
    assert {"abn_vol", "overnight_mom"} <= ks
    assert all(np.isfinite(v["mean"]) for v in res["excl"].values())


def test_mask_only_shrinks_pick_universe():
    idx = pd.RangeIndex(3)
    cols = [f"c{i}" for i in range(100)]
    U = pd.DataFrame(True, index=idx, columns=cols)
    fwd = pd.DataFrame(np.tile(np.arange(100) / 1000, (3, 1)), index=idx, columns=cols)
    S = fwd.copy()
    ex0, _ = cp.run_pick(S, U, U, fwd, [0, 1, 2])
    M = cp.top_mask(S, U, [0, 1, 2])
    ex1, _ = cp.run_pick(S, U & ~M, U, fwd, [0, 1, 2])
    assert (ex1 < ex0).all()      # 가장 좋은 10%를 빼면 성적이 내려가야 함(기준 평균은 그대로)


def test_run_us(tmp_path):
    panel, info = make(tmp_path, n_codes=120)
    res = cp.run_us(str(panel), str(info), str(tmp_path / "u.md"))
    assert "미국 맨 위 10% 빼기" in res["md"] and len(res["base"]) == 2
    assert {"indmom", "max_ret"} <= {k for k, _ in res["excl"]}
    assert all(np.isfinite(v["mean"]) for v in res["excl"].values())
