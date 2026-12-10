"""LENS-20261210-FR 자료 진단(읽기만). 로그에는 열 이름·행수·기간·결측률만 찍고 종목·가격은 찍지 않는다."""
import glob, os, sys
import pandas as pd

R = sys.argv[1]  # rclone 으로 받은 자료 루트
def cols(path, n=3):
    fs = sorted(glob.glob(os.path.join(path, "*.csv")))
    print(f"  파일 {len(fs)}개")
    return fs

print("== 일봉 KR ==")
fs = cols(f"{R}/02_일봉/KR")
seen = {}
for p in fs[:: max(1, len(fs) // 6)][:6]:
    d = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
    for g, x in d.groupby("구분"):
        seen.setdefault(g, []).append((len(x), x["일자"].min(), x["일자"].max()))
    last = d
print("  열:", list(last.columns))
for g, v in seen.items():
    print(f"  구분 {g}: 표본 {len(v)}개 파일 행 {[a for a,_,_ in v]} 시작 {min(b for _,b,_ in v)} 끝 {max(c for _,_,c in v)}")
print("== 투자자·프로그램 ==")
fs = cols(f"{R}/03_투자자·프로그램/KR")
seen = {}
for p in fs[:: max(1, len(fs) // 6)][:6]:
    d = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
    for g, x in d.groupby("구분"):
        seen.setdefault(g, {"cols": list(x.dropna(axis=1, how="all").columns), "rows": [], "lo": [], "hi": []})
        seen[g]["rows"].append(len(x)); seen[g]["lo"].append(x["일자"].min()); seen[g]["hi"].append(x["일자"].max())
for g, v in seen.items():
    print(f"  구분 {g}: 행 {v['rows']} 기간 {min(v['lo'])}~{max(v['hi'])}\n    열: {v['cols']}")
print("== 재무 KR ==")
fs = cols(f"{R}/04_재무/KR")
seen = {}
for p in fs[:: max(1, len(fs) // 5)][:5]:
    d = pd.read_csv(p, encoding="utf-8-sig", dtype=str)
    for g, x in d.groupby("구분"):
        seen.setdefault(g, {"cols": list(x.dropna(axis=1, how="all").columns), "rows": []})
        seen[g]["rows"].append(len(x))
for g, v in seen.items():
    print(f"  구분 {g}: 행 {v['rows']}\n    열: {v['cols']}")
print("== 공시 ==")
for y in sorted(os.listdir(f"{R}/07_공시/KR")) if os.path.isdir(f"{R}/07_공시/KR") else []:
    n = len(os.listdir(f"{R}/07_공시/KR/{y}"))
    print(f"  {y}: 파일 {n}")
print("== 종목정보/패널 ==")
for p in glob.glob(f"{R}/12_퀀트/*"):
    print(" ", os.path.basename(p), os.path.getsize(p))
