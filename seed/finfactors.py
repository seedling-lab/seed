"""한국 재무 후보 F14~F19 — 가람이 쓴 구현(작업기록 2026-12-04 상위종목 기준 조사 04_재무구현코드)을 벼리가 옮김.

load_fin_long  04_재무/KR/{코드}_{이름}.csv → 긴 표(code, 표, 주기, 재무연월, 예상치구분, 항목, 값)
pit_wide       긴 표 → 항목별 '일자×종목' PIT 표. 공시일 열이 없어서 공개일 = 결산월 말일 + 지연(분기 45일, 결산기말 분기는 사업보고서라 90일).
               예상치('A') 행은 절대 쓰지 않는다(앞날을 미리 보는 것). 분기 유량은 '그 분기 단독' 값(삼성전자 연간합 일치로 확인).
fin_factors    PIT 표 → F14 gpa · F15 accruals · F16 asset_growth · F17 cfo_ev · F18 sue · F19 f_score (클수록 좋음)

가람이 확인 필요로 남긴 점(3_검증 보고서에 변형으로 표시): F17 은 총차입금·현금성자산이 없어 EV≈시총+부채총계−기말현금,
F18 은 컨센서스 없이 EPS 시계열 SUE, F19 는 발행주식수가 없어 8점 만점. 시가총액은 '현재 상장주식수 × 수정종가' 근사.
"""
import glob
import os

import numpy as np
import pandas as pd

NEED = {("재무상태표", "자산총계"), ("재무상태표", "유동자산"), ("재무상태표", "부채총계"), ("재무상태표", "유동부채"),
        ("재무상태표", "고정부채"), ("손익계산서", "매출액"), ("손익계산서", "매출총이익"), ("손익계산서", "EPS"),
        ("현금흐름", "당기순이익"), ("현금흐름", "영업활동현금흐름"), ("현금흐름", "기말현금")}


def load_fin_long(src, codes=None):
    """재무 파일 폴더 → 긴 표. 필요한 (표, 항목) 열만 읽는다."""
    parts = []
    pick = {}  # 12-06: 재무를 다시 받을 때 종목 이름이 바뀌면 같은 코드 파일이 둘 — 가장 새 파일만
    for p in sorted(glob.glob(os.path.join(src, "*.csv"))):
        c = os.path.basename(p)[:-4].split("_")[0]
        if c not in pick or os.path.getmtime(p) > os.path.getmtime(pick[c]):
            pick[c] = p
    for code, p in sorted(pick.items()):
        if codes is not None and code not in codes:
            continue
        try:
            df = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
        except Exception:
            continue
        ym = "재무 연월" if "재무 연월" in df.columns else ("재무연월" if "재무연월" in df.columns else None)
        if ym is None or "구분" not in df.columns or "예상치 구분" not in df.columns:
            continue
        gub = df["구분"].str.split("·", n=1, expand=True)
        if gub.shape[1] < 2:
            continue
        df = df.assign(표=gub[0].str.strip(), 주기=gub[1].str.strip())
        for tbl, item in NEED:
            if item not in df.columns:
                continue
            sub = df.loc[df["표"] == tbl, [ym, "예상치 구분", "주기", item]]
            if sub.empty:
                continue
            parts.append(pd.DataFrame({
                "code": code, "표": tbl, "주기": sub["주기"].to_numpy(), "재무연월": sub[ym].to_numpy(),
                "예상치구분": sub["예상치 구분"].to_numpy(), "항목": item,
                "값": pd.to_numeric(sub[item].str.replace(",", ""), errors="coerce").to_numpy()}))
    if not parts:
        return pd.DataFrame(columns=["code", "표", "주기", "재무연월", "예상치구분", "항목", "값"])
    return pd.concat(parts, ignore_index=True)


def pit_wide(fin_long, dates, lag_q=45, lag_y=90, q4_use_lag_y=True, release=None, release_mode="act"):
    """release(선택, 기본 None = 기존 동작 그대로): DataFrame[code, ym, first, corr_last] — 정기보고서 실제 접수일.
    release_mode "act" = 실제 최초 접수일이 있으면 그 날, 없으면 추정일. "act_corr" = 거기에 정정 이력 분기는
    마지막 정정 접수일부터(값이 최신 정정본이라 그 전에는 알 수 없었음)."""
    dates_orig = pd.Index(dates)
    dates_dt = pd.to_datetime(dates_orig)
    if getattr(dates_dt, "tz", None) is not None:
        dates_dt = dates_dt.tz_localize(None)
    if fin_long is None or len(fin_long) == 0 or len(dates_orig) == 0:
        return {}

    est = fin_long["예상치구분"].astype(str).str.strip()
    df = fin_long.loc[est == "B"].copy()            # 예상치 행('A')은 쓰지 않는다
    if len(df) == 0:
        return {}
    for k in ("표", "주기", "항목", "재무연월"):
        df[k] = df[k].astype(str).str.strip()
    df["값"] = pd.to_numeric(df["값"], errors="coerce").replace([np.inf, -np.inf], np.nan)
    df = df.loc[df["재무연월"].str.match(r"^\d{6}$", na=False)].copy()
    if len(df) == 0:
        return {}
    ym = df["재무연월"].astype(int)
    yr, mo = ym // 100, ym % 100
    ok_mo = (mo >= 1) & (mo <= 12)
    df = df.loc[ok_mo].copy()
    df["m_idx"] = (yr[ok_mo] * 12 + (mo[ok_mo] - 1)).to_numpy(dtype=int)

    df_q = df.loc[df["주기"] == "분기"]
    df_y = df.loc[df["주기"] == "연간"]
    if len(df_q) == 0:
        return {}

    min_m, max_m = int(df_q["m_idx"].min()), int(df_q["m_idx"].max())
    all_months = np.arange(min_m, max_m + 1, dtype=int)
    all_codes = pd.Index(df_q["code"].dropna().unique()).sort_values()
    n_m, n_c = len(all_months), len(all_codes)

    # 결산기말 분기(같은 종목의 연간 행에도 있는 달)는 사업보고서 기한(lag_y)
    is_q4 = np.zeros((n_m, n_c), dtype=bool)
    if q4_use_lag_y and len(df_y) > 0:
        pairs = df_y[["m_idx", "code"]].drop_duplicates()
        m_pos = pairs["m_idx"].to_numpy(dtype=int) - min_m
        c_pos = all_codes.get_indexer(pairs["code"])
        ok = (m_pos >= 0) & (m_pos < n_m) & (c_pos >= 0)
        is_q4[m_pos[ok], c_pos[ok]] = True

    month_end = pd.to_datetime(pd.DataFrame({"year": all_months // 12, "month": (all_months % 12) + 1, "day": 1})) \
        + pd.offsets.MonthEnd(0)
    av_q = (month_end + pd.to_timedelta(lag_q, unit="D")).to_numpy(dtype="datetime64[ns]")[:, None]
    av_y = (month_end + pd.to_timedelta(lag_y, unit="D")).to_numpy(dtype="datetime64[ns]")[:, None]
    avail = np.where(is_q4, av_y, av_q) if q4_use_lag_y else np.broadcast_to(av_q, (n_m, n_c))
    if release is not None and len(release):
        avail = apply_release(avail, all_months, all_codes, release, release_mode)

    def ext(table, item):
        sub = df_q.loc[(df_q["표"] == table) & (df_q["항목"] == item), ["m_idx", "code", "값"]]
        if len(sub) == 0:
            return pd.DataFrame(np.nan, index=all_months, columns=all_codes, dtype=float)
        sub = sub.drop_duplicates(subset=["m_idx", "code"], keep="last")
        return sub.pivot(index="m_idx", columns="code", values="값").reindex(index=all_months, columns=all_codes).astype(float)

    def ttm(q):   # 연속 4분기 단독 값이 모두 있을 때만 합
        return (q + q.shift(3) + q.shift(6) + q.shift(9)).replace([np.inf, -np.inf], np.nan)

    # 0 으로 채워진 결측 행(예: 재무상태표 2009-03~09, 손익·현금흐름 2004~08)은 NaN 으로
    a_raw = ext("재무상태표", "자산총계")
    bs_ok = a_raw > 0
    bs_assets = a_raw.where(bs_ok)
    bs_ca = ext("재무상태표", "유동자산").where(bs_ok)
    l_raw = ext("재무상태표", "부채총계")
    bs_liab = l_raw.where(bs_ok & (l_raw >= 0))
    cl_raw = ext("재무상태표", "유동부채")
    bs_cl = cl_raw.where(bs_ok & (cl_raw > 0))
    ncl_raw = ext("재무상태표", "고정부채")
    bs_ncl = ncl_raw.where(bs_ok & (ncl_raw >= 0))

    s_raw, g_raw, e_raw = ext("손익계산서", "매출액"), ext("손익계산서", "매출총이익"), ext("손익계산서", "EPS")
    is_nz = (s_raw != 0) | (g_raw != 0) | (e_raw != 0)
    is_sales, is_gp, is_eps = s_raw.where(is_nz), g_raw.where(is_nz), e_raw.where(is_nz)

    n_raw, c_raw, k_raw = ext("현금흐름", "당기순이익"), ext("현금흐름", "영업활동현금흐름"), ext("현금흐름", "기말현금")
    cf_nz = (n_raw != 0) | (c_raw != 0) | (k_raw > 0)
    cf_ni, cf_cfo = n_raw.where(cf_nz), c_raw.where(cf_nz)
    cf_cash = k_raw.where(cf_nz & (k_raw >= 0))

    gp_ttm, sales_ttm, ni_ttm, cfo_ttm = ttm(is_gp), ttm(is_sales), ttm(cf_ni), ttm(cf_cfo)

    # F18: EPS 시계열 SUE = (EPS_q − EPS_{q−4}) / 직전 8분기 dEPS 표준편차(유효 6분기↑)
    d_eps = is_eps - is_eps.shift(12)
    lag = np.stack([d_eps.shift(3 * k).to_numpy(dtype=float) for k in range(1, 9)], axis=0)
    fm = np.isfinite(lag)
    cnt = fm.sum(axis=0)
    mean_d = np.where(cnt > 0, np.where(fm, lag, 0.0).sum(axis=0) / np.where(cnt > 0, cnt, 1), np.nan)
    sq = np.where(fm, (lag - mean_d) ** 2, 0.0).sum(axis=0)
    sd = np.where(cnt >= 6, np.sqrt(sq / np.where(cnt >= 2, cnt - 1, 1)), np.nan)
    de = d_eps.to_numpy(dtype=float)
    vs = (cnt >= 6) & np.isfinite(de) & np.isfinite(sd) & (sd > 1e-12)
    sue_q = pd.DataFrame(np.where(vs, de / np.where(vs, sd, 1.0), np.nan), index=all_months, columns=all_codes)

    dt_ns = dates_dt.to_numpy(dtype="datetime64[ns]")
    t_grid = np.arange(len(dates_dt), dtype=float)[:, None]

    def to_daily(val_q, age=False):
        va = val_q.to_numpy(dtype=float)
        mask = np.isfinite(va)
        empty = pd.DataFrame(np.nan, index=dates_orig, columns=all_codes, dtype=float)
        if not mask.any():
            return (empty, empty.copy()) if age else empty
        r, c = np.nonzero(mask)
        tmp = pd.DataFrame({"avail_date": avail[r, c], "code_idx": c, "m_idx": all_months[r], "val": va[r, c]})
        # 공개일 순 → 같은 공개일이면 최신 결산 → 옛 결산이 새 결산을 덮지 않게
        tmp = tmp.sort_values(["code_idx", "avail_date", "m_idx"]).drop_duplicates(["code_idx", "avail_date"], keep="last")
        tmp = tmp.loc[tmp["m_idx"] >= tmp.groupby("code_idx")["m_idx"].cummax()]
        piv = tmp.pivot(index="avail_date", columns="code_idx", values="val").reindex(columns=np.arange(n_c))
        piv.columns = all_codes
        all_dt = piv.index.union(dates_dt).sort_values()
        daily = piv.reindex(all_dt).ffill().reindex(dates_dt)
        daily.index = dates_orig
        if not age:
            return daily
        av_ns = tmp["avail_date"].to_numpy(dtype="datetime64[ns]")
        first = np.searchsorted(dt_ns, av_ns, side="left").astype(float)
        first[av_ns < dt_ns[0]] = -9999.0      # 시작일 앞에 이미 공개된 실적이 시작일에 켜지는 것 방지
        first[av_ns > dt_ns[-1]] = np.nan
        tmp["first_idx"] = first
        pi = tmp.pivot(index="avail_date", columns="code_idx", values="first_idx").reindex(columns=np.arange(n_c))
        pi.columns = all_codes
        fa = pi.reindex(all_dt).ffill().reindex(dates_dt).to_numpy(dtype=float)
        age_arr = np.where(np.isfinite(fa) & (fa >= 0), t_grid - fa, np.nan)
        return daily, pd.DataFrame(age_arr, index=dates_orig, columns=all_codes, dtype=float)

    q_items = {
        "자산총계": bs_assets, "유동자산": bs_ca, "부채총계": bs_liab, "유동부채": bs_cl, "고정부채": bs_ncl,
        "기말현금": cf_cash, "매출액": is_sales, "매출총이익": is_gp, "당기순이익": cf_ni, "영업활동현금흐름": cf_cfo, "EPS": is_eps,
        "매출총이익_TTM": gp_ttm, "매출액_TTM": sales_ttm, "당기순이익_TTM": ni_ttm, "영업활동현금흐름_TTM": cfo_ttm,
        "자산총계_YoY전": bs_assets.shift(12), "자산총계_2년전": bs_assets.shift(24), "고정부채_YoY전": bs_ncl.shift(12),
        "유동자산_YoY전": bs_ca.shift(12), "유동부채_YoY전": bs_cl.shift(12), "매출총이익_TTM_YoY전": gp_ttm.shift(12),
        "매출액_TTM_YoY전": sales_ttm.shift(12), "당기순이익_TTM_YoY전": ni_ttm.shift(12),
    }
    P = {k: to_daily(v) for k, v in q_items.items()}
    P["SUE_raw"], P["SUE_공개경과거래일"] = to_daily(sue_q, age=True)
    return P


def load_release(src, y0=2009):
    """07_공시/KR/연/날짜_공시.csv → 정기보고서(사업·반기·분기) 최초 접수일·마지막 정정 접수일. 없거나 못 읽으면 빈 표."""
    import glob
    rows = []
    if not (src and os.path.isdir(src)):
        return pd.DataFrame(columns=["code", "ym", "first", "corr_last", "n_corr"])
    for y in sorted(os.listdir(src)):
        if not y.isdigit() or int(y) < y0:
            continue
        for p in sorted(glob.glob(os.path.join(src, y, "*.csv"))):
            try:
                d = pd.read_csv(p, encoding="utf-8-sig", dtype=str, usecols=["접수일자", "종목코드", "보고서명"])
            except Exception:
                continue
            d = d[d["종목코드"].notna() & d["보고서명"].str.contains("사업보고서|반기보고서|분기보고서", na=False)]
            if d.empty:
                continue
            m = d["보고서명"].str.extract(r"(\d{4})\.(\d{2})\)")
            d = d.assign(ym=(m[0] + m[1]), corr=d["보고서명"].str.startswith("["))
            d = d[d["ym"].notna() & ~d["보고서명"].str.contains("감사보고서|첨부추가|\\[발행조건확정\\]", na=False)]
            rd = pd.to_datetime(d["접수일자"].str.replace("-", ""), format="%Y%m%d", errors="coerce")
            rows.append(pd.DataFrame({"code": d["종목코드"].str.strip().str.zfill(6), "ym": d["ym"].astype(int),
                                      "rdate": rd, "corr": d["corr"].to_numpy()}))
    if not rows:
        return pd.DataFrame(columns=["code", "ym", "first", "corr_last", "n_corr"])
    a = pd.concat(rows, ignore_index=True).dropna(subset=["rdate"])
    o = a[~a["corr"]].groupby(["code", "ym"])["rdate"].min().rename("first")
    c = a[a["corr"]].groupby(["code", "ym"])["rdate"].agg(["max", "count"]).rename(columns={"max": "corr_last", "count": "n_corr"})
    return pd.concat([o, c], axis=1).reset_index()


def apply_release(avail, all_months, all_codes, release, mode="act"):
    """추정 공개일 배열(월×종목)에 실제 접수일을 덮는다. 실제 접수일이 추정일보다 늦으면(늦은 제출) 늦은 날을 써야
    미래 정보를 안 본다. 정정 보수(act_corr)는 마지막 정정 접수일보다 앞서 쓰지 않는다."""
    out = np.array(avail, dtype="datetime64[ns]", copy=True)
    r = release.copy()
    r["code"] = r["code"].astype(str).str.strip().str.zfill(6)
    ym = pd.to_numeric(r["ym"], errors="coerce")
    r = r[ym.notna()].copy()
    ym = ym[ym.notna()].astype(int)
    r["m_idx"] = (ym // 100) * 12 + (ym % 100 - 1)
    m_pos = r["m_idx"].to_numpy(dtype=int) - int(all_months[0])
    c_pos = pd.Index(all_codes).astype(str).str.zfill(6).get_indexer(r["code"])
    ok = (m_pos >= 0) & (m_pos < len(all_months)) & (c_pos >= 0)
    r, m_pos, c_pos = r[ok], m_pos[ok], c_pos[ok]
    first = pd.to_datetime(r["first"], errors="coerce").to_numpy(dtype="datetime64[ns]")
    has = ~np.isnat(first)
    out[m_pos[has], c_pos[has]] = first[has]
    if mode == "act_corr" and "corr_last" in r:
        cl = pd.to_datetime(r["corr_last"], errors="coerce").to_numpy(dtype="datetime64[ns]")
        hc = ~np.isnat(cl)
        cur = out[m_pos[hc], c_pos[hc]]
        out[m_pos[hc], c_pos[hc]] = np.where(np.isnat(cur) | (cl[hc] > cur), cl[hc], cur)
    return out


FIN_WORDS = r"금융|은행|증권|보험|캐피탈|카드|투자회사|리츠"
# 12-11 사용자 결정: 업종지수 파일에 이름이 없는 코드는 공식 이름 확인 전까지 금융으로 추정하지 않는다(이전: KGS15P 를 은행으로 추정).
EXTRA_FIN_CODES = set()


def fin_codes_from_index(path):
    """국내 업종지수 파일(지수코드·한글종목명) → 금융 업종코드 집합. 종목정보의 업종값은 이름이 아니라 코드라서 필요하다.
    파일이 없거나 못 읽으면 None(그때 fin_factors 는 이름 단어로 찾는데, 코드에는 안 걸려 금융업이 빠지지 않는다)."""
    if not path or not os.path.exists(path):
        return None
    try:
        d = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    except Exception:
        return None
    if "지수코드" not in d or "한글종목명" not in d:
        return None
    hit = d.loc[d["한글종목명"].fillna("").str.contains(FIN_WORDS), "지수코드"].dropna().str.strip()
    return set(hit) | EXTRA_FIN_CODES


def fin_factors(P, C, MCAP, IND=None, fin_ind_codes=None):
    f = {}
    active = C.notna()
    mcap = MCAP.reindex(index=C.index, columns=C.columns).replace([np.inf, -np.inf], np.nan)

    active_nf = active.copy()      # 금융업 제외(F14·F15·F17·F19). 업종코드가 숫자면 fin_ind_codes 를 넘겨야 한다
    if IND is not None:
        ind_s = IND.reindex(C.columns)
        is_fin = ind_s.isin(fin_ind_codes) if fin_ind_codes is not None else ind_s.astype(str).str.contains(FIN_WORDS, na=False)
        if is_fin.any():
            active_nf.loc[:, is_fin] = False

    def g(key):
        if key not in P:
            return pd.DataFrame(np.nan, index=C.index, columns=C.columns, dtype=float)
        return P[key].reindex(index=C.index, columns=C.columns).replace([np.inf, -np.inf], np.nan)

    inf = [np.inf, -np.inf]
    assets, a_p1, a_p2 = g("자산총계"), g("자산총계_YoY전"), g("자산총계_2년전")
    gp_ttm, ni_ttm, cfo_ttm, sales_ttm = g("매출총이익_TTM"), g("당기순이익_TTM"), g("영업활동현금흐름_TTM"), g("매출액_TTM")

    # F14 gpa = 매출총이익 TTM / 총자산. +1
    f["gpa"] = (gp_ttm / assets.where(assets > 0)).replace(inf, np.nan).where(active_nf)

    # F15 accruals = (순이익 TTM − 영업현금흐름 TTM) / 평균 총자산, 작을수록 좋음 → -1
    avg_assets = (assets.where(assets > 0) + a_p1.where(a_p1 > 0)) / 2.0
    f["accruals"] = (-((ni_ttm - cfo_ttm) / avg_assets.where(avg_assets > 0))).replace(inf, np.nan).where(active_nf)

    # F16 asset_growth = 총자산 YoY 증가율, 작을수록 좋음 → -1
    a1 = a_p1.where(a_p1 > 0)
    f["asset_growth"] = (-((assets.where(assets > 0) - a1) / a1)).replace(inf, np.nan).where(active)

    # F17 cfo_ev = 영업현금흐름 TTM / (시총 + 부채총계 − 기말현금) [변형]. +1
    liab, cash = g("부채총계"), g("기말현금")
    ev = mcap.where(mcap > 0) + liab.where(liab >= 0) - cash.where(cash >= 0)
    f["cfo_ev"] = (cfo_ttm / ev.where(ev > 0)).replace(inf, np.nan).where(active_nf)

    # F18 sue = 공개 후 20거래일 안의 EPS 시계열 SUE [변형]. +1
    age = g("SUE_공개경과거래일")
    f["sue"] = g("SUE_raw").where((age >= 0) & (age < 20)).replace(inf, np.nan).where(active)

    # F19 f_score = 피오트로스키 8점(증자 조건 제외) [변형]. +1
    ncl, ncl_p1 = g("고정부채"), g("고정부채_YoY전")
    ca, ca_p1, cl, cl_p1 = g("유동자산"), g("유동자산_YoY전"), g("유동부채"), g("유동부채_YoY전")
    gp_p1, ni_p1, s_p1 = g("매출총이익_TTM_YoY전"), g("당기순이익_TTM_YoY전"), g("매출액_TTM_YoY전")
    a2 = a_p2.where(a_p2 > 0)
    avg_p1 = (a1 + a2) / 2.0
    roa, cfo_roa, roa_p1 = (ni_ttm / a1).replace(inf, np.nan), (cfo_ttm / a1).replace(inf, np.nan), (ni_p1 / a2).replace(inf, np.nan)
    lev = (ncl.where(ncl >= 0) / avg_assets.where(avg_assets > 0)).replace(inf, np.nan)
    lev_p1 = (ncl_p1.where(ncl_p1 >= 0) / avg_p1.where(avg_p1 > 0)).replace(inf, np.nan)
    cr, cr_p1 = (ca / cl.where(cl > 0)).replace(inf, np.nan), (ca_p1 / cl_p1.where(cl_p1 > 0)).replace(inf, np.nan)
    gm, gm_p1 = (gp_ttm / sales_ttm.where(sales_ttm > 0)).replace(inf, np.nan), (gp_p1 / s_p1.where(s_p1 > 0)).replace(inf, np.nan)
    at, at_p1 = (sales_ttm / a1).replace(inf, np.nan), (s_p1 / a2).replace(inf, np.nan)
    valid = (roa.notna() & cfo_roa.notna() & roa_p1.notna() & lev.notna() & lev_p1.notna() & cr.notna() & cr_p1.notna()
             & gm.notna() & gm_p1.notna() & at.notna() & at_p1.notna())
    score = ((roa > 0).astype(float) + (cfo_roa > 0) + (roa > roa_p1) + (cfo_roa > roa)
             + (lev < lev_p1) + (cr > cr_p1) + (gm > gm_p1) + (at > at_p1))
    f["f_score"] = score.where(valid & active_nf)
    return f


NAME_FIN = {"gpa": "F14 매출총이익/총자산", "accruals": "F15 영업발생액", "asset_growth": "F16 총자산 증가율",
            "cfo_ev": "F17 영업현금흐름/EV", "sue": "F18 실적 서프라이즈(EPS)", "f_score": "F19 F-스코어(8점)"}
