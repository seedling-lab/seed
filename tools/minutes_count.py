"""드라이브 13_분봉 파일을 훑어 종목별 줄 수·날짜 수·가장 먼/최신 날·줄이 적은 날을 센다(읽기만, 값은 안 찍음).
실행: python3 tools/minutes_count.py 폴더 [심볼,...]"""
import csv
import glob
import os
import sys
from collections import Counter


def count(root, only=()):
    out = {}
    for d in sorted(glob.glob(os.path.join(root, "US", "*"))):
        sym = os.path.basename(d)
        if only and sym not in only:
            continue
        days, files = Counter(), 0
        for p in sorted(glob.glob(os.path.join(d, "*_1분봉.csv"))):
            files += 1
            with open(p, encoding="utf-8-sig", newline="") as f:
                r = csv.reader(f)
                h = next(r, [])
                i = next((k for k, c in enumerate(h) if "일자" in c or "날짜" in c), 1)
                for row in r:
                    if len(row) > i:
                        days[row[i]] += 1
        out[sym] = (files, days)
    return out


def main():
    root = sys.argv[1]
    only = tuple(s for s in (sys.argv[2].split(",") if len(sys.argv) > 2 else []) if s)
    for sym, (files, days) in count(root, only).items():
        ks = sorted(days)
        typical = sorted(days.values())[len(days) // 2] if days else 0
        thin = [k for k in ks if days[k] < typical * 0.5]
        print(f"{sym}: 파일 {files} · 줄 {sum(days.values())} · 날짜 {len(ks)} · {ks[0] if ks else '-'}~{ks[-1] if ks else '-'}"
              f" · 하루 보통 {typical}줄 · 적은 날 {len(thin)}({','.join(thin[:6])})")


if __name__ == "__main__":
    main()
