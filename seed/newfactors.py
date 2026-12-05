"""신규 후보 신호 F01~F13(일봉 공통) — 가람이 쓴 구현(작업기록 2026-12-04 상위종목 기준 조사 03_구현코드)을 벼리가 옮기고 보완.

입력(모두 일자×종목 표, 같은 모양)
  C 종가(수정) · V 거래대금 · R 일수익률(C.pct_change) · O 시가(수정, 없으면 None)
  IND 종목코드→업종코드 Series(없으면 None) · IDXR 일자×업종 일수익률(없으면 None)
반환: {영문키: 표} — 값이 클수록 '상위(좋음)'이 되게 부호를 맞춘 점수. d일 종가(F10 은 d일 시가)까지의 자료만 쓴다.
선택 입력이 None 이면 그 신호만 건너뜀(O→F10, IND→F02·F07·F12, IDXR→F02·F07).

옮기면서 바꾼 것(가람 코드 대비): F08 의 252일 유효 개수 센 방법(min_periods 를 명시 — 기본값이면 252일이 다 차야만 세어짐).
가람이 '식 확인 필요'로 남긴 4곳(F01·F08·F12·F13)은 가람 정의 그대로 두고 3_검증 보고서에 변형으로 표시한다.
"""
import numpy as np
import pandas as pd

EPS = 1e-12


def _inf_nan(x):
    return x.replace([np.inf, -np.inf], np.nan)


def industry_returns(R, IND):
    """업종 일수익률 = 업종 안 종목 일수익률의 동일가중 평균(일자×업종). 공식 업종지수는 일부 업종만 받고 있어 종목에서 직접 만든다."""
    key = IND.reindex(R.columns)
    ok = key.notna().to_numpy()
    if not ok.any():
        return pd.DataFrame(index=R.index)
    return _inf_nan(R.loc[:, ok]).T.groupby(key[ok]).mean().T


def new_factors(C, V, R, O=None, IND=None, IDXR=None):
    f = {}
    R_clean = _inf_nan(R)
    MKT = R_clean.mean(axis=1)
    active = C.notna()
    V_pos = _inf_nan(V).where(V > 0)

    log_r = np.log1p(R_clean.where(R_clean > -1.0))
    ret20 = _inf_nan(np.expm1(log_r.rolling(20, min_periods=16).sum()))

    def map_ind(ind_df, ind_series):
        """업종 표(일자×업종)를 종목 표(C 모양)로 옮김"""
        aligned = ind_df.reindex(C.index)
        aligned = aligned.loc[:, ~aligned.columns.duplicated()]
        codes = ind_series.reindex(C.columns)
        pos = aligned.columns.get_indexer(codes)
        valid = (pos >= 0) & codes.notna().to_numpy()
        out = np.full(C.shape, np.nan, dtype=float)
        if valid.any():
            out[:, valid] = aligned.to_numpy(dtype=float)[:, pos[valid]]
        return pd.DataFrame(out, index=C.index, columns=C.columns)

    # F01 잔차 모멘텀(resmom): 252~21거래일 전 231일 창에서 R = beta*MKT + e, 절편 없는 e 의 합 / e 의 표준편차. +1
    R_v = R_clean.where(MKT.notna(), axis=0)
    M_v = (R_v * 0.0).add(MKT, axis=0)
    cov_rm = R_v.rolling(231, min_periods=185).cov(MKT, pairwise=False)
    var_m = M_v.rolling(231, min_periods=185).var()
    var_r = R_v.rolling(231, min_periods=185).var()
    beta = _inf_nan(cov_rm / var_m.where(var_m > EPS))
    sum_e = R_v.rolling(231, min_periods=185).sum() - beta * M_v.rolling(231, min_periods=185).sum()
    std_e = np.sqrt((var_r - beta * cov_rm).clip(lower=0.0))
    f["resmom"] = _inf_nan(sum_e / std_e.where(std_e > EPS)).shift(21).where(active)

    # F02 업종 모멘텀(indmom): 업종 최근 126일 누적수익률. +1
    if IND is not None and IDXR is not None:
        ix = _inf_nan(IDXR)
        ind126 = _inf_nan(np.expm1(np.log1p(ix.where(ix > -1.0)).rolling(126, min_periods=101).sum()))
        f["indmom"] = map_ind(ind126, IND).where(active)

    # F03 아미후드 비유동성(amihud): 최근 20일 |R|/거래대금 평균. +1
    illiq = _inf_nan(R_clean.abs() / V_pos)
    f["amihud"] = _inf_nan(illiq.rolling(20, min_periods=16).mean()).where(active)

    # F04 극단 일간수익률(max_ret): 최근 20일 최대 일수익률, 작을수록 좋음 → -1
    f["max_ret"] = (-R_clean.rolling(20, min_periods=16).max()).where(active)

    # F05 비정상 거래대금(abn_vol): 최근 5일 평균 / 그 앞 50일 평균. +1
    v5 = V_pos.rolling(5, min_periods=4).mean()
    v50p = V_pos.rolling(50, min_periods=40).mean().shift(5)
    f["abn_vol"] = _inf_nan(v5 / v50p.where(v50p > 0)).where(active)

    # F06 모멘텀 경로 연속성(fip): 252~21일 전 231일 창의 상승일 비율 − 하락일 비율. +1
    f["fip"] = np.sign(R_clean).rolling(231, min_periods=185).mean().shift(21).where(active)

    # F07 업종 조정 모멘텀(ind_adj_mom): 252~21일 전 종목 누적수익률 − 같은 기간 업종 누적수익률. +1
    if IND is not None and IDXR is not None:
        ix = _inf_nan(IDXR)
        stock231 = _inf_nan(np.expm1(log_r.rolling(231, min_periods=185).sum())).shift(21)
        ind231 = _inf_nan(np.expm1(np.log1p(ix.where(ix > -1.0)).rolling(231, min_periods=185).sum())).shift(21)
        f["ind_adj_mom"] = _inf_nan(stock231 - map_ind(ind231, IND)).where(active)

    # F08 하방 베타(down_beta): 최근 252일 중 시장이 내린 날(MKT<0)의 beta. +1
    down = MKT < 0
    M_down = MKT.where(down)
    R_down = R_clean.where(down, axis=0)
    M_down_v = (R_down * 0.0).add(M_down, axis=0)
    cov_d = R_down.rolling(252, min_periods=30).cov(M_down, pairwise=False)
    var_d = M_down_v.rolling(252, min_periods=30).var()
    cover = R_clean.rolling(252, min_periods=1).count() >= 202
    f["down_beta"] = _inf_nan(cov_d / var_d.where(var_d > EPS)).where(cover & active)

    # F09 실현 왜도(skew60): 최근 60일 일수익률 왜도, 작을수록 좋음 → -1
    std60 = R_clean.rolling(60, min_periods=48).std()
    f["skew60"] = _inf_nan(-R_clean.rolling(60, min_periods=48).skew().where(std60 > EPS)).where(active)

    # F10 야간 수익률 모멘텀(overnight_mom): 최근 20일 (시가/전일종가) 누적. +1. 시가가 종가와 같은 수정 배수여야 함
    if O is not None:
        O_pos = _inf_nan(O).where(O > 0)
        C_prev = C.shift(1)
        C_prev = _inf_nan(C_prev).where(C_prev > 0)
        log_on = _inf_nan(np.log(O_pos / C_prev))
        f["overnight_mom"] = _inf_nan(np.expm1(log_on.rolling(20, min_periods=16).sum())).where(active)

    # F11 거래대금 변동성(vol_cv): 최근 60일 변동계수, 작을수록 좋음 → -1
    vs = V_pos.rolling(60, min_periods=48).std()
    vm = V_pos.rolling(60, min_periods=48).mean()
    f["vol_cv"] = _inf_nan(-(vs / vm.where(vm > 0))).where(active)

    # F12 업종 선도주-후발주(ind_leadlag): 업종 안 거래대금 상위 20%(선도주)의 20일 수익률 평균 − 내 20일 수익률. +1
    if IND is not None:
        key = IND.reindex(C.columns)
        v20 = V_pos.rolling(20, min_periods=16).mean().where(ret20.notna())
        rank = v20.T.groupby(key).rank(pct=True, method="average").reindex(C.columns).T
        leader = ret20.where(rank > 0.8)
        lead_mean = leader.T.groupby(key).mean().T
        f["ind_leadlag"] = _inf_nan(map_ind(lead_mean, IND) - ret20).where(active)

    # F13 종목별 연간 계절성(seasonality): 1~5년 전 같은 20거래일 수익률 평균(252거래일=1년 근사, 5년 다 있어야). +1
    s_sum = np.zeros(C.shape, dtype=float)
    s_cnt = np.zeros(C.shape, dtype=np.int8)
    for k in range(1, 6):
        rk = ret20.shift(252 * k - 20).to_numpy(dtype=float)
        fin = np.isfinite(rk)
        s_sum += np.where(fin, rk, 0.0)
        s_cnt += fin
    f["seasonality"] = pd.DataFrame(np.where(s_cnt == 5, s_sum / 5.0, np.nan), index=C.index, columns=C.columns).where(active)
    return f


NAME_NEW = {"resmom": "F01 잔차 모멘텀", "indmom": "F02 업종 모멘텀", "amihud": "F03 비유동성", "max_ret": "F04 극단 일수익률",
            "abn_vol": "F05 비정상 거래대금", "fip": "F06 모멘텀 경로 연속성", "ind_adj_mom": "F07 업종 조정 모멘텀",
            "down_beta": "F08 하방 베타", "skew60": "F09 실현 왜도", "overnight_mom": "F10 야간 수익률",
            "vol_cv": "F11 거래대금 변동성", "ind_leadlag": "F12 업종 선도-후발", "seasonality": "F13 연간 계절성"}
