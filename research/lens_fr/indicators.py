"""지표 정의(영역별). 각 지표 = 날짜×종목 점수 표(높을수록 '좋다'고 정의) + 메타.
모든 값은 해당 날짜 종가까지(수급은 당일 마감 후 확정, 재무는 공개 가능일 이후)의 자료만 쓴다.
메타 열은 03_실증연구_지표정의.csv 의 열과 같다.
"""
import numpy as np
import pandas as pd

from .lib import FLOW_GROUPS

REG = []   # (meta dict, 계산 함수 이름)
SINK = None   # 지정하면 add() 가 점수 표를 보관하지 않고 SINK(meta, S) 로 넘긴 뒤 곧바로 해제한다(메모리 통제)


def add(reg, iid, area, name, formula, cols, unit, min_hist, avail, missing, direction, criteria, applies, S):
    meta = {"indicator_id": iid, "영역": area, "명칭": name, "계산식": formula, "필요 컬럼": cols, "단위": unit,
            "최소 이력": min_hist, "정보 이용 가능 시점": avail, "결측 처리": missing, "방향": direction,
            "평가/검토 기준": criteria, "적용 대상": applies}
    if SINK is not None:
        SINK(meta, S)
        reg.append(meta)
        return
    meta["_S"] = S.astype("float32")
    reg.append(meta)


def roll_sum(X, w, frac=0.75):
    return X.rolling(w, min_periods=max(2, int(w * frac))).sum()


def build_price(W, reg):
    C, H, L, O, VOL, VAL = W["C"], W["H"], W["L"], W["O"], W["VOL"], W["VAL"]
    R = C.pct_change(fill_method=None)
    CRIT = "DEV t≥2.0 & VAL 순초과>0 & VAL 승률≥50% → 채택 후보"
    A = "일봉 종가 마감 후(당일 종가까지)"
    # 52주 고점·모멘텀
    hi = C / C.rolling(252, min_periods=200).max()
    add(reg, "P01_hi52", "가격·거래", "52주 고점 근접도", "종가 / 직전 252거래일 최고 종가", "C", "비율", "200거래일", A, "200일 미만 결측", "높을수록 좋음", CRIT, "전 종목", hi)
    mom = C.shift(21) / C.shift(252) - 1
    add(reg, "P02_mom12_1", "가격·거래", "12-1개월 모멘텀", "종가[t-21]/종가[t-252]-1", "C", "비율", "252거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", mom)
    for nm, w in (("1m", 21), ("3m", 63), ("6m", 126)):
        add(reg, f"P03_mom{nm}", "가격·거래", f"{w}거래일 수익률", f"종가/종가[t-{w}]-1", "C", "비율", f"{w}거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", C / C.shift(w) - 1)
    # 모멘텀 경로 연속성(FIP): 부호×(하락일 비율-상승일 비율) 의 음수
    up = (R > 0).astype("float32").where(R.notna())
    dn = (R < 0).astype("float32").where(R.notna())
    win = 231
    pu = up.shift(21).rolling(win, min_periods=180).mean()
    pd_ = dn.shift(21).rolling(win, min_periods=180).mean()
    fip = -(np.sign(mom) * (pd_ - pu))
    add(reg, "P04_fip", "가격·거래", "모멘텀 경로 연속성(FIP)", "-sign(12-1 수익률)×(하락일 비율-상승일 비율), 최근 21일 제외 231일", "C", "비율", "252거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", fip)
    for w in (20, 60, 120):
        add(reg, f"P05_ma{w}gap", "가격·거래", f"{w}일선 이격", f"종가/{w}일 이동평균-1", "C", "비율", f"{w}거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", C / C.rolling(w, min_periods=int(w * 0.8)).mean() - 1)
    ma20, ma60, ma120 = (C.rolling(w, min_periods=int(w * 0.8)).mean() for w in (20, 60, 120))
    align = ((C > ma20).astype("float32") + (ma20 > ma60).astype("float32") + (ma60 > ma120).astype("float32")).where(ma120.notna())
    add(reg, "P06_align", "가격·거래", "이동평균 정배열 점수", "(종가>MA20)+(MA20>MA60)+(MA60>MA120), 0~3", "C", "점수", "120거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", align + C.pct_change(20, fill_method=None) * 1e-3)
    v20, v60 = VAL.rolling(20, min_periods=15).mean(), VAL.rolling(60, min_periods=45).mean()
    add(reg, "P07_valchg", "가격·거래", "거래대금 변화", "20일 평균 거래대금/60일 평균", "VAL", "비율", "60거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", v20 / v60)
    add(reg, "P08_lowvol", "가격·거래", "저변동성", "-(60일 일수익률 표준편차)", "C", "비율", "60거래일", A, "결측", "높을수록 좋음(변동성 낮음)", CRIT, "전 종목", -R.rolling(60, min_periods=50).std())
    pc = C.shift(1)
    a1, a2, a3 = (H - L).to_numpy(), (H - pc).abs().to_numpy(), (L - pc).abs().to_numpy()
    tr = pd.DataFrame(np.fmax(np.fmax(a1, a2), a3), index=C.index, columns=C.columns)
    atr = tr.rolling(14, min_periods=10).mean()
    W["ATR14"] = atr.astype("float32")
    add(reg, "P09_atrpct", "가격·거래", "ATR 비율(낮을수록 안정)", "-(ATR14/종가)", "H,L,C", "비율", "14거래일", A, "결측", "높을수록 좋음(변동폭 작음)", CRIT, "전 종목", -(atr / C))
    hh20 = H.rolling(20, min_periods=15).max().shift(1)
    add(reg, "P10_brk20", "가격·거래", "20일 신고가 돌파 강도", "종가 / 직전 20일 최고가(고가)", "H,C", "비율", "20거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", C / hh20)
    dd60 = C / C.rolling(60, min_periods=45).max() - 1
    add(reg, "P11_pullback", "가격·거래", "상승추세 속 조정 깊이(얕을수록 좋음)", "종가/60일 최고-1 (종가>120일선인 종목만)", "C", "비율", "120거래일", A, "추세 아래는 결측", "높을수록 좋음(조정 얕음)", CRIT, "추세 위 종목", dd60.where(C > ma120))
    add(reg, "P12_rev5", "가격·거래", "5일 반전", "-(5일 수익률)", "C", "비율", "5거래일", A, "결측", "높을수록 좋음(최근 하락)", CRIT, "전 종목", -(C / C.shift(5) - 1))
    on = (O / C.shift(1) - 1)
    add(reg, "P13_overnight20", "가격·거래", "야간 수익률 20일 누적(낮을수록 좋음)", "-(20일 합[시가/전일종가-1])", "O,C", "비율", "20거래일", A, "결측", "높을수록 좋음(야간 약함)", CRIT, "전 종목", -on.rolling(20, min_periods=15).sum())
    # 시장·업종 상대강도
    mkt = R.where(VAL.rolling(20, min_periods=15).mean() >= 1e9).mean(axis=1)
    mk60 = (1 + mkt.fillna(0)).rolling(60).apply(np.prod, raw=True) - 1
    rs = (C / C.shift(60) - 1).sub(mk60, axis=0)
    add(reg, "P14_rs60", "산업·시장", "시장 대비 60일 상대강도", "60일 수익률 - 유동성 통과 종목 동일가중 60일 수익률", "C,VAL", "비율", "60거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", rs)
    return R


def build_flow(W, F, reg, IND, shares=None):
    """수급. F: {'frg','ins','ind',...: 순매수수량}. 강도 = 순매수수량 합 / 거래량 합 (단위 일치: 주)."""
    VOL = W["VOL"]
    C = W["C"]
    CRIT = "DEV t≥2.0 & VAL 순초과>0 & VAL 승률≥50% → 채택 후보(순매수 추종), 역방향은 별도 표시"
    A = "당일 투자자별 순매수(장 마감 후 확정) — 신호일 종가 이후 사용"
    NAMES = {"frg": "외국인", "ins": "기관합계", "ind": "개인", "pens": "연기금등", "insur": "보험", "trust": "투자신탁",
             "fin": "금융투자(증권)", "pef": "사모펀드", "bank": "은행", "corp": "기타법인"}
    inten = {}
    for g in ("frg", "ins", "ind", "pens", "insur", "trust", "fin", "pef"):
        Q = F[g].reindex_like(VOL)
        for w in (5, 10, 20, 60):
            if g not in ("frg", "ins") and w not in (20,):
                continue
            x = roll_sum(Q, w) / roll_sum(VOL, w)
            x = x.replace([np.inf, -np.inf], np.nan)
            inten[(g, w)] = x
            add(reg, f"F_{g}{w}", "수급", f"{NAMES[g]} {w}일 순매수 강도", f"{w}일 순매수수량 합 / {w}일 거래량 합", f"{g},VOL", "비율", f"{w}거래일", A, "결측(0은 그대로 사용)",
                "높을수록 좋음(순매수 추종)", CRIT, "전 종목", x)
    # 지속일수·가속도·전환
    for g in ("frg", "ins"):
        Q = F[g].reindex_like(VOL)
        pos = (Q > 0).astype("float32").where(Q.notna())
        add(reg, f"F_{g}_persist20", "수급", f"{NAMES[g]} 20일 중 순매수 일수", "20일 중 순매수>0 일수", g, "일", "20거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", pos.rolling(20, min_periods=15).sum())
        add(reg, f"F_{g}_accel", "수급", f"{NAMES[g]} 순매수 가속도", "5일 강도 - 20일 강도", f"{g},VOL", "비율", "20거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", inten[(g, 5)] - inten[(g, 20)])
        prev = roll_sum(Q.shift(5), 20) / roll_sum(VOL.shift(5), 20)
        add(reg, f"F_{g}_flip", "수급", f"{NAMES[g]} 순매수 전환", "5일 강도 - 직전(5일 전부터) 20일 강도", f"{g},VOL", "비율", "25거래일", A, "결측", "높을수록 좋음(매도→매수 전환)", CRIT, "전 종목", inten[(g, 5)] - prev.replace([np.inf, -np.inf], np.nan))
    # 동반매수
    rf = inten[("frg", 20)].rank(axis=1, pct=True)
    ri = inten[("ins", 20)].rank(axis=1, pct=True)
    both = pd.DataFrame(np.fmin(rf.to_numpy(), ri.to_numpy()), index=rf.index, columns=rf.columns)
    add(reg, "F_cobuy20", "수급", "외국인·기관 동반 순매수", "min(외국인 20일 강도 순위, 기관 20일 강도 순위)", "frg,ins,VOL", "순위(0~1)", "20거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", both)
    # 가격과 수급의 괴리·일치
    r20 = (C / C.shift(20) - 1).rank(axis=1, pct=True)
    add(reg, "F_div20", "수급", "수급 우위·가격 열위 괴리", "순위(외국인 20일 강도) - 순위(20일 수익률)", "frg,VOL,C", "순위차", "20거래일", A, "결측", "높을수록 좋음(수급 강한데 가격 덜 오름)", CRIT, "전 종목", rf - r20)
    add(reg, "F_agree20", "수급", "수급·가격 일치", "순위(외국인 20일 강도) + 순위(20일 수익률)", "frg,VOL,C", "순위합", "20거래일", A, "결측", "높을수록 좋음", CRIT, "전 종목", rf + r20)
    # 시총(현재 주식수) 대비 — 근사
    if shares is not None:
        sh = shares.reindex(C.columns)
        Q = F["frg"].reindex_like(VOL)
        x = (roll_sum(Q, 20).div(sh, axis=1)).replace([np.inf, -np.inf], np.nan)
        add(reg, "F_frg20_sh", "수급", "외국인 20일 순매수 / 상장주식수(현재 수 소급 근사)", "20일 순매수수량 합 / 현재 상장주식수", "frg,shares", "비율", "20거래일", A,
            "결측", "높을수록 좋음", CRIT + " (상장주식수 소급 근사)", "전 종목", x)
    # 업종 자금 이동
    if IND is not None:
        ind = IND.reindex(C.columns)
        x = inten[("frg", 20)]
        grp = x.T.groupby(ind.to_numpy()).transform("mean").T
        add(reg, "F_indflow20", "산업·시장", "업종 외국인 20일 순매수 강도(업종 평균)", "같은 업종 종목의 외국인 20일 강도 평균", "frg,VOL,업종", "비율", "20거래일", A, "업종 없음 결측", "높을수록 좋음", CRIT, "업종 있는 종목", grp.where(x.notna()))
        r60 = C / C.shift(60) - 1
        g2 = r60.T.groupby(ind.to_numpy()).transform("mean").T
        add(reg, "S_indmom60", "산업·시장", "업종 60일 수익률(업종 평균)", "같은 업종 종목 60일 수익률 평균", "C,업종", "비율", "60거래일", "일봉 종가 마감 후", "업종 없음 결측", "높을수록 좋음", CRIT, "업종 있는 종목", g2.where(r60.notna()))
        lead = r60 - g2
        add(reg, "S_leader60", "산업·시장", "업종 내 선도주(업종 평균 대비 60일 초과)", "60일 수익률 - 업종 평균", "C,업종", "비율", "60거래일", "일봉 종가 마감 후", "업종 없음 결측", "높을수록 좋음(선도)", CRIT, "업종 있는 종목", lead)
    return inten


def build_fin(W, P, reg, mcap, mode="act"):
    """실적·성장·가치·건전성. P: FinPIT. mcap: 날짜×종목 시총(근사 또는 실제)."""
    dates = list(W["C"].index)
    Fm = P.frames
    CRIT = "DEV t≥2.0 & VAL 순초과>0 & VAL 승률≥50% → 채택 후보"
    AV = "실제 정기보고서 접수일 다음 거래일(없으면 분기말+45일, 결산월+90일 추정)"

    def D(M):
        return P.daily(M, dates, mode).reindex(columns=W["C"].columns).astype("float32")

    rev, op, ni = Fm.get("손익계산서.매출액"), Fm.get("손익계산서.영업이익"), Fm.get("손익계산서.당기순이익")
    if rev is None or op is None or ni is None:
        return
    # 전년 동기 대비: 분모 > 0 인 경우만(적자 분모는 결측, 따로 흑자전환 지표)
    def yoy(x):
        base = x.shift(12)
        return ((x - base) / base.where(base > 0)).replace([np.inf, -np.inf], np.nan)

    y_rev, y_op, y_ni = yoy(rev), yoy(op), yoy(ni)
    for key, M, nm in (("rev", y_rev, "매출"), ("op", y_op, "영업이익"), ("ni", y_ni, "순이익")):
        add(reg, f"E_{key}_yoy", "실적", f"{nm} 전년 동기 증가율", f"(분기 {nm}-4분기 전)/4분기 전 (4분기 전>0일 때만)", f"손익계산서.{nm}", "비율", "5분기", AV, "분모≤0 결측(0은 결측 아님)", "높을수록 좋음", CRIT, "금융업 포함(손익 구조 차이 주의)", D(M))
    m_now = (op / rev.where(rev > 0))
    add(reg, "E_opm", "실적", "영업이익률(분기)", "분기 영업이익/분기 매출", "영업이익,매출액", "비율", "1분기", AV, "매출≤0 결측", "높을수록 좋음", CRIT, "전 종목", D(m_now))
    add(reg, "E_opm_chg", "실적", "영업이익률 전년 동기 대비 변화", "영업이익률-4분기 전 영업이익률", "영업이익,매출액", "%p", "5분기", AV, "결측", "높을수록 좋음", CRIT, "전 종목", D(m_now - m_now.shift(12)))
    # 흑자전환·적자축소(이벤트 점수: 변화폭을 매출 대비로)
    d_op = (op - op.shift(12)) / rev.where(rev > 0)
    turn = ((op.shift(12) <= 0) & (op > 0)).astype("float32").where(op.notna() & op.shift(12).notna())
    add(reg, "E_turn", "실적", "영업 흑자전환(전년 동기 대비)", "전년 동기 영업이익≤0 이고 이번 분기>0 이면 1", "영업이익", "0/1", "5분기", AV, "결측", "1이 좋음(이벤트)", "이벤트 표본 평균 vs 비교군", "이벤트 종목 전체", D(turn))
    narrow = ((op.shift(12) < 0) & (op < 0) & (op > op.shift(12))).astype("float32").where(op.notna() & op.shift(12).notna())
    add(reg, "E_narrow", "실적", "영업적자 축소", "전년 동기 적자이고 이번 분기 적자폭이 줄면 1", "영업이익", "0/1", "5분기", AV, "결측", "1이 좋음(이벤트)", "이벤트 표본 평균 vs 비교군", "이벤트 종목 전체", D(narrow))
    add(reg, "E_opchg_rev", "실적", "영업이익 변화/매출(적자·흑자 모두 사용)", "(분기 영업이익-4분기 전)/분기 매출", "영업이익,매출액", "비율", "5분기", AV, "매출≤0 결측", "높을수록 좋음", CRIT, "전 종목", D(d_op))
    # 성장의 지속성·가속도
    pos = (y_op > 0).astype("float32").where(y_op.notna())
    persist = pos + pos.shift(3) + pos.shift(6) + pos.shift(9)
    persist = persist.where(pos.notna() & pos.shift(3).notna() & pos.shift(6).notna() & pos.shift(9).notna())
    add(reg, "E_op_persist", "실적", "영업이익 성장 지속(최근 4분기 중 전년비 증가 분기 수)", "합[영업이익 전년비>0] 4분기", "영업이익", "분기 수", "8분기", AV, "4분기 모두 있을 때만", "높을수록 좋음", CRIT, "전 종목", D(persist))
    add(reg, "E_op_accel", "실적", "영업이익 성장 가속도", "이번 분기 전년비 증가율 - 직전 분기 전년비 증가율", "영업이익", "%p", "6분기", AV, "결측", "높을수록 좋음", CRIT, "전 종목", D(y_op - y_op.shift(3)))
    # 통계적 이익 서프라이즈(컨센서스 아님): SUE = 순이익 전년비 변화 / 최근 8개 변화의 표준편차
    dni = ni - ni.shift(12)
    arr = np.stack([dni.shift(3 * k).to_numpy() for k in range(8)], axis=0)
    cnt = np.isfinite(arr).sum(axis=0)
    sdv = np.where(cnt >= 6, np.nanstd(arr, axis=0, ddof=1), np.nan)
    sue_m = pd.DataFrame(dni.to_numpy() / np.where(sdv > 0, sdv, np.nan), index=dni.index, columns=dni.columns)
    sue_d = D(sue_m)
    add(reg, "E_sue", "실적", "통계적 이익 서프라이즈(SUE, 컨센서스 아님)", "(순이익-4분기 전)/최근 8개 변화의 표준편차", "당기순이익", "표준화 점수", "12분기", AV, "6개 미만 결측", "높을수록 좋음", CRIT, "전 종목", sue_d)
    Aa = P.avail_act if mode == "act" else P.avail_est
    days = pd.DataFrame(np.where(np.isnat(Aa), np.nan, Aa.astype("datetime64[D]").astype("int64").astype(float)), index=sue_m.index, columns=sue_m.columns)
    days = days.where(sue_m.notna())
    last_av = P.daily(days, dates, mode).reindex(columns=W["C"].columns)
    dnum = pd.to_datetime(pd.Index(dates)).to_numpy().astype("datetime64[D]").astype("int64").astype(float)
    age = last_av.rsub(dnum, axis=0)
    add(reg, "E_pead", "실적", "실적 발표 후 지연반응(발표 28일 이내 SUE)", "SUE, 최근 공개 후 28일 이내만(이후 결측)", "당기순이익,공개일", "표준화 점수", "12분기", AV, "28일 초과 결측", "높을수록 좋음", CRIT, "발표 직후 종목", sue_d.where(age <= 28))
    # 현금흐름과 이익의 차이
    cfo = Fm.get("현금흐름.영업활동현금흐름")
    ast = Fm.get("재무상태표.자산총계")
    if cfo is not None and ast is not None:
        ttm_cfo, ttm_ni = P.ttm(cfo), P.ttm(ni)
        avg_a = (ast + ast.shift(12)) / 2
        acc = (ttm_ni - ttm_cfo) / avg_a.where(avg_a > 0)
        add(reg, "E_accrual", "실적", "발생액 비율(낮을수록 좋음)", "-(TTM 순이익-TTM 영업현금흐름)/평균자산", "순이익,영업활동현금흐름,자산총계", "비율", "8분기", AV, "결측", "높을수록 좋음(현금이 이익 뒷받침)", CRIT, "금융업 제외 권장", D(-acc))
    # 가치(시총 필요)
    mc = mcap.reindex(index=dates, columns=W["C"].columns)
    ttm_ni_d = D(P.ttm(ni))
    ttm_rev_d = D(P.ttm(rev))
    eq = Fm.get("재무상태표.자본총계")
    VN = "시총 근사(현재 상장주식수×수정종가) — 소급 오차 있음" if mode == "act" else ""
    ey = (ttm_ni_d / mc).where(mc > 0)
    add(reg, "V_ey", "가치·건전성", "이익수익률(TTM 순이익/시총)", "TTM 순이익/시가총액 (적자 포함, 음수는 낮은 점수)", "순이익,시총", "비율", "8분기", AV + "; " + VN, "결측", "높을수록 좋음(싼 쪽)", CRIT, "금융업 포함(주의)", ey)
    ey_pos = ey.where(ttm_ni_d > 0)
    add(reg, "V_ey_pos", "가치·건전성", "이익수익률(흑자만)", "TTM 순이익>0 인 종목만 TTM 순이익/시총", "순이익,시총", "비율", "8분기", AV + "; " + VN, "적자 결측(가치 함정 분리)", "높을수록 좋음", CRIT, "흑자 종목", ey_pos)
    add(reg, "V_sy", "가치·건전성", "매출수익률(TTM 매출/시총)", "TTM 매출/시가총액", "매출액,시총", "비율", "8분기", AV + "; " + VN, "결측", "높을수록 좋음", CRIT, "전 종목", (ttm_rev_d / mc).where(mc > 0))
    if eq is not None:
        by = (D(eq) / mc).where((mc > 0))
        add(reg, "V_by", "가치·건전성", "장부수익률(자본총계/시총)", "자본총계/시가총액 (자본 음수는 결측)", "자본총계,시총", "비율", "1분기", AV + "; " + VN, "자본≤0 결측", "높을수록 좋음", CRIT, "전 종목", by.where(D(eq) > 0))
        roe = (D(P.ttm(ni)) / ((D(eq) + D(eq.shift(12))) / 2)).where(D(eq) > 0)
        add(reg, "Q_roe", "가치·건전성", "ROE(TTM 순이익/평균자본)", "TTM 순이익/(현재 자본+4분기 전 자본)/2", "순이익,자본총계", "비율", "8분기", AV, "자본≤0 결측", "높을수록 좋음", CRIT, "금융업 포함(주의)", roe)
    if ast is not None:
        roa = D(P.ttm(ni)) / D((ast + ast.shift(12)) / 2)
        add(reg, "Q_roa", "가치·건전성", "ROA(TTM 순이익/평균자산)", "TTM 순이익/평균자산", "순이익,자산총계", "비율", "8분기", AV, "결측", "높을수록 좋음", CRIT, "전 종목", roa)
    if cfo is not None:
        liab = Fm.get("재무상태표.부채총계")
        cash = Fm.get("현금흐름.기말현금")
        ev = mc + (D(liab) if liab is not None else 0) - (D(cash) if cash is not None else 0)
        add(reg, "V_cfo_ev", "가치·건전성", "영업현금흐름/EV(근사)", "TTM 영업현금흐름/(시총+부채총계-기말현금)", "영업활동현금흐름,시총,부채총계,기말현금", "비율", "8분기", AV + "; " + VN, "EV≤0 결측", "높을수록 좋음", CRIT, "금융업 제외 권장", (D(P.ttm(cfo)) / ev).where(ev > 0))
        capex = Fm.get("현금흐름.CAPEX")
        if capex is not None:
            fcf = D(P.ttm(cfo)) - D(P.ttm(capex)).abs()    # CAPEX 부호가 자료마다 다를 수 있어 절댓값으로 차감(가정)
            add(reg, "V_fcf_y", "가치·건전성", "FCF 수익률(근사)", "(TTM 영업현금흐름-|TTM CAPEX|)/시총", "영업활동현금흐름,CAPEX,시총", "비율", "8분기", AV + "; " + VN, "결측", "높을수록 좋음", CRIT, "금융업 제외 권장", (fcf / mc).where(mc > 0))
        dep = Fm.get("현금흐름.유형자산감가상각비")
        dep2 = Fm.get("현금흐름.무형자산감가상각비")
        if dep is not None:
            ebitda = P.ttm(op) + P.ttm(dep) + (P.ttm(dep2) if dep2 is not None else 0)
            add(reg, "V_ebitda_ev", "가치·건전성", "EBITDA/EV(근사)", "(TTM 영업이익+감가상각비)/(시총+부채총계-기말현금)", "영업이익,감가상각비,시총,부채총계,기말현금", "비율", "8분기", AV + "; " + VN, "EV≤0 결측", "높을수록 좋음", CRIT, "금융업 제외 권장", (D(ebitda) / ev).where(ev > 0))
    liab = Fm.get("재무상태표.부채총계")
    if liab is not None and eq is not None:
        lev = (D(liab) / D(eq)).where(D(eq) > 0)
        add(reg, "Q_debt", "가치·건전성", "부채비율(낮을수록 좋음)", "-(부채총계/자본총계)", "부채총계,자본총계", "비율", "1분기", AV, "자본≤0 결측", "높을수록 좋음(부채 적음)", CRIT, "금융업 제외 권장", -lev)
    fin_cost = Fm.get("손익계산서.금융비용")
    if fin_cost is not None:
        cov = (D(P.ttm(op)) / D(P.ttm(fin_cost)).where(D(P.ttm(fin_cost)) > 0))
        add(reg, "Q_icov", "가치·건전성", "이자보상능력(TTM 영업이익/금융비용)", "TTM 영업이익/TTM 금융비용(금융비용>0)", "영업이익,금융비용", "배", "8분기", AV, "금융비용≤0 결측", "높을수록 좋음", CRIT, "금융업 제외", cov.clip(-50, 200))
    # 과거 자기 비교(이익수익률이 최근 3년 중앙값 대비 얼마나 높은가)
    med = ey_pos.rolling(750, min_periods=500).median()
    add(reg, "V_ey_rel", "가치·건전성", "자기 역사 대비 이익수익률", "이익수익률(흑자)/최근 750거래일 중앙값-1", "순이익,시총", "비율", "500거래일", AV + "; " + VN, "결측", "높을수록 좋음(역사적으로 싼 쪽)", CRIT, "흑자 종목", (ey_pos / med - 1))
    return {"ey_pos": ey_pos, "y_op": D(y_op), "ttm_ni": ttm_ni_d}


def industry_rank(S, IND):
    """업종 내 백분위(업종별 최소 5종목)."""
    ind = IND.reindex(S.columns)
    ok = ind.notna().to_numpy()
    out = S.copy() * np.nan
    for g, cols in pd.Series(np.arange(len(ind)), index=ind.index).groupby(ind.to_numpy()):
        pass
    return S.T.groupby(ind.to_numpy()).rank(pct=True).T


def pead_sue(sue_daily, release_age):
    return sue_daily.where(release_age <= 28)
