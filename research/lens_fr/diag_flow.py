"""수급 자료 진단(개수만 출력). 손으로만 실행."""
import glob, os, subprocess, numpy as np, pandas as pd
from research.lens_fr import lib

R = "dflow"
os.makedirs(R, exist_ok=True)
ls = subprocess.run(["rclone", "lsf", "seed:seed자료/03_투자자·프로그램/KR"], capture_output=True, text=True, check=True).stdout.split("\n")
ls = sorted(x for x in ls if x.endswith(".csv"))
pick = ls[::300][:15]
print("대상 파일 수", len(pick))
for f in pick:
    subprocess.run(["rclone", "copyto", f"seed:seed자료/03_투자자·프로그램/KR/{f}", f"{R}/{f}"], check=True)
tot = {k: [0, 0, 0] for k in lib.FLOW_GROUPS}
for p in sorted(glob.glob(f"{R}/*.csv")):
    raw = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
    d = lib.read_flow(p)
    if d is None:
        print("read_flow None", raw.shape, list(raw["구분"].unique()) if "구분" in raw.columns else "no 구분")
        continue
    for k in lib.FLOW_GROUPS:
        v = d[k]
        tot[k][0] += len(v); tot[k][1] += int(v.notna().sum()); tot[k][2] += int((v.fillna(0) != 0).sum())
print("그룹: [행, 비결측, 비영]", tot)
# 체크포인트 지표 행
os.makedirs("dchk", exist_ok=True)
for iid in ("F_frg20", "F_ins20", "F_pef20", "E_op_yoy"):
    for dom in ("ind_flow", "ind_fin"):
        r = subprocess.run(["rclone", "copyto", f"seed:리서치자료/LENS_FR/ckpt/{dom}/rows/{iid}.npz", f"dchk/{iid}.npz"], capture_output=True)
        if r.returncode == 0:
            break
    if not os.path.exists(f"dchk/{iid}.npz"):
        print(iid, "없음"); continue
    z = np.load(f"dchk/{iid}.npz")
    a = z["h20"]
    print(iid, a.shape, "유한", float(np.isfinite(a).mean()), "서로다른값수(표본)", len(np.unique(a[np.isfinite(a)][:200000])), "비영", float((np.nan_to_num(a) != 0).mean()))
# 연도별 비영 비율(외국인·기관, 모든 그룹이 동시에 0인 행 비율)
yr = {}
for p in sorted(glob.glob(f"{R}/*.csv")):
    d = lib.read_flow(p)
    if d is None: continue
    d = d.copy(); d["y"] = d["date"].str[:4]
    allz = (d[list(lib.FLOW_GROUPS)].fillna(0) == 0).all(axis=1)
    for y, g in d.groupby("y"):
        a = yr.setdefault(y, [0, 0, 0])
        a[0] += len(g); a[1] += int(allz[g.index].sum()) if False else int(allz.loc[g.index].sum()); a[2] += int((g["frg"].fillna(0) != 0).sum())
print("연도: [행, 전그룹0행, 외국인비영]", {y: v for y, v in sorted(yr.items())})
# '투자자' 구분(상세 아님) 점검
p0 = sorted(glob.glob(f"{R}/*.csv"))
raw = pd.read_csv(p0[3], encoding="utf-8-sig", dtype=str)
t = raw[raw["구분"] == "투자자"]
print("투자자 행수", len(t), "비어있지 않은 열", [c for c in t.columns if t[c].notna().any()])
yr2 = {}
for p in p0:
    r = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
    t = r[r["구분"] == "투자자"]
    if t.empty: continue
    y = lib.nd(t["일자"]).str[:4] if "일자" in t.columns else None
    for col in ("외국인순매수거래량", "기관계순매수거래량", "개인순매수거래량"):
        if col not in t.columns: continue
        v = lib.num(t[col]).fillna(0) != 0
        for yy, g in v.groupby(y):
            a = yr2.setdefault((col, yy), [0, 0]); a[0] += len(g); a[1] += int(g.sum())
for col in ("외국인순매수거래량", "기관계순매수거래량", "개인순매수거래량"):
    print(col, {yy: v for (c, yy), v in sorted(yr2.items()) if c == col})
