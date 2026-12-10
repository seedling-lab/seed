"""진단 2: 공시 파일 형태·연도별 건수, 패널·종목정보·지수 파일 열, 투자자 단위. 종목·가격은 찍지 않는다."""
import glob, os, sys
import numpy as np, pandas as pd
R = sys.argv[1]
print("== 공시 ==")
for y in sorted(os.listdir(f"{R}/07_공시/KR")):
    fs = os.listdir(f"{R}/07_공시/KR/{y}")
    print(f"  {y}: 파일 {len(fs)}")
y = max(os.listdir(f"{R}/07_공시/KR"))
fs = sorted(glob.glob(f"{R}/07_공시/KR/{y}/*.csv"))
d = pd.read_csv(fs[len(fs)//2], encoding="utf-8-sig", dtype=str)
print("  열:", list(d.columns), "행", len(d))
print("  보고서명 유형 표본:", d.iloc[:, [i for i, c in enumerate(d.columns) if "보고서" in c or "report" in c.lower()][0]].str.replace(r"\(.*", "", regex=True).str.strip().value_counts().head(8).to_dict() if any("보고서" in c or "report" in c.lower() for c in d.columns) else "해당 열 없음")
print("== 패널 ==")
p = pd.read_parquet(f"{R}/12_퀀트/패널_KR.parquet")
print("  열", list(p.columns), "행", len(p), "종목", p.code.nunique(), p.date.min(), p.date.max())
last = p.groupby("code").date.max(); mx = p.date.max()
print("  마지막 거래일이 최종일보다 7일 이상 빠른 종목:", int((last < (pd.to_datetime(mx) - pd.Timedelta(days=7)).strftime('%Y-%m-%d')).sum()))
yr = p.assign(y=p.date.str[:4]).groupby("y").code.nunique()
print("  연도별 종목수:", yr.to_dict())
print("  종가<=0:", int((p.close <= 0).sum()), "거래대금 0/결측:", int(((p.value == 0) | p.value.isna()).sum()), "시가 결측:", int(p.open.isna().sum()), "외국인 결측률:", round(float(p.frg.isna().mean()), 3), "기관 결측률:", round(float(p.ins.isna().mean()), 3))
print("  중복키:", int(p.duplicated(["code", "date"]).sum()))
print("  종목코드 6자리 아님:", int((p.code.str.len() != 6).sum()))
print("== 종목정보 ==")
i = pd.read_csv(f"{R}/12_퀀트/종목정보_KR.csv", encoding="utf-8-sig", dtype=str)
print("  열", list(i.columns), "행", len(i))
for c in i.columns:
    if i[c].nunique() < 60 and c not in ("code", "코드"):
        print("   ", c, i[c].value_counts().head(8).to_dict())
print("== 업종지수 파일 ==")
for f in glob.glob(f"{R}/idx/*.csv")[:1]:
    d = pd.read_csv(f, encoding="utf-8-sig", dtype=str); print("  열", list(d.columns), "행", len(d))
print("== 단위 ==")
sa = sorted(glob.glob(f"{R}/02_일봉/KR/*.csv"))[::40][:25]
rt = []
for f in sa:
    d = pd.read_csv(f, encoding="utf-8-sig", dtype=str); d = d[d["구분"] == "KRX·수정"]
    c = pd.to_numeric(d["주식종가"], errors="coerce"); v = pd.to_numeric(d["누적거래량"], errors="coerce"); a = pd.to_numeric(d["누적거래대금"], errors="coerce")
    m = (c > 0) & (v > 0) & (a > 0)
    if m.sum() > 50:
        rt.append(float(np.median(a[m] / (c[m] * v[m]))))
print("  거래대금/(종가×거래량) 중앙값 분포(파일별):", np.round(np.percentile(rt, [0, 25, 50, 75, 100]), 4).tolist())
rt2 = []
for f in sorted(glob.glob(f"{R}/03_투자자·프로그램/KR/*.csv"))[::40][:25]:
    d = pd.read_csv(f, encoding="utf-8-sig", dtype=str); d = d[d["구분"] == "투자자상세"]
    c = pd.to_numeric(d["주식현재가"], errors="coerce"); q = pd.to_numeric(d["외국인순매수거래량"], errors="coerce"); a = pd.to_numeric(d["외국인순매수거래대금"], errors="coerce")
    m = (c > 0) & (q.abs() > 0) & (a.abs() > 0)
    if m.sum() > 50:
        rt2.append(float(np.median(a[m] / (c[m] * q[m]))))
print("  외국인 순매수대금/(현재가×수량) 중앙값 분포:", np.round(np.percentile(rt2, [0, 25, 50, 75, 100]), 4).tolist() if rt2 else "계산 불가")
d = pd.read_csv(sorted(glob.glob(f"{R}/03_투자자·프로그램/KR/*.csv"))[5], encoding="utf-8-sig", dtype=str)
print("  투자자상세 전체 열:", list(d[d['구분']=='투자자상세'].dropna(axis=1, how='all').columns))
pg = d[d["구분"] == "프로그램"]
print("  프로그램 열 전체:", list(pg.columns), "비결측 열:", [c for c in pg.columns if pg[c].notna().any()])
