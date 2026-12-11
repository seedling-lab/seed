"""생존 편향 제거 재검증(SEED-20261211-KRX-SURV). 기준은 00_사전설정.md(결과 보기 전 고정).

KRX 일별매매(상장폐지 포함)로 패널을 만들고, research/report_fix/compare.py 의 점수 계산을 그대로 쓴다.
차이: 청산일 가격이 없으면(상장폐지·정지) 보유 기간 안 마지막 거래 종가로 청산. 시가총액은 KRX 실제 값.
운영 코드·추천기록·보고서는 건드리지 않는다. 결과에는 종목 코드·가격을 쓰지 않는다(개수·비율·통계만).
"""
import argparse
import glob
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from seed import quant as q
from seed.finfactors import fin_codes_from_index, load_fin_long
from seed.newfactors import new_factors
from seed.oos_check import BACK_END, BACK_START, FRONT_END, FRONT_START, PASS_HIT, PASS_MEAN, RECENT_START
from research.report_fix.compare import fin_set, judge, load_release, score_variant, sg, summ

COST = 0.30
CANDS = [("S0", "P0"), ("S1", "P0"), ("S0", "P1"), ("S1", "P1")]
NUM = ["TDD_CLSPRC", "CMPPREVDD_PRC", "TDD_OPNPRC", "ACC_TRDVAL", "MKTCAP"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def krx_panel(src):
    parts = []
    for p in sorted(glob.glob(os.path.join(src, "*", "*.csv"))):
        d = pd.read_csv(p, encoding="utf-8-sig", dtype=str, usecols=["BAS_DD", "ISU_CD"] + NUM)
        for c in NUM:
            d[c] = pd.to_numeric(d[c].str.replace(",", ""), errors="coerce")
        parts.append(d)
    a = pd.concat(parts, ignore_index=True)
    a = a.drop_duplicates(["BAS_DD", "ISU_CD"]).sort_values(["ISU_CD", "BAS_DD"])
    a["code"] = a["ISU_CD"].str.strip().str.zfill(6)
    a["date"] = a["BAS_DD"].str[:4] + "-" + a["BAS_DD"].str[4:6] + "-" + a["BAS_DD"].str[6:8]
    cl = a["TDD_CLSPRC"].where(a["TDD_CLSPRC"] > 0)
    base = cl - a["CMPPREVDD_PRC"]
    r = (cl / base.where(base > 0) - 1).replace([np.inf, -np.inf], np.nan)
    r = r.where(r.abs() < 3)     # 비정상 값 방어(상하한 30%, 신규 상장 첫날만 큼)
    a["r"] = r.fillna(0.0)
    a["lr"] = np.log1p(a["r"])
    g = a.groupby("code", sort=False)
    cum = g["lr"].cumsum()
    last = g["lr"].transform("sum")
    last_close = g["TDD_CLSPRC"].transform(lambda s: s[s > 0].iloc[-1] if (s > 0).any() else np.nan)
    a["close"] = (np.exp(cum - last) * last_close).where(cl.notna())
    op = a["TDD_OPNPRC"].where(a["TDD_OPNPRC"] > 0)
    a["open"] = a["close"] * op / cl
    a["value"] = a["ACC_TRDVAL"]
    a["mcap"] = a["MKTCAP"]
    return a[["date", "code", "close", "open", "value", "mcap"]].reset_index(drop=True)


def rounds(f, U, C, O, CX, dates, S, is_fin, lo, hi, cost=COST, dl=None):
    """compare.rounds 와 같고, 청산가만 CX(보유 기간 안 마지막 거래 종가까지 앞으로 채운 종가)."""
    rows = []
    n = len(dates)
    for i in range(252, n - q.H, q.H):
        d = dates[i]
        if i + 1 + q.H >= n or d < lo or dates[i + 1 + q.H] > hi:
            continue
        sc, kind = score_variant(f, U, d, S, is_fin)
        bench = U.loc[d][U.loc[d]].index
        rec = {"신호일": d}
        if len(sc) < 50 or len(bench) < 50:
            rows.append({**rec, "유효": 0})
            continue
        top = list(sc[sc >= sc.quantile(1 - q.TOP)].index)
        buy = O.iloc[i + 1]
        r = (CX.iloc[i + 1 + q.H] / buy - 1).replace([np.inf, -np.inf], np.nan)
        a, b = r.reindex(top).mean(), r.reindex(bench).mean()
        k = kind.reindex(top)
        gone = 0
        if dl is not None:
            end = dates[i + 1 + q.H]
            gone = int(sum(1 for c in top if c in dl and dl[c] <= end))
        rows.append({**rec, "유효": int(np.isfinite(a) and np.isfinite(b)), "선택수": len(top),
                     "가격만": int((k == "price_only").sum()), "재무만": int((k == "fin_only").sum()),
                     "금융업": int(is_fin.reindex(top).fillna(False).sum()), "폐지": gone,
                     "a": a * 100, "b": b * 100, "e": (a - b) * 100 - cost})
    return pd.DataFrame(rows)


def prepare(df, info_df, codes, fin_src, rel, mcap_wide=None):
    df = df[df["date"] >= q.START["KR"]]
    C, V, base_f, U, fwd = q.factors(df, "KR")
    Cc, Vc, R, O, IND, IDXR, MCAP, diag = q.candidate_inputs(df, info_df)
    if mcap_wide is not None:
        MCAP = mcap_wide.reindex_like(C)
    U = U.fillna(False)
    is_fin = IND.reindex(C.columns).isin(codes)
    f0 = {k: v.reindex_like(C) for k, v in base_f.items()}
    f0.update({k: v.reindex_like(C) for k, v in new_factors(Cc, Vc, R, O, IND, IDXR).items()})
    fin_long = load_fin_long(fin_src, C.columns)
    FS = {"P0": fin_set(fin_long, C, MCAP, IND, codes)}
    if rel is not None and len(rel):
        FS["P1"] = fin_set(fin_long, C, MCAP, IND, codes, rel, "act")
    CX = C.ffill(limit=q.H + 1)
    return C, O, CX, U, is_fin, f0, FS, set(fin_long["code"].unique()) if len(fin_long) else set()


def evaluate(tag, C, O, CX, U, is_fin, f0, FS, out, dl=None, cands=CANDS):
    dates = list(C.index)
    res = {}
    for S, P in cands:
        if P not in FS:
            continue
        f = {**f0, **FS[P]}
        key = f"{S}·{P}"
        log(tag, "계산", key)
        Rb = rounds(f, U, C, O, CX, dates, S, is_fin, BACK_START, BACK_END, dl=dl)
        Rf = rounds(f, U, C, O, CX, dates, S, is_fin, FRONT_START, FRONT_END, dl=dl)
        Rb5 = rounds(f, U, C, O, CX, dates, S, is_fin, BACK_START, BACK_END, cost=0.5, dl=dl)
        res[key] = {"back": summ(Rb), "front": summ(Rf), "back05": summ(Rb5)}
        if dl is not None and len(Rb) and "폐지" in Rb:
            v = Rb[Rb["유효"] == 1]
            res[key]["back"]["폐지비율"] = round(float(v["폐지"].sum() / max(v["선택수"].sum(), 1) * 100), 3)
        Rb.to_csv(out / f"회차_{tag}_{S}_{P}_뒤.csv", index=False, encoding="utf-8-sig")
    return res


def run(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    notes = []
    info_df = q.load_info(a.info)
    codes = fin_codes_from_index(a.idx)
    if not codes:
        raise SystemExit("업종지수 파일 없음 — 금융업 구분 불가")
    rel = load_release(a.rel) if a.rel and os.path.isdir(a.rel) else None

    log("KRX 패널 만들기")
    kp = krx_panel(a.krx)
    last_day = kp["date"].max()
    lastd = kp.dropna(subset=["close"]).groupby("code")["date"].max()
    dl = {c: d for c, d in lastd.items() if d < last_day}
    notes.append(f"KRX 패널: {kp['code'].nunique():,}종목 · {kp['date'].nunique():,}거래일 ({kp['date'].min()}~{last_day}) · "
                 f"중간에 사라진 종목(상장폐지 등) {len(dl):,}개")
    mcw = kp.pivot(index="date", columns="code", values="mcap").sort_index()
    C, O, CX, U, is_fin, f0, FS, fin_codes = prepare(kp, info_df, codes, a.fin, rel, mcw)

    # 진단: 유동성 통과 종목 중 재무 없는 비율, 그중 뒤에 사라진 비율(뒤 기간 신호일 기준)
    dates = list(C.index)
    sig = [dates[i] for i in range(252, len(dates) - q.H, q.H) if BACK_START <= dates[i] <= BACK_END]
    tot = nof = nof_dl = dl_all = 0
    for d in sig:
        u = U.loc[d][U.loc[d]].index
        tot += len(u)
        nf = [c for c in u if c not in fin_codes]
        nof += len(nf)
        nof_dl += sum(1 for c in nf if c in dl)
        dl_all += sum(1 for c in u if c in dl)
    notes.append(f"뒤 기간 유동성 통과 종목·회차 {tot:,} 중 재무 파일 없음 {nof / max(tot, 1) * 100:.1f}%, "
                 f"그중 뒤에 사라진 종목 {nof_dl / max(nof, 1) * 100:.1f}% · 전체 중 뒤에 사라진 종목 {dl_all / max(tot, 1) * 100:.1f}%")
    sur = [c for c in dl if c in fin_codes]
    notes.append(f"사라진 종목 {len(dl):,}개 중 재무 파일 있는 것 {len(sur):,}개")

    res = {f"KRX {k}": v for k, v in evaluate("KRX", C, O, CX, U, is_fin, f0, FS, out, dl=dl).items()}

    if a.panel and os.path.exists(a.panel):
        log("참고: 메리츠 패널")
        mp = q.load_panel(a.panel)
        n = mp.groupby("date")["code"].count().sort_index()
        full = n[n >= 0.8 * n.tail(30).median()]
        mp = mp[mp["date"] <= full.index[-1]]
        C2, O2, CX2, U2, f2, f02, FS2, _ = prepare(mp, info_df, codes, a.fin, None)
        r2 = evaluate("메리츠", C2, O2, CX2, U2, f2, f02, FS2, out, cands=[("S0", "P0"), ("S1", "P0")])
        res.update({f"메리츠(참고) {k}": v for k, v in r2.items()})

    base = res["KRX S0·P0"]
    b = base["back"]
    A = {"순초과 ≥ +0.30%p": b.get("e") is not None and b["e"] >= PASS_MEAN,
         "이긴 회차 ≥ 55%": b.get("hit") is not None and b["hit"] >= PASS_HIT,
         "최근 3년 > 0": b.get("recent") is not None and b["recent"] > 0}
    verdicts = {k: judge(v, base) for k, v in res.items() if k.startswith("KRX") and k != "KRX S0·P0"}
    json.dump({"결과": res, "판정A": A, "판정B": {k: {"기준": c, "통과": ok} for k, (c, ok) in verdicts.items()}, "메모": notes},
              open(out / "요약.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    L = ["# 생존 편향 제거 재검증 결과", "", "기준은 `00_사전설정.md`(결과 보기 전 고정). 진입 = 신호 다음 거래일 시가, 20거래일 보유, 비용 0.3%, 청산가 없으면 보유 기간 안 마지막 거래 종가.", ""]
    L += [f"- {x}" for x in notes] + [""]
    L.append("| 후보 | 뒤 회수 | 뒤 순초과 | 이긴 비율 | 최근 3년 | 앞 순초과 | 뒤 비용0.5% | 최악 회차 | 상위 중 가격만·재무만·금융업 | 상위 중 보유 중 폐지 | 판정B |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for k, v in res.items():
        bb, fr, b5 = v["back"], v.get("front", {}), v.get("back05", {})
        vd = "기준" if k == "KRX S0·P0" else ("참고" if k not in verdicts else ("통과" if verdicts[k][1] else "미달(" + ",".join(x[0] for x, ok in verdicts[k][0].items() if not ok) + ")"))
        mix = f"{sg(bb.get('가격만비율'), '%', 1)}·{sg(bb.get('재무만비율'), '%', 1)}·{sg(bb.get('금융업비율'), '%', 1)}"
        L.append(f"| {k} | {bb.get('n')} | {sg(bb.get('e'))} | {sg(bb.get('hit'), '%', 1)} | {sg(bb.get('recent'))} | "
                 f"{sg(fr.get('e'))} | {sg(b5.get('e'))} | {sg(bb.get('worst'))} | {mix} | {sg(bb.get('폐지비율'), '%', 2)} | {vd} |")
    L += ["", "판정A(현행 유지, 12번 기준): " + " · ".join(f"{k} {'통과' if ok else '미달'}" for k, ok in A.items())
          + f" → **{'유지' if all(A.values()) else '근거 부족'}**",
          "판정B(S1 등 채택, 5기준 모두 현행 이상): 1 뒤 순초과 · 2 뒤 이긴 비율 · 3 최근 3년 · 4 앞 순초과 · 5 비용 0.5%.",
          "같은 자료를 이미 본 사후 비교. 상장폐지 종목은 재무가 대부분 없어 재무 축은 여전히 생존 종목 위주다."]
    (out / "재검증결과.md").write_text("\n".join(L), encoding="utf-8")
    log("끝")
    print("\n".join(L))


def main(argv=None):
    ap = argparse.ArgumentParser()
    for k in ("krx", "info", "fin", "idx"):
        ap.add_argument(f"--{k}", required=True)
    ap.add_argument("--rel", default="")
    ap.add_argument("--panel", default="")
    ap.add_argument("--out", default="out")
    run(ap.parse_args(argv))


if __name__ == "__main__":
    main()
