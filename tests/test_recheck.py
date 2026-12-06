"""재검증 모듈: 가짜 패널로 끝까지 돌려 표가 채워지는지, 금융 업종코드 찾기가 맞는지 확인."""
import numpy as np
import pytest

pytest.importorskip("pyarrow")
from seed import recheck as rc  # noqa: E402
from seed.finfactors import fin_codes_from_index  # noqa: E402
from tests.test_candidate_check import make  # noqa: E402


def test_fin_codes_from_index(tmp_path):
    p = tmp_path / "i.csv"
    p.write_text("지수코드,한글종목명\nKGS14P,코스피 금융\nKGS16P,코스피 증권\nKGS09P,코스피 전기·전자\nQGS05P,금융\n",
                 encoding="utf-8-sig")
    assert fin_codes_from_index(str(p)) == {"KGS14P", "KGS16P", "QGS05P", "KGS15P"}
    assert fin_codes_from_index(str(tmp_path / "없음.csv")) is None


def test_run_end_to_end(tmp_path):
    panel, info = make(tmp_path, n_codes=120)
    res = rc.run("KR", str(panel), str(info), None, None, str(tmp_path / "r.md"))
    md = res["md"]
    assert "[뒤집음]" in md and "## 4. 복합안" in md and "## 5." in md
    r = res["rows"]["-abn_vol"]
    assert r["n"] > 10 and np.isfinite(r["mean"]) and abs(r["mean"] + res["rows"]["abn_vol"]["mean"]) < 50
    assert 0 < r["turnover"] <= 1 and np.isfinite(r["lag1"][0]) and np.isfinite(r["open1"][0])
    assert len(res["dec"]["abn_vol"]) == 10
    assert all(np.isfinite(v["mean"]) for v in res["plans"].values() if v["n"])
    us = rc.run("US", str(panel), str(info), None, None, None)
    assert not any(k.startswith("-") for k in us["rows"]) and "seasonality" in us["rows"]
