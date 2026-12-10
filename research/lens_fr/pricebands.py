"""매수 검토 가격대 검증 — 일봉만 사용. 사후 고점·저점으로 가격대를 만들지 않는다(모든 수준은 신호일 종가까지의 자료).

주문 모형(신호일 i 의 선정 종목, 대기 기간 W 거래일 = i+1..i+W)
- 지정가 매수 L: 하루의 시가가 L 이하이면 시가 체결(갭 하락 — 불리/유리 모두 기록), 아니면 저가가 L 이하일 때 L 체결.
- 돌파 매수(스톱) S: 시가가 S 이상이면 시가 체결, 아니면 고가가 S 이상일 때 S 체결.
- 거래정지(거래량 0)·상한가 시초(시가/전일종가 ≥ +29%) 날은 체결 불가로 본다.
- 체결일 t_f 포함 h 거래일 보유(t_f+h-1 종가 청산). 시장가(M0)는 i+1 시가 체결이라 기존 'open1' 과 같다.
- 위험 구간 = 체결가 - 2×ATR14(신호일). 같은 날 저가가 닿았는데 순서를 알 수 없으면(돌파 체결일 등) '불확실'로 따로 센다.
"""
import numpy as np
import pandas as pd

WIN = 5
HS = (5, 20, 60)
RISK_K = 2.0


def make_methods():
    """method_id → (종류, 설명). 수준 계산은 level()."""
    return {
        "M0_market": ("mkt", "다음 거래일 시가(시장가)"),
        "PB1_atr05": ("lim", "신호일 종가-0.5×ATR14 지정가"),
        "PB1_atr10": ("lim", "신호일 종가-1.0×ATR14 지정가"),
        "PB2_ma20": ("lim", "MA20 지정가(종가가 MA20 아래면 신호일 종가)"),
        "PB2_ma60": ("lim", "MA60 지정가(종가가 MA60 아래면 신호일 종가)"),
        "BO1_hh20": ("stop", "20일 최고가 돌파 매수(스톱)"),
        "VP1_vwap60": ("lim", "60일 거래량가중평균가(종가 기준 근사) 지정가(종가가 그 아래면 신호일 종가)"),
    }


def level(mid, i, j, A):
    C = A["C"][i, j]
    atr = A["ATR"][i, j]
    if mid == "M0_market":
        return np.nan
    if mid == "PB1_atr05":
        return C - 0.5 * atr
    if mid == "PB1_atr10":
        return C - 1.0 * atr
    if mid == "PB2_ma20":
        m = A["MA20"][i, j]
        return min(C, m)
    if mid == "PB2_ma60":
        m = A["MA60"][i, j]
        return min(C, m)
    if mid == "BO1_hh20":
        return A["HH20"][i, j]
    if mid == "VP1_vwap60":
        v = A["VWAP60"][i, j]
        return min(C, v)
    return np.nan


def prepare(eng, W, extra):
    """엔진 배열 + 고가·저가·ATR·이동평균·VWAP60·20일 최고가(신호일 종가까지)."""
    idx, cols = eng.dates, eng.codes
    f = lambda k: W[k].reindex(index=idx, columns=cols).to_numpy(dtype="float64")
    C = pd.DataFrame(eng.C, index=idx, columns=cols)
    VOL = pd.DataFrame(eng.VOL, index=idx, columns=cols)
    HHdf = W["H"].reindex(index=idx, columns=cols)
    A = {"O": eng.O, "C": eng.C, "H": f("H"), "L": f("L"), "VOL": eng.VOL, "ATR": f("ATR14"),
         "MA20": C.rolling(20, min_periods=16).mean().to_numpy(), "MA60": C.rolling(60, min_periods=48).mean().to_numpy(),
         "HH20": HHdf.rolling(20, min_periods=16).max().to_numpy(dtype="float64"),
         "VWAP60": ((C * VOL).rolling(60, min_periods=48).sum() / VOL.rolling(60, min_periods=48).sum()).to_numpy()}
    A.update(extra or {})
    return A


def simulate(A, i, j, mid, kind, n):
    """한 종목·한 방법. → dict(체결일, 체결가, 사유, h별 수익률, MAE, MFE, 위험도달 구분). 체결 못 하면 fill=False."""
    O, H, L, C, VOL = A["O"], A["H"], A["L"], A["C"], A["VOL"]
    atr = A["ATR"][i, j]
    res = {"fill": False, "reason": "대기기간 내 미접촉"}
    if not np.isfinite(atr) or not np.isfinite(C[i, j]) or atr <= 0:
        res["reason"] = "지표 결측"
        return res
    lv = level(mid, i, j, A)
    if kind != "mkt" and not np.isfinite(lv):
        res["reason"] = "지표 결측"
        return res
    days = [i + 1] if kind == "mkt" else range(i + 1, min(i + 1 + WIN, n))
    tf = pf = None
    blocked = 0
    for t in days:
        if t >= n:
            break
        if not (VOL[t, j] > 0) or not np.isfinite(O[t, j]):
            blocked += 1
            continue
        if O[t, j] / C[t - 1, j] >= 1.29:          # 상한가 시초
            blocked += 1
            continue
        if kind == "mkt":
            tf, pf = t, O[t, j]
        elif kind == "lim":
            if O[t, j] <= lv:
                tf, pf = t, O[t, j]
            elif L[t, j] <= lv:
                tf, pf = t, lv
        else:
            if O[t, j] >= lv:
                tf, pf = t, O[t, j]
            elif H[t, j] >= lv:
                tf, pf = t, lv
        if tf is not None:
            break
    if tf is None:
        res["reason"] = "거래정지·상한가 시초로 체결 불가" if blocked == len(list(days)) and blocked > 0 else "대기기간 내 미접촉"
        return res
    gap = (kind == "lim" and O[tf, j] <= lv and O[tf, j] < lv) or (kind == "stop" and O[tf, j] > lv)
    out = {"fill": True, "reason": "", "tf": tf, "price": pf, "wait": tf - (i + 1), "gap": bool(gap),
           "slip": pf / C[i, j] - 1}
    stop = pf - RISK_K * atr
    for h in HS:
        te = tf + h - 1
        if te >= n:
            out[f"r{h}"] = np.nan
            continue
        c = C[te, j]
        out[f"r{h}"] = (c / pf - 1) * 100 if np.isfinite(c) else np.nan
    te = min(tf + 19, n - 1)
    seg_l, seg_h = L[tf:te + 1, j], H[tf:te + 1, j]
    out["mae"] = (np.nanmin(seg_l) / pf - 1) * 100 if np.isfinite(seg_l).any() else np.nan
    out["mfe"] = (np.nanmax(seg_h) / pf - 1) * 100 if np.isfinite(seg_h).any() else np.nan
    # 위험 구간 도달(20일 안): 체결일 이후 확정, 체결일 당일은 순서를 아는 경우만 확정
    later = L[tf + 1:te + 1, j]
    hit_later = bool(np.isfinite(later).any() and np.nanmin(later) <= stop)
    day_low = L[tf, j]
    same_day = bool(np.isfinite(day_low) and day_low <= stop)
    ordered = kind == "mkt" or (kind == "lim") or (kind == "stop" and O[tf, j] > lv)   # 돌파 체결일은 순서 불명
    out["risk"] = "도달" if (hit_later or (same_day and ordered)) else ("불확실" if same_day else "미도달")
    return out


def run_bands(eng, A, sel_by_k, ks, h_grid=20):
    """sel_by_k: {k: 선정 종목 위치 배열}. → 종목별 결과 표(방법×종목×회차)."""
    meths = make_methods()
    rows = []
    n = eng.n
    for k in ks:
        sel = sel_by_k.get(k)
        if sel is None:
            continue
        i = eng.grid[h_grid][k]
        for j in sel:
            for mid, (kind, _) in meths.items():
                r = simulate(A, i, j, mid, kind, n)
                r.update({"k": k, "i": i, "j": int(j), "method": mid})
                rows.append(r)
    return pd.DataFrame(rows)


def aggregate(D, T, cost=0.3, label=""):
    """종목 표 D → 방법별 요약. T: 엔진 회차 표(k, b = 비교군 평균 %)."""
    out = []
    if D is None or len(D) == 0:
        return out
    base = D[D["method"] == "M0_market"].set_index(["k", "j"])
    bmap = T.set_index("k")["b"].to_dict()
    for mid, g in D.groupby("method"):
        nsel = len(g)
        f = g[g["fill"]]
        row = {"method_id": mid, "선정 종목수(회차합)": nsel, "체결수": len(f), "진입가능률(%)": len(f) / max(nsel, 1) * 100}
        if len(f):
            row["평균 대기일"] = float(f["wait"].mean())
            row["갭 체결 비율(%)"] = float(f["gap"].mean() * 100)
            row["평균 체결가/신호일종가-1(%)"] = float(f["slip"].mean() * 100)
            for h in HS:
                rr = f[f"r{h}"].dropna()
                row[f"{h}일 평균(%)"] = float(rr.mean()) if len(rr) else np.nan
                row[f"{h}일 중앙값(%)"] = float(rr.median()) if len(rr) else np.nan
            row["MAE 평균(%)"] = float(f["mae"].mean())
            row["MFE 평균(%)"] = float(f["mfe"].mean())
            row["MAE 중앙값(%)"] = float(f["mae"].median())
            row["MFE 중앙값(%)"] = float(f["mfe"].median())
            vc = f["risk"].value_counts(normalize=True) * 100
            row["위험구간 도달(%)"] = float(vc.get("도달", 0.0))
            row["위험 불확실(%)"] = float(vc.get("불확실", 0.0))
            row["위험 미도달(%)"] = float(vc.get("미도달", 0.0))
            # 같은 종목·회차 시장가(M0) 대비 — 체결된 것만 짝지어 비교
            if mid != "M0_market":
                m = f.set_index(["k", "j"]).join(base[["r20"]].rename(columns={"r20": "m0_r20"}), how="left")
                d = (m["r20"] - m["m0_r20"]).dropna()
                row["같은 종목 시장가 대비 20일 차이(%p)"] = float(d.mean()) if len(d) else np.nan
            # 회차별 (체결 평균 / 미체결=현금) 과 비교군
            per = f.groupby("k")["r20"].agg(["mean", "count"])
            tot = g.groupby("k").size()
            ex_f, ex_cash = [], []
            for k, rr in per.iterrows():
                b = bmap.get(k, np.nan)
                if not np.isfinite(b) or not np.isfinite(rr["mean"]):
                    continue
                ex_f.append(rr["mean"] - b - cost)
                ex_cash.append(rr["mean"] * rr["count"] / tot[k] - b - cost)
            row["회차수"] = len(ex_f)
            row["체결분 평균 초과(비용 후, %p)"] = float(np.mean(ex_f)) if ex_f else np.nan
            row["미체결=현금 초과(비용 후, %p)"] = float(np.mean(ex_cash)) if ex_cash else np.nan
        rs = g[~g["fill"]]["reason"].value_counts()
        row["미체결 사유"] = "; ".join(f"{a} {b}" for a, b in rs.items()) if len(rs) else ""
        out.append(row)
    return out
