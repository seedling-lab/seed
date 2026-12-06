"""신규 후보 신호 F01~F19: 모양·앞날 안 봄(잘라도 같은 값)·재무 공개 시차·예상치 제외·입력 변환(가짜 자료)."""
import numpy as np
import pandas as pd
import pytest

from seed import finfactors as ff
from seed import newfactors as nf
from seed import quant

N_D, N_C = 1320, 24


@pytest.fixture(scope="module")
def panel():
    rng = np.random.default_rng(7)
    dates = pd.bdate_range("2016-01-04", periods=N_D).strftime("%Y-%m-%d")
    codes = [f"{i:06d}" for i in range(N_C)]
    r = rng.normal(0.0003, 0.02, (N_D, N_C))
    C = pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), index=dates, columns=codes)
    C.iloc[:400, 3] = np.nan                                        # 늦게 상장한 종목
    V = pd.DataFrame(rng.uniform(1e9, 5e9, (N_D, N_C)), index=dates, columns=codes)
    O = C.shift(1) * (1 + rng.normal(0, 0.004, (N_D, N_C)))
    IND = pd.Series([f"I{i % 3}" for i in range(N_C)], index=codes)
    return C, V, O, IND


def build(C, V, O, IND):
    R = C.pct_change(fill_method=None)
    IDXR = nf.industry_returns(R, IND)
    return nf.new_factors(C, V, R, O, IND, IDXR)


def test_all_13_present_shape_and_no_inf(panel):
    C, V, O, IND = panel
    f = build(C, V, O, IND)
    assert set(f) == set(nf.NAME_NEW) and len(f) == 13
    for k, v in f.items():
        assert v.shape == C.shape, k
        assert not np.isinf(v.to_numpy(dtype=float)).any(), k
        assert v.notna().to_numpy().sum() > 0, k                    # 전부 빈 신호는 없다
        assert v[C.isna()].isna().all().all(), k                    # 종가 없는 칸은 점수도 없음


def test_optional_inputs_skip_only_their_factors(panel):
    C, V, O, IND = panel
    R = C.pct_change(fill_method=None)
    assert {"overnight_mom"} == set(nf.NAME_NEW) - set(nf.new_factors(C, V, R, None, IND, nf.industry_returns(R, IND)))
    assert {"indmom", "ind_adj_mom"} == set(nf.NAME_NEW) - set(nf.new_factors(C, V, R, O, IND, None)) - {"x"}
    assert {"indmom", "ind_adj_mom", "ind_leadlag"} == set(nf.NAME_NEW) - set(nf.new_factors(C, V, R, O, None, None))


def test_no_lookahead_truncating_future_changes_nothing(panel):
    C, V, O, IND = panel
    full = build(C, V, O, IND)
    cut = N_D - 40
    part = build(C.iloc[:cut], V.iloc[:cut], O.iloc[:cut], IND)
    for k in full:
        a = full[k].iloc[cut - 5:cut]
        b = part[k].iloc[cut - 5:cut]
        pd.testing.assert_frame_equal(a, b, check_exact=False, rtol=1e-9, atol=1e-12, obj=k)


def test_directions(panel):
    C, V, O, IND = panel
    f = build(C, V, O, IND)
    last = -1
    # 극단 수익률·변동성 계열은 '작을수록 좋음'을 −1 로 뒤집어 둔 것 → 값이 모두 ≤0 (max_ret 은 최대 일수익률이 양수일 때)
    assert (f["vol_cv"].iloc[last].dropna() <= 0).all()
    assert (f["max_ret"].iloc[last].dropna() <= 0.05).all()
    assert (f["amihud"].iloc[last].dropna() >= 0).all()


# ───────── 재무 ─────────
def fin_rows(code, amp=1.0, with_estimate=True):
    rows = []
    months = [f"{y}{m:02d}" for y in range(2009, 2016) for m in (3, 6, 9, 12)]
    for ym in months:
        for tbl, item, v in (("재무상태표", "자산총계", 1000.0), ("재무상태표", "유동자산", 400.0), ("재무상태표", "부채총계", 300.0),
                           ("재무상태표", "유동부채", 200.0), ("재무상태표", "고정부채", 100.0),
                           ("손익계산서", "매출액", 100.0), ("손익계산서", "매출총이익", 10.0 * amp), ("손익계산서", "EPS", 5.0),
                           ("현금흐름", "당기순이익", 8.0), ("현금흐름", "영업활동현금흐름", 12.0), ("현금흐름", "기말현금", 50.0)):
            rows.append((code, tbl, "분기", ym, "B", item, v))
            if ym.endswith("12"):
                rows.append((code, tbl, "연간", ym, "B", item, v))
    if with_estimate:                                              # 미래 예상치(다른 배율) — 절대 쓰면 안 됨
        rows.append((code, "손익계산서", "분기", "201512", "A", "매출총이익", 9e9))
        rows.append((code, "손익계산서", "분기", "201603", "A", "매출총이익", 9e9))
    return pd.DataFrame(rows, columns=["code", "표", "주기", "재무연월", "예상치구분", "항목", "값"])


def test_pit_lag_and_estimates_excluded():
    fl = fin_rows("000001")
    dates = pd.bdate_range("2012-01-02", "2013-06-28").strftime("%Y-%m-%d")
    P = ff.pit_wide(fl, dates)
    gp = P["매출총이익_TTM"]["000001"]
    # TTM 은 연속 4분기가 다 모인 뒤에만(2009-03 시작 → 2009-12 분기까지) — 2012년엔 40
    assert gp.loc["2012-05-14"] == 40.0 and gp.loc["2012-05-15"] == 40.0
    assert P["매출총이익_TTM"]["000001"].max() == 40.0                      # 9e9 예상치가 섞이지 않음


def test_pit_publication_date_is_not_early():
    fl = fin_rows("000001")
    fl.loc[(fl["재무연월"] == "201212") & (fl["항목"] == "자산총계") & (fl["주기"] == "분기"), "값"] = 2000.0
    fl.loc[(fl["재무연월"] == "201212") & (fl["항목"] == "자산총계") & (fl["주기"] == "연간"), "값"] = 2000.0
    dates = pd.bdate_range("2012-09-03", "2013-06-28").strftime("%Y-%m-%d")
    a = ff.pit_wide(fl, dates)["자산총계"]["000001"]
    assert a.loc["2013-03-29"] == 1000.0                                   # 결산기말은 3/31(+90일) 전엔 옛 값
    assert a.loc["2013-04-01"] == 2000.0                                   # 그 뒤 새 값


def test_fin_factors_values():
    fl = pd.concat([fin_rows("000001"), fin_rows("000002", amp=2.0, with_estimate=False)], ignore_index=True)
    dates = pd.bdate_range("2012-01-02", "2014-12-30").strftime("%Y-%m-%d")
    C = pd.DataFrame(100.0, index=dates, columns=["000001", "000002"])
    P = ff.pit_wide(fl, dates)
    MC = C * 1000
    F = ff.fin_factors(P, C, MC)
    assert set(F) == set(ff.NAME_FIN) and len(F) == 6
    last = F["gpa"].iloc[-1]
    assert last["000001"] == pytest.approx(40 / 1000) and last["000002"] == pytest.approx(80 / 1000)
    assert F["accruals"].iloc[-1]["000001"] == pytest.approx(-((32 - 48) / 1000))     # −(순이익 TTM 32 − 영업현금 TTM 48)/평균자산
    assert F["asset_growth"].iloc[-1]["000001"] == pytest.approx(-0.0)                # 자산이 안 변했으니 증가율 0
    ev = 100 * 1000 + 300 - 50
    assert F["cfo_ev"].iloc[-1]["000001"] == pytest.approx(48 / ev)


def test_financial_industry_excluded():
    fl = fin_rows("000001")
    dates = pd.bdate_range("2012-01-02", "2014-12-30").strftime("%Y-%m-%d")
    C = pd.DataFrame(100.0, index=dates, columns=["000001"])
    P = ff.pit_wide(fl, dates)
    F = ff.fin_factors(P, C, C * 1000, IND=pd.Series({"000001": "코스피 은행"}))
    assert F["gpa"].iloc[-1].isna().all() and F["f_score"].iloc[-1].isna().all()
    assert F["asset_growth"].iloc[-1].notna().all()                       # F16 은 금융업 제외 대상 아님


def test_load_fin_long_reads_real_layout(tmp_path):
    csv = ("구분,재무 연월,예상치 구분,자산총계,매출총이익,EPS\n"
           "재무상태표·분기,202503,B,\"1,000\",,\n"
           "손익계산서·분기,202503,B,,10,5\n"
           "손익계산서·분기,202603,A,,99,\n")
    (tmp_path / "000001_가나다.csv").write_text(csv, encoding="utf-8-sig")
    d = ff.load_fin_long(str(tmp_path))
    got = {(r.표, r.항목, r.예상치구분): r.값 for r in d.itertuples()}
    assert got[("재무상태표", "자산총계", "B")] == 1000.0 and got[("손익계산서", "매출총이익", "A")] == 99.0
    assert set(d["code"]) == {"000001"}


# ───────── 입력 변환 ─────────
def test_build_info_and_candidate_inputs(tmp_path):
    st = tmp_path / "s.csv"
    st.write_text("수집시각,종목코드,상장주수\nx,000001,100\nx,000002,200\n", encoding="utf-8-sig")
    ls = tmp_path / "l.csv"
    ls.write_text("종목코드,업종코드1,업종코드2\n000001,KGS01P,999999\n000002,KGS02P,KGS26P\n", encoding="utf-8-sig")
    info = quant.build_info("KR", str(st), str(ls)).set_index("code")
    assert info.loc["000001", "ind"] == "KGS01P" and info.loc["000002", "ind"] == "KGS26P"     # 세분 업종 우선
    assert info.loc["000002", "shares"] == 200
    us = tmp_path / "u.csv"
    us.write_text("종목코드,상장주수,업종대분류명\nAAA,5,기술\nBBB,6,미분류\n", encoding="utf-8-sig")
    ui = quant.build_info("US", str(us)).set_index("code")
    assert ui.loc["AAA", "ind"] == "기술" and pd.isna(ui.loc["BBB", "ind"])

    dates = pd.bdate_range("2020-01-01", periods=30).strftime("%Y-%m-%d")
    rows = []
    for c, base in (("000001", 100.0), ("000002", 50.0)):
        for i, d in enumerate(dates):
            rows.append({"code": c, "date": d, "close": base + i, "open": base + i - 0.5, "value": 1e9})
    df = pd.DataFrame(rows)
    C, V, R, O, IND, IDXR, MCAP, diag = quant.candidate_inputs(df, info)
    assert O is not None and diag["시가_이상비율"] == 0.0
    assert MCAP.loc[dates[0], "000002"] == 50.0 * 200 and set(IDXR.columns) == {"KGS01P", "KGS26P"}
    df.loc[(df["code"] == "000001") & (df["date"] >= dates[10]), "open"] *= 5      # 수정 배수가 안 맞는 시가
    assert quant.candidate_inputs(df, info)[7]["시가_이상비율"] > 0


def test_check_inputs_flags_mismatched_open(tmp_path):
    dates = pd.bdate_range("2020-01-01", periods=30).strftime("%Y-%m-%d")
    rows = [{"code": f"{k:06d}", "date": d, "close": 100.0 + i, "open": 100.0 + i - 0.5, "value": 1e9}
            for k in range(1, 9) for i, d in enumerate(dates)]
    df = pd.DataFrame(rows)
    ok = quant.check_inputs(df)
    assert any("±35% 밖인 날 비율 0.0000%" in x for x in ok) and any("0일" in x for x in ok)
    df.loc[df["date"] >= dates[10], "open"] *= 5                       # 모든 종목 같은 날부터 어긋남
    bad = quant.check_inputs(df)
    assert any("1일" in x or "일 —" in x for x in bad if "한꺼번에" in x)
    assert quant.check_inputs(df.drop(columns="open"))[1].startswith("시가: 패널에 없음")


def test_info_and_check_cli(tmp_path):
    st = tmp_path / "s.csv"
    st.write_text("종목코드,상장주수,업종대분류명\n000001,100,기술\n", encoding="utf-8-sig")
    out = tmp_path / "i.csv"
    assert quant.main(["info", "US", "--status", str(st), "--panel", "x", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8").splitlines()[0].split(",") == ["code", "shares", "ind"]
    assert quant.load_info(str(out)).loc["000001", "shares"] == 100
