"""FR2 입력 점검(개수·열 이름만 출력). 손으로만 실행."""
import json, os, subprocess, io
import pandas as pd

SRC = "seed:seed자료"
def sh(a):
    return subprocess.run(a, capture_output=True, text=True, check=True).stdout

def lsj(p, extra=()):
    return json.loads(sh(["rclone", "lsjson", "--files-only", *extra, f"{SRC}/{p}"]))

os.makedirs("probe", exist_ok=True)
sh(["rclone", "copyto", f"{SRC}/12_퀀트/종목정보_KR.csv", "probe/info.csv"])
info = pd.read_csv("probe/info.csv", dtype=str, encoding="utf-8-sig")
print("종목정보 열:", list(info.columns), "행", len(info))
for c in info.columns:
    if info[c].nunique() <= 15:
        print("  값 분포", c, info[c].value_counts(dropna=False).to_dict())
codes = set(info["code"])
for d in ("02_일봉/KR", "03_투자자·프로그램/KR", "04_재무/KR"):
    fs = lsj(d)
    cs = {os.path.basename(x["Path"])[:-4].split("_")[0] for x in fs}
    print(d, "파일", len(fs), "코드", len(cs), "종목정보에 없는 코드", len(cs - codes), "종목정보에만 있는 코드", len(codes - cs))
bars = lsj("02_일봉/KR")
bc = {os.path.basename(x["Path"])[:-4].split("_")[0] for x in bars}
extra = sorted(bc - codes)
print("일봉 파일 중 종목정보 밖 코드 수", len(extra), "예(앞 5, 코드만)", extra[:5])
mt = pd.Series([x["ModTime"][:10] for x in bars]).value_counts().head(5).to_dict()
print("일봉 파일 수정일 분포(상위)", mt)
print("12_퀀트 목록", [x["Path"] for x in lsj("12_퀀트")][:40])
r = json.loads(sh(["rclone", "lsjson", "--dirs-only", f"{SRC}/15_KRX"]))
print("15_KRX 하위", [x["Path"] for x in r])
for sub in [x["Path"] for x in r][:8]:
    f = lsj(f"15_KRX/{sub}", ("-R",))
    print("  ", sub, "파일수", len(f), "예", [x["Path"] for x in f[:2]], "범위", (min(x["Path"] for x in f), max(x["Path"] for x in f)) if f else None)
f = lsj("15_KRX")
print("15_KRX 바로 아래 파일", [x["Path"] for x in f][:20])
rel = json.loads(sh(["rclone", "lsjson", "--dirs-only", f"{SRC}/07_공시/KR"]))
print("07_공시/KR 하위", [x["Path"] for x in rel][:20])
fin = lsj("04_재무")
print("04_재무 바로 아래", [x["Path"] for x in fin][:5])
dd = json.loads(sh(["rclone", "lsjson", "--dirs-only", f"{SRC}/04_재무"]))
print("04_재무 디렉터리", [x["Path"] for x in dd])
