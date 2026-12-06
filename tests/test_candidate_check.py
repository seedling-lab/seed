"""신규 후보 검증 실행 모듈: 가짜 패널로 끝까지 돌려 날짜·모양·판정 문구를 확인."""
import numpy as np
import pandas as pd

import pytest

pytest.importorskip("pyarrow")
from seed import candidate_check as cc  # noqa: E402
from seed import quant


def make(tmp_path, n_codes=70, n_days=620):
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2018-01-01", periods=n_days).strftime("%Y-%m-%d")
    rows = []
    for k in range(n_codes):
        c = 5000 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, n_days)))
        for i, d in enumerate(dates):
            rows.append({"code": f"{k:06d}", "date": d, "close": c[i], "open": c[i] * (1 + rng.normal(0, 0.004)),
                         "value": rng.uniform(2e9, 6e9), "frg": 0.0, "ins": 0.0})
    panel = tmp_path / "p.parquet"
    quant.save_panel(pd.DataFrame(rows), str(panel))
    info = tmp_path / "i.csv"
    pd.DataFrame({"code": [f"{k:06d}" for k in range(n_codes)], "shares": 1e6,
                  "ind": [f"I{k % 5}" for k in range(n_codes)]}).to_csv(info, index=False)
    return panel, info


def test_run_end_to_end_dates_and_text(tmp_path):
    panel, info = make(tmp_path)
    out = tmp_path / "r.md"
    res = cc.run("KR", str(panel), str(info), None, str(out))
    md = out.read_text(encoding="utf-8")
    assert str(res["rebal"][0]).startswith("20") and "1970" not in md          # 날짜가 위치 번호로 바뀌지 않음
    s = res["summary"].set_index("code")
    assert all(s.loc[f"F{i:02d}", "verdict"] != "미계산" for i in range(1, 14))
    assert all(s.loc[f"F{i:02d}", "verdict"] == "미계산" for i in range(14, 20))   # 재무 폴더를 안 주면 미계산
    off = res["corr"].to_numpy()[~np.eye(5, dtype=bool)]
    assert np.isfinite(off).all()                                              # 모멘텀 계열 순위 상관이 채워짐
    assert "비용 차감 전" in md and "비용 차감 후" not in md
    assert "+" in md or "−" in md or "-" in md


def test_us_has_only_13(tmp_path):
    panel, info = make(tmp_path)
    res = cc.run("US", str(panel), str(info), None, None)
    # US 유동성 기준(거래대금 1e7, 가격 5)은 가짜 값도 통과 — 13개만 검증 대상
    assert list(res["summary"]["code"]) == [f"F{i:02d}" for i in range(1, 14)]


def test_judge_and_stability():
    assert cc._judge(0.5, 3.5) == "유력" and cc._judge(0.5, 2.0) == "참고"
    assert cc._judge(0.5, 1.0) == "탈락" and cc._judge(-0.5, 4.0) == "탈락" and cc._judge(np.nan, 4.0) == "탈락"
    assert cc._stability(1.0, -1.0) == "불안정" and cc._stability(1.0, 2.0) == "안정"
