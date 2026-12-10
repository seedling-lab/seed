"""LENS-20261211-FR2 최종 보완 — 03 결과의 확인된 결함(자료·평가 방식)만 보완한다. 새 모형·지표·문턱값 탐색 없음.

단위: fr2_q(자료 품질) · fr2_cmp(공통 평가 계약·기존 모형 비교·국면) · fr2_px(가격대 비교).
입력은 03 체크포인트(prep·ind_*·exist·final)를 읽기만 하고, 결과는 별도 FR2 경로에 저장한다.
"""
import glob
import json
import math
import os
import subprocess
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
from research.lens_fr import indicators as im  # noqa: E402
from research.lens_fr import lib, pricebands, study, units  # noqa: E402
from research.lens_fr.engine import Engine, stats_of  # noqa: E402
from research.lens_fr.units import (RS, RAW, WORK, composite_rows, frame, grids, jload, load_arr, load_fin,  # noqa: E402
                                    load_exist_rows, log, make_engine, out_dir)

SRC = "seed:seed자료"
COST = 0.3
SPEC = ("pct", 0.1)
H = 20
MODEL_KIND = {"EXIST_base": "기존 연구모형/검증 제한", "EXIST_strict": "기존 연구모형/검증 제한",
              "IND_V_by_high": "03 단일 채택 후보(FINAL 미확인)", "CMB_가격+수급_고정대표": "사후 진단 대조(새 채택 후보 아님)",
              "CMB_다중영역_고정대표": "사후 진단 대조(새 채택 후보 아님)", "BENCH_RANDOM_TOP": "무작위 대조"}
COMPS = {"CMB_가격+수급_고정대표": ["P01_hi52", "F_frg20"],
         "CMB_다중영역_고정대표": ["P01_hi52", "F_frg20", "E_op_yoy", "V_cfo_ev", "S_leader60"]}
PH4 = ["DEV", "VAL", "FINAL", "RECENT"]


# ───────────────────────── 공통 보조 ─────────────────────────
def sh(a):
    return subprocess.run(a, capture_output=True, text=True, check=True).stdout


def fetch_one(path, local):
    os.makedirs(os.path.dirname(local), exist_ok=True)
    if not os.path.exists(local):
        sh(["rclone", "copyto", f"{SRC}/{path}", local])
    return local


def load_types(codes):
    """KRX 종목기본정보(현재 시점 스냅샷)로 종류를 나눈다. 과거 시점 종류는 알 수 없어 현재 값을 소급(편향 위험으로 표시)."""
    p = f"{RAW}/15_KRX/종목기본정보.csv"
    kb = pd.read_csv(p, dtype=str, encoding="utf-8-sig")
    kb["종목코드"] = kb["종목코드"].str.strip().str.zfill(6)
    kb = kb.drop_duplicates("종목코드").set_index("종목코드")
    t = []
    for c in codes:
        if c in kb.index:
            sec, dept = str(kb.at[c, "증권구분"]), str(kb.at[c, "소속부"])
            if "SPAC" in dept:
                t.append("스팩")
            elif sec == "주권":
                t.append("보통주" if c[-1] == "0" else "우선주·기타 종류주")
            elif sec == "외국주권":
                t.append("외국주권")
            elif sec == "주식예탁증권":
                t.append("주식예탁증권")
            else:
                t.append("리츠·인프라·투자회사")
        else:
            t.append("KRX 주식 목록 밖(ETF·ETN·기타 — 상장폐지와 구분 불가)")
    return pd.Series(t, index=codes), kb


def block_ci(x, block=3, B=2000, seed=7):
    return lib.block_boot_ci(x, block, B, seed)


def mdd_pct(path_ret):
    nav = np.cumprod(1 + np.asarray(path_ret, dtype=float) / 100.0)
    nav = np.concatenate([[1.0], nav])
    return float((nav / np.maximum.accumulate(nav) - 1).min() * 100)


# ───────────────────────── 새 평가 계약 ─────────────────────────
class Contract:
    """신호일 선정은 고정 비중(1/선정수). 체결 못 한 비중은 현금(수익 0, 비용 0), 비용은 체결분에만.
    청산가 결측: 이후 거래가 재개되면(60거래일 안) 그 종가로 청산, 재개가 없으면 낙관=마지막 거래가, 보수=-100%.
    비교군: 같은 공통 적격 종목군 전체 동일가중, 같은 체결·현금 규칙(비용은 두 가지로 보고)."""

    def __init__(self, eng):
        self.eng = eng
        n, N = eng.n, eng.N
        C = pd.DataFrame(eng.C)
        self.Cff = C.ffill().to_numpy()
        self.Cbf = C.bfill(limit=60).to_numpy()
        del C
        self.O, self.Cr, self.VOL = eng.O, eng.C, eng.VOL
        self.n, self.N = n, N

    def exit_prices(self, te):
        """te 위치의 청산가: (낙관, 보수 배열, 종류코드 0=정상 1=재개 후 청산 2=재개 없음)."""
        c = self.Cr[te]
        kind = np.zeros(self.N, dtype=np.int8)
        opt = c.copy()
        cons = c.copy()
        miss = ~np.isfinite(c)
        if miss.any():
            bf = self.Cbf[te]
            res = miss & np.isfinite(bf)
            opt[res] = bf[res]
            cons[res] = bf[res]
            kind[res] = 1
            gone = miss & ~res
            opt[gone] = self.Cff[te][gone]
            cons[gone] = 0.0
            kind[gone] = 2
        return opt, cons, kind

    def fills(self, i, limit_up=True):
        t = i + 1
        ok = (self.VOL[t] > 0) & np.isfinite(self.O[t]) & (self.O[t] > 0)
        if limit_up:
            with np.errstate(invalid="ignore", divide="ignore"):
                ok &= ~((self.O[t] / self.Cr[i]) >= 1.29)
        return ok

    def round_(self, i, s, E, limit_up=True, h=H):
        """s: 점수(N,) 높을수록 좋음, E: 적격(N,). → 회차 결과 dict."""
        cand = np.where(E & np.isfinite(s))[0]
        rec = {"i": i, "적격수": int(E.sum()), "후보수": len(cand)}
        if len(cand) < 30:
            return None
        order = cand[np.argsort(-s[cand], kind="stable")]
        sel = order[:max(1, int(math.ceil(SPEC[1] * len(cand))))]
        f = self.fills(i, limit_up)
        eo, ec, kd = self.exit_prices(i + h)
        ent = self.O[i + 1]
        with np.errstate(invalid="ignore", divide="ignore"):
            r_opt = (eo / ent - 1) * 100
            r_con = (ec / ent - 1) * 100
        rec["선정수"] = len(sel)
        fs = f[sel]
        rec["체결수"] = int(fs.sum())
        rec["청산결측_재개"] = int((fs & (kd[sel] == 1)).sum())
        rec["청산결측_재개없음"] = int((fs & (kd[sel] == 2)).sum())
        rec["a_opt"] = float(np.where(fs, r_opt[sel], 0.0).sum() / len(sel))
        rec["a_con"] = float(np.where(fs, r_con[sel], 0.0).sum() / len(sel))
        el = np.where(E)[0]
        fb = f[el]
        rec["비교군체결수"] = int(fb.sum())
        rec["b_opt"] = float(np.where(fb, r_opt[el], 0.0).sum() / len(el))
        rec["b_con"] = float(np.where(fb, r_con[el], 0.0).sum() / len(el))
        rec["sel"] = sel
        return rec

    def run(self, Srows, Erows, ks, limit_up=True):
        out = []
        for k in ks:
            i = self.eng.grid[H][k]
            r = self.round_(i, Srows[k].astype(float), Erows[k], limit_up)
            if r is not None:
                r["k"] = k
                out.append(r)
        return pd.DataFrame(out)


def summ(T, cost=COST, bound="opt", bench_cost=False):
    """회차 표 → 요약 dict."""
    if T is None or len(T) == 0:
        return {"회차수": 0}
    a = T[f"a_{bound}"].to_numpy()
    b = T[f"b_{bound}"].to_numpy()
    fa = (T["체결수"] / T["선정수"]).to_numpy()
    fb = (T["비교군체결수"] / T["적격수"]).to_numpy()
    net_a = a - cost * fa
    net_b = b - (cost * fb if bench_cost else 0.0)
    e = net_a - net_b
    n = len(e)
    sd = e.std(ddof=1) if n > 2 else np.nan
    lo, hi = block_ci(e)
    return {"회차수": n, "평균 후보수": float(T["후보수"].mean()), "평균 선정수": float(T["선정수"].mean()),
            "신호시점 지표 결측 제외(평균 종목수)": float((T["적격수"] - T["후보수"]).mean()),
            "체결률(%)": float(T["체결수"].sum() / T["선정수"].sum() * 100),
            "미체결 비중(%)": float(100 - T["체결수"].sum() / T["선정수"].sum() * 100),
            "청산결측 종목수(재개 후 청산)": int(T["청산결측_재개"].sum()), "청산결측 종목수(재개 없음)": int(T["청산결측_재개없음"].sum()),
            "선택 평균수익(비용 후, %)": float(net_a.mean()), "비교군 평균(%)": float(net_b.mean()),
            "비용 후 초과(%p)": float(e.mean()), "승률(%)": float((e > 0).mean() * 100),
            "t": float(e.mean() / (sd / math.sqrt(n))) if n > 2 and sd > 0 else np.nan,
            "NW t(lag2)": lib.nw_t(e, 2), "95%CI 하단": lo, "95%CI 상단": hi,
            "회차 표준편차(%p)": float(sd) if n > 2 else np.nan,
            "연환산 변동성(%)": float(sd * math.sqrt(252.0 / H)) if n > 2 else np.nan,
            "최대낙폭(전략 복리, %)": mdd_pct(net_a), "최악 회차 초과(%p)": float(e.min())}


def ks_of(eng, phase, first_actual=None):
    return study.phase_ks(eng, H, phase)


# ───────────────────────── 모델 점수 ─────────────────────────
def load_comps():
    p = f"{WORK}/out/final/models.json"
    if os.path.exists(p):
        for m in json.load(open(p, encoding="utf-8")):
            if m["id"] in COMPS and m.get("comps"):
                COMPS[m["id"]] = list(m["comps"])
    return COMPS


def model_rows(eng, rs, ex, Erows_for_rank, ids=None):
    """6개 사전 고정 모델의 20일 격자 점수. 복합은 Erows_for_rank(날짜×종목 격자 행 마스크) 안에서 순위를 다시 낸다."""
    out = {}
    out["EXIST_base"] = ex["base"].to_numpy(dtype="float32") if ex is not None and "base" in ex else None
    out["EXIST_strict"] = ex["strict"].to_numpy(dtype="float32") if ex is not None and "strict" in ex else None
    out["IND_V_by_high"] = rs.get("V_by", H)
    for mid, comps in load_comps().items():
        out[mid] = composite_rows(rs, comps, H, Erows_for_rank)
    out["BENCH_RANDOM_TOP"] = np.random.default_rng(11 + H).random((len(eng.grid[H]), eng.N)).astype("float32")
    return out


def mrow(stage, model, phase, univ, rule, bound, cost, s, extra=None):
    r = {"단계": stage, "model_id": model, "모형 구분": MODEL_KIND.get(model, ""), "표본 구분": phase, "유니버스": univ, "체결 규칙": rule,
         "청산 결측 경계": bound, "비용(왕복 %)": cost}
    r.update(s)
    if extra:
        r.update(extra)
    return r


# ───────────────────────── 단위 1: 자료 품질 ─────────────────────────
def unit_fr2_q():
    out = out_dir("fr2_q")
    dates, codes = jload("dates.json"), jload("codes.json")
    Q = []

    def add(area, item, value=None, num=None, den=None, unit="", note=""):
        Q.append({"영역": area, "항목": item, "값": value, "분자": num, "분모": den, "단위": unit, "비고": note})

    # ── A. 재무 접수일 마스크 ──
    P = load_fin()
    A = ~np.isnat(P.act)
    CORR = ~np.isnat(P.corr)
    ym = pd.Index(P.months)
    year = (P.months // 12).astype(int)
    dg = json.load(open(f"{WORK}/prep/자료진단.json", encoding="utf-8"))
    old = {k: v for k, v in dg.items() if "접수" in k} or "키 없음"
    add("A 접수일", "03 진단 값(오류: 접수일 전체 / 매출 유효건수)", old, unit="%", note="분자에 재무값이 없는 접수일까지 포함돼 100%를 넘음")
    items = {"매출액": ["손익계산서.매출액"], "영업이익": ["손익계산서.영업이익"], "당기순이익": ["손익계산서.당기순이익"],
             "자본총계": ["재무상태표.자본총계"], "자산총계": ["재무상태표.자산총계"], "영업활동현금흐름": ["현금흐름.영업활동현금흐름"],
             "부채총계": ["재무상태표.부채총계"], "기말현금": ["현금흐름.기말현금"]}
    Ms = {}
    for nm, ks in items.items():
        if ks[0] in P.frames:
            Ms[nm] = np.isfinite(P.frames[ks[0]].to_numpy())
    for nm, M in Ms.items():
        n, d = int((M & A).sum()), int(M.sum())
        add("A 접수일", f"{nm}: 유효 관측 중 실제 최초접수일 있는 비율", (n / d * 100) if d else np.nan, n, d, "%", "분자 |M∩A|, 분모 |M| (코드·결산연월 중복 제거된 월 격자)")
        add("A 접수일", f"{nm}: 추정 접수일만(실제 접수일 없음)", int((M & ~A).sum()), int((M & ~A).sum()), d, "건", "공개 가능일은 추정(분기말+45일·결산+90일)")
        add("A 접수일", f"{nm}: 정정 접수 이력 있는 분기(값이 최신 정정본일 수 있음)", int((M & CORR).sum()), int((M & CORR).sum()), d, "건", "최초 수치 보존 자료 없음 → 엄밀한 PIT 아님")
    for nm, need in {"V_by(장부수익률)": ["자본총계"], "E_op_yoy(영업이익 YoY)": ["영업이익"], "V_cfo_ev": ["영업활동현금흐름", "부채총계", "기말현금"],
                     "복합 다중영역(재무 입력 합)": ["영업이익", "영업활동현금흐름", "부채총계", "기말현금"]}.items():
        M = np.ones_like(A, dtype=bool)
        for x in need:
            if x in Ms:
                M &= Ms[x]
        n, d = int((M & A).sum()), int(M.sum())
        add("A 접수일", f"{nm}: 필요 항목 교집합 중 실제 최초접수일 있는 비율", (n / d * 100) if d else np.nan, n, d, "%", "항목: " + ",".join(need))
        add("A 접수일", f"{nm}: 필요 항목 교집합 중 정정 이력 있는 비율", (int((M & CORR).sum()) / d * 100) if d else np.nan, int((M & CORR).sum()), d, "%", "보수적 제외 민감도 대상")
    M = Ms["매출액"]
    for y in sorted(set(year)):
        if y < 2010:
            continue
        mm = M & (year[:, None] == y)
        d = int(mm.sum())
        if d:
            add("A 접수일", f"매출액 실제 접수일 비율({y}결산연도)", (mm & A).sum() / d * 100, int((mm & A).sum()), d, "%")
    # 원본 수치 보존 여부(스냅샷 목록 확인)
    try:
        lj = json.loads(sh(["rclone", "lsjson", "-R", "--files-only", f"{SRC}/04_재무/KR_이전"]))
        mt = sorted(x["ModTime"][:10] for x in lj)
        add("A 접수일", "04_재무/KR_이전 스냅샷 파일 수", len(lj), unit="개", note=f"수정일 범위 {mt[0] if mt else '-'}~{mt[-1] if mt else '-'}; 12-06 이후 바뀐 파일만 보관 → 과거 최초 수치 복원 불가")
    except Exception as e:  # noqa: BLE001
        add("A 접수일", "04_재무/KR_이전 스냅샷 확인", "확인 실패", note=str(e)[:100])
    add("A 접수일", "최초 수치 보존 여부", "보존 안 됨(계산 불가) → 정정 이력 분기 제외 민감도로 대체", note="억지 복원 안 함")

    # ── B. 종목군 ──
    C = frame("C", dates, codes)
    VOL = frame("VOL", dates, codes)
    types, kb = load_types(codes)
    first = C.apply(lambda s: s.first_valid_index())
    last = C.apply(lambda s: s.last_valid_index())
    final_day = C.index[-1]
    add("B 종목군", "일봉 종목 수(패널)", len(codes), unit="개")
    ended = int((pd.to_datetime(last) < pd.to_datetime(final_day) - pd.Timedelta(days=7)).sum())
    add("B 종목군", "마지막 거래일이 최종일보다 7일 넘게 빠른 종목 수(종료 후보)", ended, unit="개", note="0이면 상장폐지 종목이 패널에 없다는 뜻(03 보고서의 '상장폐지 포함'은 잘못)")
    mt = sh(["rclone", "lsjson", "--files-only", f"{SRC}/02_일봉/KR"])
    mj = json.loads(mt)
    mm = pd.Series([x["ModTime"][:10] for x in mj]).value_counts().sort_index()
    add("B 종목군", "원시 일봉 파일 수정일 분포", json.dumps(mm.to_dict(), ensure_ascii=False), note="전부 최근 수집일 → 수집 시점 현재 종목 목록 기준(생존 종목만) 의심")
    for t, c in types.value_counts().items():
        add("B 종목군", f"종류별 코드 수: {t}", int(c), unit="개")
    U = load_arr("U")
    Uc = pd.DataFrame(U, index=dates, columns=codes)
    sd = Uc.sum()
    for t in types.unique():
        share = float(sd[types[types == t].index].sum() / max(sd.sum(), 1) * 100)
        add("B 종목군", f"03 유동성 통과 종목-일 중 비중: {t}", share, unit="%", note="03은 종류 제한 없이 적용(우선주·스팩·ETF 등 포함 가능)")
    fy = pd.Series(pd.to_datetime(first).dt.year).value_counts().sort_index()
    add("B 종목군", "첫 거래일 연도별 신규 코드 수", json.dumps({int(k): int(v) for k, v in fy.items()}), note="2010 첫 해 값은 자료 시작일 효과")
    halt = ((VOL == 0) & C.notna()).to_numpy().sum()
    add("B 종목군", "거래량 0인 종목-일(거래정지·무거래 후보)", int(halt), int(halt), int(C.notna().to_numpy().sum()), "건")
    # 공시 vs 일봉(상장폐지 편향 증거)
    try:
        rel = lib.load_actual_release(f"{RAW}/07_공시/KR")
        rc = rel.groupby("code")["first"].agg(["min", "max"])
        gone = rc.index.difference(pd.Index(codes))
        add("B 종목군", "정기보고서를 낸 코드 수(07_공시)", int(len(rc)), unit="개")
        add("B 종목군", "정기보고서는 있는데 일봉 패널에 없는 코드 수", int(len(gone)), unit="개", note="상장폐지·ETF 아님 등 구분 불가 — 단순 개수는 상장폐지 근거로 쓰지 않음")
        endy = pd.Series([str(x)[:4] for x in rc.loc[gone, "max"].fillna("")]).value_counts().sort_index()
        add("B 종목군", "위 코드의 마지막 정기보고서 접수 연도 분포", json.dumps({k: int(v) for k, v in endy.items()}, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        add("B 종목군", "공시 대비 일봉 패널 비교", "계산 실패", note=str(e)[:100])
    add("B 종목군", "시점별 투자 가능 종목군", "일봉 존재+유동성+현재 종류(보통주)", note="과거 시점 종류·상장 이력은 현재 스냅샷 소급 → 편향 위험(NA)")

    # ── C. 시총·수급 정합성 ──
    ma_ok = os.path.exists(f"{WORK}/prep/mcap_act.npy.zst")
    if ma_ok:
        MA = frame("mcap_act", dates, codes)
        obs = MA.notna()
        fd = obs.any(axis=1)
        first_act = fd[fd].index[0] if fd.any() else None
        add("C 시총", "실제 시총 첫 관측일", first_act)
        add("C 시총", "실제 시총 관측 종목-일", int(obs.to_numpy().sum()), unit="건")
        per = obs.sum(axis=1)
        per = per[per > 0]
        add("C 시총", "실제 시총이 있는 날의 종목 수 중앙값/최소/최대", f"{int(per.median())}/{int(per.min())}/{int(per.max())}")
        bars_days = [d for d in dates if first_act and d >= first_act]
        miss_days = [d for d in bars_days if d not in set(per.index)]
        add("C 시총", "일봉에 있는데 실제 시총이 없는 거래일 수", len(miss_days), unit="일", note="월 파일 갱신 간격 영향")
        shares = pd.Series(load_arr("shares"), index=codes)
        proxy = C.mul(shares, axis=1)
        ratio = (proxy / MA).replace([np.inf, -np.inf], np.nan)
        v = ratio.to_numpy()[obs.to_numpy()]
        v = v[np.isfinite(v)]
        add("C 시총", "현재 상장주식수×수정종가 / 실제 시총 분위수(5/25/50/75/95)", "/".join(f"{np.percentile(v, q):.3f}" for q in (5, 25, 50, 75, 95)))
        add("C 시총", "차이가 5% 넘는 종목-일 비율", float((np.abs(v - 1) > 0.05).mean() * 100), unit="%", note="추정 시총 결과는 참고이며 '실제 시총 검증'이 아님")
        mons = pd.Series(np.nanmedian(np.where(obs.to_numpy(), ratio.to_numpy(), np.nan), axis=1), index=dates)
        mm_ = mons.groupby(mons.index.str[:7]).median().dropna()
        add("C 시총", "월별 비율 중앙값(근사 vs 실제) 최소·최대", f"{mm_.min():.3f}/{mm_.max():.3f}", note="주식수 변동·수정주가 반영 차이")
        # KRX 원자료 단위·주기
        fs = sorted(glob.glob(f"{RAW}/15_KRX/상장주식수_시가총액/*/*.csv"))
        if fs:
            d0 = pd.read_csv(fs[-1], dtype=str, encoding="utf-8-sig")
            cap = lib.num(d0["시가총액"])
            shs = lib.num(d0["상장주식수"])
            add("C 시총", "KRX 월 파일 열", ",".join(d0.columns), note=f"최신 파일 {os.path.basename(fs[-1])} 행 {len(d0)}; 단위: 시총=원, 주식수=주(시총/주식수가 주가 수준인지로 확인)")
            add("C 시총", "KRX 시총/상장주식수 중앙값(원/주 — 주가 수준)", float((cap / shs).median()))
            add("C 시총", "KRX 파일 수·기간", f"{len(fs)}개, {os.path.basename(fs[0])}~{os.path.basename(fs[-1])}", note="일 단위 행(기준일), 월별 파일")
    else:
        add("C 시총", "실제 시총 자료", "없음")
    # 수급 단위·정합성
    for g in ("ind", "frg", "ins"):
        F = frame(f"flow_{g}", dates, codes).to_numpy()
        Vv = VOL.to_numpy()
        for y in ("2011", "2016", "2021", "2025"):
            sl = np.array([d[:4] == y for d in dates])
            a = F[sl]
            vv = Vv[sl]
            ok = np.isfinite(a) & (vv > 0)
            if ok.sum():
                rr = np.abs(a[ok]) / vv[ok]
                add("C 수급", f"{g} {y}: 순매수량/거래량 중앙값, 100% 초과 비율", f"{np.median(rr):.4f}, {float((rr > 1).mean() * 100):.2f}%", note="100% 초과가 많으면 단위·정합 문제")
            add("C 수급", f"{g} {y}: 결측 비율 / 정확히 0 비율(전체 종목-일 중)", f"{float(np.isnan(a).mean() * 100):.1f}% / {float((a == 0).mean() * 100):.1f}%")
    Fi, Ff, Fn = (frame(f"flow_{g}", dates, codes).to_numpy() for g in ("ind", "frg", "ins"))
    ok = np.isfinite(Fi) & np.isfinite(Ff) & np.isfinite(Fn) & (VOL.to_numpy() > 0)
    resid = np.abs(Fi + Ff + Fn)[ok] / VOL.to_numpy()[ok]
    add("C 수급", "개인+외국인+기관 순매수량 합 / 거래량 중앙값", float(np.median(resid)), note="기타법인·국가 등 제외분 때문에 0이 아닐 수 있음")
    gs = json.load(open(f"{WORK}/prep/flow_groups.json"))
    for g in gs:
        if g in ("ind", "frg", "ins"):
            continue
        F = frame(f"flow_{g}", dates, codes).to_numpy()
        okd = np.isfinite(F).any(axis=1)
        add("C 수급", f"세부 주체 {g}: 값이 있는 첫 날짜", dates[int(np.argmax(okd))] if okd.any() else "없음", note="세부 주체는 이 날짜 이전 이력 없음(0 아님·결측)")
    add("C 수급", "03에서 수정한 개인·외국인·기관 소스", "유지('투자자' 표 우선, 빈 상세 행은 결측)", note="추가 발견 시에만 재계산 — 이번에는 추가 결함 없음")
    # 수정주가 호가 단위
    O = frame("O", dates, codes).to_numpy()
    for y in ("2024", "2025", "2026"):
        sl = np.array([d[:4] == y for d in dates])
        p = O[sl]
        p = p[np.isfinite(p) & (p > 0)]
        tick = np.select([p < 2000, p < 5000, p < 20000, p < 50000, p < 200000, p < 500000], [1, 5, 10, 50, 100, 500], 1000)
        add("C 가격", f"{y} 수정 시가가 호가단위(2023-01 통합 기준) 배수인 비율", float((np.mod(np.round(p, 6), tick) == 0).mean() * 100), unit="%", note="수정주가는 기업행사 소급 조정 값이라 실제 지정가로 쓸 수 없음(비수정 가격 자료 없음)")
    for nm, nt in (("현재 상장주식수 소급", "시총 근사(2023-12 이전 전부) — 실제 시총과 혼합하지 않음"),
                   ("수정/원주가 혼용", "수익률은 수정주가, 시총 근사는 수정종가×현재 주식수 — 혼용"),
                   ("현시점 업종 소급", "업종·시장 구분은 현재 값을 과거에 적용"),
                   ("재무 최신 정정본", "최초 수치 아님(A 참고)")):
        add("C 편향", nm, "있음(분리 표시)", note=nt)
    pd.DataFrame(Q).to_csv(f"{out}/품질진단.csv", index=False, encoding="utf-8-sig")
    return {"rows": len(Q), "ended": ended}


# ───────────────────────── 단위 2: 공통 평가 계약·기존 모형 비교·국면 ─────────────────────────
def fin_rows(P, mcap_df, only):
    """재무 지표 일부만 20일 격자 행으로 다시 계산(P·시총 입력을 바꾼 민감도용)."""
    dates, codes = jload("dates.json"), jload("codes.json")
    gr = grids(len(dates))
    got = {}

    def sink(meta, S):
        iid = meta["indicator_id"]
        if iid in only:
            A = S.reindex(index=dates, columns=codes).to_numpy(dtype="float32", copy=True)
            A[~np.isfinite(A)] = np.nan
            got[iid] = A[gr[H]].copy()
    im.SINK = sink
    try:
        W = {"C": frame("C", dates, codes)}
        im.build_fin(W, P, [], mcap_df)
    finally:
        im.SINK = None
    isfin = load_arr("isfin")
    for k, v in got.items():
        if k[0] in "EVQ":
            v[:, isfin] = np.nan
    return got


def unit_fr2_cmp():
    out = out_dir("fr2_cmp")
    eng = make_engine()
    rs = RS()
    ex = load_exist_rows()
    dates, codes = eng.dates, eng.codes
    types, _ = load_types(codes)
    common = (types == "보통주").to_numpy()
    U20 = eng.U[eng.grid[H]]
    E1 = U20 & common[None, :]
    covered = np.zeros(eng.N, dtype=bool)
    if ex is not None and "base" in ex:
        covered = np.isfinite(ex["base"].to_numpy()).any(axis=0)
    E2 = E1 & covered[None, :] if covered.any() else E1
    log(f"공통 적격: 03 유동성 평균 {U20.sum(axis=1).mean():.0f}종목 → 보통주 {E1.sum(axis=1).mean():.0f} → 기존 점수 있는 코드 {E2.sum(axis=1).mean():.0f}")
    con = Contract(eng)
    rows = []
    # 03 기록(재현 비교용)
    old = None
    p = f"{WORK}/out/final/검증결과_원본.csv"
    if os.path.exists(p):
        old = pd.read_csv(p)
        old = old[(old["유니버스"] == "유동성 통과 전체(기존 기준)") & (old["선정"] == "상위 10%") & (old["보유일"] == 20) & (old["진입 방식"] == "open1")]
    first_actual = None
    if os.path.exists(f"{WORK}/prep/mcap_act.npy.zst"):
        MA = frame("mcap_act", dates, codes)
        fd = MA.notna().any(axis=1)
        first_actual = fd[fd].index[0] if fd.any() else None
    log("실제 시총 첫 관측일:", first_actual)
    mrows_U = model_rows(eng, rs, ex, U20)           # 03 방식(유동성 통과 안에서 순위)
    mrows_E = model_rows(eng, rs, ex, E2)             # 공통 적격 안에서 순위
    models = [m for m in MODEL_KIND if mrows_U.get(m) is not None]
    miss = [m for m in MODEL_KIND if mrows_U.get(m) is None]
    # 시장 국면(03과 같은 정의: 유동성 통과 동일가중 60일 시장수익, 고정)
    Rr = pd.DataFrame(eng.C).pct_change(fill_method=None)
    mk60 = ((1 + Rr.where(eng.U).mean(axis=1).fillna(0)).rolling(60).apply(np.prod, raw=True) - 1) * 100
    del Rr
    repro_diffs = []
    bypass = {}
    for ph in PH4:
        ks = ks_of(eng, ph, first_actual)
        if len(ks) == 0:
            continue
        for m in models:
            # S0: 03 엔진 재현(유동성 통과, 미체결 제외 평균)
            T0 = eng.run(mrows_U[m], H, "open1", SPEC, ks, "high")
            st0 = stats_of(T0, H, COST, with_ci=False)
            rec = {"회차수": st0.get("rounds"), "평균 선정수": st0.get("sel_mean"), "미체결 비중(%)": st0.get("unfilled_pct"), "선택 평균수익(비용 후, %)": st0.get("mean_ret"),
                   "비교군 평균(%)": st0.get("mean_bench"), "비용 후 초과(%p)": st0.get("excess_net"), "승률(%)": st0.get("hit"), "t": st0.get("t_net")}
            o = None
            if old is not None and ph in ("DEV", "VAL", "FINAL", "RECENT"):
                q = old[(old["model_id"] == m) & (old["표본 구분"] == ph)]
                if len(q):
                    o = q.iloc[0]
            ex_ = {}
            if o is not None:
                ex_ = {"03 비용 후 초과(%p)": float(o["비용 후 초과(%p)"]), "03 회차수": int(o["회차수"]), "03 t": float(o["t(비용 후)"]),
                       "03 대비 차이(%p)": rec["비용 후 초과(%p)"] - float(o["비용 후 초과(%p)"]), "03 체크포인트": "ckpt/final(검증결과_원본.csv)"}
                repro_diffs.append(abs(ex_["03 대비 차이(%p)"]))
            rows.append(mrow("S0 03 재현(03 엔진: 유동성 통과, 미체결 제외 평균)", m, ph, "03 유동성 통과 전체", "03: 정지만, 유효수익률 평균", "해당 없음", COST, rec, ex_))
            # S1 보통주만, S2 공통 적격(순위 재계산), 03 엔진
            for lab, Eu, MR in (("S1 +종목 유형(보통주만, 03 엔진)", E1, mrows_U), ("S2 +기존 점수 코드 공통(순위 재계산, 03 엔진)", E2, mrows_E)):
                # 03 엔진은 Uover 를 날짜 기준 전체 행렬로 받는다 — 격자 행 마스크를 날짜 행렬로 확장
                Ufull = np.zeros((eng.n, eng.N), dtype=bool)
                for kk, ii in enumerate(eng.grid[H]):
                    Ufull[ii] = Eu[kk]
                Tx = eng.run(MR[m], H, "open1", SPEC, ks, "high", Uover=Ufull)
                # 비교군도 같은 마스크로(03 방식은 eng.U 기준 → 마스크 적용 비교군으로 대체)
                Rm = eng.ret[(H, "open1")]
                bb = []
                for k in ks:
                    r = Rm[k][Eu[k]]
                    bb.append(np.nanmean(r) if np.isfinite(r).any() else np.nan)
                Tx = Tx.copy()
                Tx["b"] = np.array(bb)
                sx = stats_of(Tx, H, COST, with_ci=False)
                rows.append(mrow(lab, m, ph, "공통 적격" if "S2" in lab else "보통주+유동성", "03: 정지만, 유효수익률 평균", "해당 없음", COST,
                                 {"회차수": sx.get("rounds"), "평균 선정수": sx.get("sel_mean"), "미체결 비중(%)": sx.get("unfilled_pct"), "선택 평균수익(비용 후, %)": sx.get("mean_ret"),
                                  "비교군 평균(%)": sx.get("mean_bench"), "비용 후 초과(%p)": sx.get("excess_net"), "승률(%)": sx.get("hit"), "t": sx.get("t_net")}))
            # S3·S4 새 계약(공통 적격, 순위 재계산)
            for lab, lu in (("S3 새 계약(정지만 미체결)", False), ("S4 새 계약(+상한가 시초≥+29% 미체결) ★주 결과", True)):
                T = con.run(mrows_E[m], E2, ks, limit_up=lu)
                bypass[(lab[:2], m, ph)] = T
                for bound in ("opt", "con"):
                    for cost in ((0.3, 0.5, 0.8) if lab.startswith("S4") else (0.3,)):
                        s = summ(T, cost, bound)
                        extra = {}
                        if lab.startswith("S4") and bound == "opt" and cost == 0.3:
                            s2 = summ(T, cost, bound, bench_cost=True)
                            extra = {"비용 후 초과(비교군도 같은 비용, %p)": s2.get("비용 후 초과(%p)")}
                        rows.append(mrow(lab, m, ph, "공통 적격(보통주·유동성·기존 점수 코드)", "정지만" if not lu else "정지+상한가 시초", "낙관(재개 없음=마지막 거래가)" if bound == "opt" else "보수(재개 없음=-100%)", cost, s, extra))
    # 국면 분할(S4 주 결과, 낙관 경계, 비용 0.3)
    for m in models:
        for ph in ("ALL", "DEV", "VAL", "FINAL"):
            ks = study.phase_ks(eng, H, ph)
            T = con.run(mrows_E[m], E2, ks, limit_up=True)
            if len(T) == 0:
                continue
            T = T.copy()
            T["mk60"] = [mk60.iloc[eng.grid[H][int(k)]] for k in T["k"]]
            for lab, msk in (("상승장(60일 시장수익 +5% 초과)", T["mk60"] > 5), ("하락장(−5% 미만)", T["mk60"] < -5), ("횡보장(±5% 이내)", (T["mk60"] >= -5) & (T["mk60"] <= 5))):
                rows.append(mrow("E 국면(고정 정의, 사후 선택 금지)", m, ph, f"공통 적격 · {lab}", "정지+상한가 시초", "낙관", COST, summ(T[msk], COST, "opt")))
    # C. 실제 시총 공통 마스크(2023-12 이후) — 시총 사용 지표를 실제 시총만으로 재산출
    if first_actual is not None:
        P = load_fin()
        MAn = MA.copy()
        proxy = frame("C", dates, codes).mul(pd.Series(load_arr("shares"), index=codes), axis=1)
        mc_mixed = MAn.where(MAn.notna(), proxy)       # 03 ind_fin 과 같은 혼합 입력
        act_rows = fin_rows(P, MAn, {"V_by", "V_cfo_ev", "E_op_yoy"})
        Eact = E2 & np.isfinite(MAn.to_numpy()[eng.grid[H]])
        ks = ks_of(eng, "RECENT")
        base_rows = {i_: rs.get(i_, H) for i_ in ("V_by", "V_cfo_ev", "E_op_yoy")}
        for lab, FR in (("03 방식 점수(혼합 시총)", base_rows), ("실제 시총만 사용한 재산출", act_rows)):
            sc = {}
            sc["IND_V_by_high"] = FR["V_by"]
            for mid, comps in COMPS.items():
                R = []
                for c in comps:
                    A = (FR[c] if c in FR else rs.get(c, H)).astype("float32")
                    A = np.where(Eact, A, np.nan)
                    R.append(pd.DataFrame(A).rank(axis=1, pct=True).to_numpy(dtype="float32"))
                A = np.stack(R, 0)
                with np.errstate(all="ignore"):
                    mean = np.nanmean(A, axis=0)
                sc[mid] = np.where(np.isfinite(A).sum(axis=0) >= len(comps), mean, np.nan).astype("float32")
            for m, S in sc.items():
                T = con.run(S, Eact, ks, limit_up=True)
                rows.append(mrow(f"C 실제 시총 공통 마스크: {lab}", m, "RECENT(실제 시총 첫 관측일~)", "공통 적격 ∩ 실제 시총 관측", "정지+상한가 시초", "낙관", COST, summ(T, COST, "opt")))
            for m in ("EXIST_base", "EXIST_strict", "BENCH_RANDOM_TOP"):
                if mrows_E.get(m) is not None:
                    T = con.run(mrows_E[m], Eact, ks, limit_up=True)
                    note = "점수 재산출 불가(기존 모형이 시총 근사 사용) — 마스크만 적용, NA 취급" if m.startswith("EXIST") else "시총 미사용"
                    rows.append(mrow(f"C 실제 시총 공통 마스크: {lab}", m, "RECENT(실제 시총 첫 관측일~)", "공통 적격 ∩ 실제 시총 관측", "정지+상한가 시초", "낙관", COST, summ(T, COST, "opt"), {"비고": note}))
        for m in ("CMB_가격+수급_고정대표",):
            T = con.run(mrows_E[m], Eact, ks, limit_up=True)
            rows.append(mrow("C 실제 시총 공통 마스크: 시총 미사용 모형", m, "RECENT(실제 시총 첫 관측일~)", "공통 적격 ∩ 실제 시총 관측", "정지+상한가 시초", "낙관", COST, summ(T, COST, "opt")))
        # A 민감도: 실제 접수일만 / 정정 이력 분기 제외 (V_by, 다중영역)
        mcm = mc_mixed
        for lab, mk in (("실제 최초접수일 있는 분기만", ~np.isnat(P.act)), ("정정 접수 이력 있는 분기 제외", np.isnat(P.corr)), ("두 조건 모두", (~np.isnat(P.act)) & np.isnat(P.corr))):
            saved = {k: v.copy() for k, v in P.frames.items()}
            try:
                mdf = pd.DataFrame(~mk, index=P.months, columns=P.codes)
                for k in list(P.frames):
                    P.frames[k] = P.frames[k].mask(mdf)
                FR = fin_rows(P, mcm, {"V_by", "V_cfo_ev", "E_op_yoy"})
            finally:
                P.frames = saved
            sc = {"IND_V_by_high": FR["V_by"]}
            for mid, comps in COMPS.items():
                R = []
                for c in comps:
                    A = (FR[c] if c in FR else rs.get(c, H)).astype("float32")
                    A = np.where(E2, A, np.nan)
                    R.append(pd.DataFrame(A).rank(axis=1, pct=True).to_numpy(dtype="float32"))
                A = np.stack(R, 0)
                with np.errstate(all="ignore"):
                    mean = np.nanmean(A, axis=0)
                sc[mid] = np.where(np.isfinite(A).sum(axis=0) >= len(comps), mean, np.nan).astype("float32")
            for ph in ("DEV", "VAL", "FINAL"):
                ks = ks_of(eng, ph)
                for m, S in sc.items():
                    T = con.run(S, E2, ks, limit_up=True)
                    rows.append(mrow(f"A 접수일·정정 민감도: {lab}", m, ph, "공통 적격", "정지+상한가 시초", "낙관", COST, summ(T, COST, "opt")))
    # 5일 격자(03) 참고: 기존 모형은 20일 격자만 있어 5일 HAC 불가
    hp = f"{WORK}/out/final/겹침HAC.csv"
    if os.path.exists(hp):
        h5 = pd.read_csv(hp)
        mc = "model_id" if "model_id" in h5.columns else h5.columns[0]
        h5 = h5[h5[mc].isin(list(MODEL_KIND))].copy()
        h5.insert(0, "단계", "참고: 03 5일 격자 HAC(유니버스·계약 변경 전, 보간·재계산 아님)")
        h5 = h5.rename(columns={mc: "model_id"})
        rows.extend(h5.to_dict("records"))
    for m in MODEL_KIND:
        if m.startswith("EXIST"):
            rows.append({"단계": "참고: 03 5일 격자 HAC(유니버스·계약 변경 전)", "model_id": m, "모형 구분": MODEL_KIND[m], "표본 구분": "전체", "비고": "NA — 기존 점수는 20일 격자만 보존, 5일 격자 재산출은 하지 않음(보간 안 함)"})
    V = pd.DataFrame(rows)
    V.to_csv(f"{out}/공통비교.csv", index=False, encoding="utf-8-sig")
    # 회차별(주 결과) 압축본
    rr = []
    for (st, m, ph), T in bypass.items():
        if st == "S4" and len(T):
            t = T.drop(columns=["sel"], errors="ignore").copy()
            t["model_id"], t["표본 구분"] = m, ph
            t["신호일"] = [dates[i] for i in t["i"]]
            rr.append(t)
    if rr:
        pd.concat(rr).to_csv(f"{out}/회차별_S4.csv.gz", index=False, encoding="utf-8-sig", compression="gzip")
    json.dump({"공통 적격 평균 종목수": {"03 유동성": float(U20.sum(axis=1).mean()), "보통주": float(E1.sum(axis=1).mean()), "공통 적격": float(E2.sum(axis=1).mean())},
               "S0 재현 최대 절대차(%p)": float(max(repro_diffs)) if repro_diffs else None, "S0 재현 비교 건수": len(repro_diffs), "점수 없는 모델": miss,
               "실제 시총 첫 관측일": first_actual}, open(f"{out}/요약.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return {"rows": len(V), "repro_max_abs": float(max(repro_diffs)) if repro_diffs else None}


# ───────────────────────── 단위 3: 가격대 ─────────────────────────
def unit_fr2_px():
    out = out_dir("fr2_px")
    eng = make_engine()
    rs = RS()
    ex = load_exist_rows()
    if ex is None or "base" not in ex:
        raise RuntimeError("기존 모형 점수(exist) 없음 — 가격대 재점검 불가")
    dates, codes = eng.dates, eng.codes
    types, _ = load_types(codes)
    common = (types == "보통주").to_numpy()
    U20 = eng.U[eng.grid[H]]
    covered = np.isfinite(ex["base"].to_numpy()).any(axis=0)
    E2 = U20 & common[None, :] & covered[None, :]
    con = Contract(eng)
    W = {k: frame(k, dates, codes) for k in ("H", "L", "C")}
    C_, H_, L_ = W["C"], W["H"], W["L"]
    pc = C_.shift(1)
    tr = pd.DataFrame(np.fmax(np.fmax((H_ - L_).to_numpy(), (H_ - pc).abs().to_numpy()), (L_ - pc).abs().to_numpy()), index=C_.index, columns=C_.columns)
    W["ATR14"] = tr.rolling(14, min_periods=10).mean().astype("float32")
    A = pricebands.prepare(eng, W, {})
    del W, tr, pc
    S = ex["base"].to_numpy(dtype="float32")
    meth = list(pricebands.make_methods())
    n = eng.n
    rows, detail = [], []
    for ph in ("DEV", "VAL", "FINAL"):
        ks = study.phase_ks(eng, H, ph)
        T = con.run(S, E2, ks, limit_up=True)
        sel = {int(r.k): r.sel for r in T.itertuples()}
        Dd = pricebands.run_bands(eng, A, sel, list(sel))
        bk = T.set_index("k")
        # 청산가 재계산(재개·결측 처리 포함)
        per = {}
        for r in Dd.itertuples(index=False):
            if not r.fill:
                continue
            tf, j, i = int(r.tf), int(r.j), int(r.i)
            te_h = tf + H - 1
            te_c = i + H
            vals = {}
            for lab, te in (("hold", te_h), ("common", te_c)):
                if te >= n:
                    vals[lab] = (np.nan, np.nan)
                    continue
                c = eng.C[te, j]
                if np.isfinite(c):
                    vals[lab] = (c, c)
                else:
                    bf = con.Cbf[te, j]
                    vals[lab] = (bf, bf) if np.isfinite(bf) else (con.Cff[te, j], 0.0)
            per[(int(r.k), j, r.method)] = (r.price, vals)
        for mid in meth:
            g = Dd[Dd["method"] == mid]
            nsel_tot = len(g)
            f = g[g["fill"]]
            rec_r = []
            for k, gk in g.groupby("k"):
                nsel = len(gk)
                ff = gk[gk["fill"]]
                aggs = {}
                for lab in ("hold", "common"):
                    for bi, bnd in enumerate(("opt", "con")):
                        ret = []
                        for r in ff.itertuples(index=False):
                            pf, vals = per[(int(k), int(r.j), mid)]
                            ex_p = vals[lab][bi]
                            ret.append((ex_p / pf - 1) * 100 if np.isfinite(ex_p) and pf > 0 else np.nan)
                        ret = np.array(ret, dtype=float)
                        aggs[(lab, bnd)] = float(np.nansum(ret) / nsel)
                b = {"opt": bk.at[k, "b_opt"], "con": bk.at[k, "b_con"]}
                fill_share = len(ff) / nsel
                rec_r.append({"k": k, "nsel": nsel, "fill": len(ff), "fill_share": fill_share, **{f"{l}_{bn}": aggs[(l, bn)] for l in ("hold", "common") for bn in ("opt", "con")},
                              "b_opt": b["opt"], "b_con": b["con"]})
            R = pd.DataFrame(rec_r)
            row = {"표본 구분": ph, "method_id": mid, "방식 설명": pricebands.make_methods()[mid][1], "선정 종목-회차 수": nsel_tot, "체결 수": len(f),
                   "진입률(%)": len(f) / max(nsel_tot, 1) * 100, "회차수": len(R)}
            if len(R):
                for lab in ("hold", "common"):
                    e = R[f"{lab}_opt"] - COST * R["fill_share"] - R["b_opt"]
                    sd = e.std(ddof=1) if len(e) > 2 else np.nan
                    row[f"{'체결일부터 20일 보유' if lab == 'hold' else '공통 청산일(신호일+20)'}: 미체결=현금 비용 후 초과(낙관, %p)"] = float(e.mean())
                    row[f"{'체결일부터 20일 보유' if lab == 'hold' else '공통 청산일(신호일+20)'}: t"] = float(e.mean() / (sd / math.sqrt(len(e)))) if len(e) > 2 and sd > 0 else np.nan
                    e2 = R[f"{lab}_con"] - COST * R["fill_share"] - R["b_con"]
                    row[f"{'체결일부터 20일 보유' if lab == 'hold' else '공통 청산일(신호일+20)'}: 보수 경계 비용 후 초과(%p)"] = float(e2.mean())
            if len(f):
                row["체결가/신호일종가-1 평균(%)"] = float(f["slip"].mean() * 100)
                row["평균 대기일"] = float(f["wait"].mean())
                row["갭 체결 비율(%)"] = float(f["gap"].mean() * 100)
                row["MAE 평균(%)"], row["MFE 평균(%)"] = float(f["mae"].mean()), float(f["mfe"].mean())
                row["MAE 중앙값(%)"], row["MFE 중앙값(%)"] = float(f["mae"].median()), float(f["mfe"].median())
                vc = f["risk"].value_counts(normalize=True) * 100
                row["−2×ATR 위험구간 도달(%) [진단, 손절 수익률 아님]"] = float(vc.get("도달", 0.0))
                row["위험 불확실(%)"], row["위험 미도달(%)"] = float(vc.get("불확실", 0.0)), float(vc.get("미도달", 0.0))
                if mid != "M0_market":
                    base = Dd[(Dd["method"] == "M0_market") & Dd["fill"]].set_index(["k", "j"])
                    mm_ = f.set_index(["k", "j"]).join(base[["price"]].rename(columns={"price": "m0p"}), how="inner")
                    pr, ex_c = [], []
                    for (k, j), r in mm_.iterrows():
                        p1, v1 = per[(int(k), int(j), mid)]
                        p0, v0 = per[(int(k), int(j), "M0_market")]
                        a1, a0 = v1["common"][0], v0["common"][0]
                        if np.isfinite(a1) and np.isfinite(a0):
                            ex_c.append((a1 / p1 - 1) * 100 - (a0 / p0 - 1) * 100)
                    row["같은 종목·같은 청산일 시장가 대비(체결분, %p)"] = float(np.mean(ex_c)) if ex_c else np.nan
            row["미체결 사유"] = "; ".join(f"{a} {b}" for a, b in g[~g["fill"]]["reason"].value_counts().items())
            rows.append(row)
        log(f"가격대 재점검 {ph} 완료")
    notes = [
        ("계약 점검", "03 aggregate: 체결분 평균과 '미체결=현금'을 따로 계산했으나 비용을 선정 전체에 적용하고 비교군은 유효 수익률 평균 — 새 계약은 비용을 체결분에만 적용하고 비교군도 같은 현금 규칙"),
        ("계약 점검", "체결일부터 20일 보유는 청산일이 방식마다 달라 시장가와 기간이 어긋남 → 공통 청산일(신호일+20) 기준을 함께 보고"),
        ("계약 점검", "위험구간(진입가−2×ATR14) 도달은 실제 청산 규칙이 아닌 위험도달 진단이며 손절 수익률이 아님"),
        ("계약 점검", "수정주가로 계산한 가격대는 비수정 가격·호가단위 자료가 없어 실제 지정가로 제시할 수 없음 — 참고용 가격대, 적정가/매수가/위험 기준 구분 없음, 수익성 주장 금지"),
    ]
    for a, b in notes:
        rows.append({"표본 구분": a, "method_id": "-", "방식 설명": b})
    pd.DataFrame(rows).to_csv(f"{out}/가격대비교.csv", index=False, encoding="utf-8-sig")
    return {"rows": len(rows)}


UNITS_FR2 = {"fr2_q": unit_fr2_q, "fr2_cmp": unit_fr2_cmp, "fr2_px": unit_fr2_px}

if __name__ == "__main__":
    name = sys.argv[1]
    t = time.time()
    r = dict(UNITS_FR2[name]() or {})
    import resource
    r["seconds"] = round(time.time() - t, 1)
    r["peak_self_gb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2)
    os.makedirs(WORK, exist_ok=True)
    json.dump(r, open(f"{WORK}/result_{name}.json", "w", encoding="utf-8"), ensure_ascii=False, default=str)
