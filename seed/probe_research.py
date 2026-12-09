"""텔레그램 리서치 자료(글·PDF)가 국내 상장 종목을 얼마나 덮는지 실제 내용으로 센다(읽기만).
이미지(JPG)는 글자 인식을 하지 않아 이번 집계에서 빠진다. 로그에는 건수·비율만(종목·제목·본문은 찍지 않는다).
실행: python3 -m seed.probe_research   (rclone 설정과 poppler(pdftotext), DART_API_KEY 필요)
"""
import collections
import csv
import hashlib
import io
import os
import re
import subprocess
import sys

from seed.dart_data import Api, fetch_corpcodes
from seed.probe_supply import R, T, lsf, head

LOCAL = "research_tmp"
FLAGS = {
    "기업분석(투자의견·목표주가)": r"목표\s*주가|투자\s*의견|Target\s*Price|\bTP\b",
    "실적 전망·추정치": r"(영업이익|순이익|매출액).{0,40}(전망|추정|컨센서스|예상)|(전망|추정|컨센서스).{0,40}(영업이익|순이익)|Preview|프리뷰",
    "목표주가 변경": r"목표\s*주가.{0,30}(상향|하향|변경|조정|유지)|TP.{0,10}(상향|하향)",
    "수주·계약·신제품·증설": r"수주|공급\s*계약|신제품|신사업|증설|CAPA|캐파|양산|인수|합병",
    "해외 뉴스·산업 동향": r"미국|중국|일본|유럽|연준|Fed|FOMC|관세|엔비디아|NVIDIA|TSMC|반도체 업황|환율",
}


def read_pdf(path):
    r = subprocess.run(["pdftotext", "-q", path, "-"], capture_output=True)
    return r.stdout.decode("utf-8", "replace")


def main():
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=5)
    cm = fetch_corpcodes(api)                         # 상장 종목 {코드: {회사명...}}
    names = {c: v["회사명"] for c, v in cm.items()}
    print(f"상장 종목(DART 고유번호 기준) {len(names)}개")

    # 시총 구간용: 가장 최근 상태 파일
    cap = {}
    try:
        state = sorted(x for x in lsf(f"{R}/01_그날상태/KR/2026") if x.endswith("_국내_상태.csv"))[-1]
        txt = head(f"{R}/01_그날상태/KR/2026/{state}", 60_000_000)
        rows = list(csv.DictReader(io.StringIO(txt.lstrip("﻿"))))
        capcol = next((k for k in rows[0] if "시가총액" in k and "비중" not in k), None)
        mcol = next((k for k in rows[0] if k in ("시장구분", "시장", "시장 구분", "대표시장", "KOSPI/KOSDAQ")), None)
        mk = {}
        for r in rows:
            c = (r.get("종목코드") or "").strip()
            try:
                cap[c] = float(str(r.get(capcol, "")).replace(",", "")) if capcol else 0.0
            except ValueError:
                cap[c] = 0.0
            if mcol:
                mk[c] = r.get(mcol, "")
        print(f"상태 파일 열(시총 {capcol or '없음'} · 시장 {mcol or '없음'}) · 시총 있는 종목 {sum(1 for v in cap.values() if v > 0)}개 · 시장 값 종류 {len(set(mk.values())) if mk else 0}")
    except Exception as e:  # noqa: BLE001
        print("상태 파일 못 읽음", type(e).__name__)
        mk = {}
    rank = {c: i + 1 for i, c in enumerate(sorted((c for c in names if cap.get(c, 0) > 0), key=lambda c: -cap[c]))}

    os.makedirs(LOCAL, exist_ok=True)
    subprocess.run(["rclone", "copy", T + "/증권사_텔레그램", LOCAL, "--include", "*.txt", "--include", "*.pdf", "--transfers", "8"], capture_output=True)
    files = []
    for dp, _, fs in os.walk(LOCAL):
        for fn in fs:
            if fn.lower().endswith((".txt", ".pdf")):
                files.append(os.path.join(dp, fn))
    print(f"받은 글·PDF {len(files)}개 (txt {sum(f.endswith('.txt') for f in files)}, pdf {sum(f.endswith('.pdf') for f in files)})")

    long_names = {c: n for c, n in names.items() if len(n) >= 3}
    pat = re.compile("|".join(re.escape(n) for n in sorted(set(long_names.values()), key=len, reverse=True)))
    by_name = collections.defaultdict(list)
    for c, n in long_names.items():
        by_name[n].append(c)
    code_pat = re.compile(r"(?<!\d)(\d{6})(?!\d)")

    seen_hash = {}
    docs = []
    for f in files:
        try:
            t = open(f, encoding="utf-8", errors="replace").read() if f.endswith(".txt") else read_pdf(f)
        except Exception:  # noqa: BLE001
            t = ""
        t = re.sub(r"\s+", " ", t)
        if len(t) < 30:
            docs.append({"len": len(t), "dup": False, "empty": True, "f": f})
            continue
        h = hashlib.md5(t[:1500].encode("utf-8", "replace")).hexdigest()
        dup = h in seen_hash
        seen_hash.setdefault(h, f)
        cnt = collections.Counter(pat.findall(t))
        stocks = {}
        for n, k in cnt.items():
            for c in by_name[n]:
                stocks[c] = stocks.get(c, 0) + k
        explicit = {c for c in code_pat.findall(t) if c in names}
        flags = {k: bool(re.search(v, t)) for k, v in FLAGS.items()}
        docs.append({"len": len(t), "dup": dup, "empty": False, "stocks": stocks, "explicit": explicit, "flags": flags,
                     "pdf": f.endswith(".pdf"), "f": f})
    ok = [d for d in docs if not d["empty"]]
    print(f"\n내용 있는 문서 {len(ok)}개 · 내용 없음(글자 못 뽑음) {len(docs) - len(ok)}개 · 앞 1,500자가 같은 중복 {sum(d['dup'] for d in ok)}개 ({sum(d['dup'] for d in ok) / max(1, len(ok)):.0%})")
    ok = [d for d in ok if not d["dup"]]
    link = [d for d in ok if d["stocks"] or d["explicit"]]
    print(f"중복 뺀 문서 {len(ok)}개 중 종목명·코드로 종목과 연결되는 문서 {len(link)}개 ({len(link) / max(1, len(ok)):.0%}) · 6자리 코드가 직접 적힌 문서 {sum(bool(d['explicit']) for d in ok)}개")
    print("문서 종류(중복 뺀 문서 중):", {k: sum(d["flags"][k] for d in ok) for k in FLAGS})

    # 종목별 확보: 한 문서에서 종목 이름이 3번 이상 나오면 그 종목이 중심인 문서로 본다
    any_c, core_c, core3 = collections.Counter(), collections.Counter(), collections.Counter()
    fl_c = {k: collections.Counter() for k in FLAGS}
    for d in ok:
        for c, k in d["stocks"].items():
            any_c[c] += 1
            if k >= 3:
                core_c[c] += 1
                for fk, v in d["flags"].items():
                    if v:
                        fl_c[fk][c] += 1
    U = [c for c in names if len(names[c]) >= 3]
    print(f"\n[종목별 확보] 대상 {len(U)}개(이름 3글자 이상 상장 종목, 이름이 짧은 {len(names) - len(U)}개는 오탐 때문에 제외)")
    print(f"  한 번이라도 언급된 종목 {sum(1 for c in U if any_c[c])}개 ({sum(1 for c in U if any_c[c]) / len(U):.0%})")
    print(f"  종목이 중심인 문서(이름 3회 이상)가 1건 이상 {sum(1 for c in U if core_c[c] >= 1)}개 ({sum(1 for c in U if core_c[c] >= 1) / len(U):.0%}) · 3건 이상 {sum(1 for c in U if core_c[c] >= 3)}개")
    for fk in FLAGS:
        print(f"  중심 문서 중 '{fk}' 있는 종목 {len(fl_c[fk])}개")
    print("[시총 순위 구간별 '중심 문서 1건 이상' 비율]")
    for lo, hi in ((1, 100), (101, 300), (301, 1000), (1001, 99999)):
        grp = [c for c in U if lo <= rank.get(c, 0) <= hi]
        if grp:
            print(f"  {lo}~{hi}위: {sum(1 for c in grp if core_c[c] >= 1)}/{len(grp)} ({sum(1 for c in grp if core_c[c] >= 1) / len(grp):.0%})")
    nocap = [c for c in U if c not in rank]
    print(f"  시총 순위 없음(상태 파일에 없거나 시총 0): {sum(1 for c in nocap if core_c[c] >= 1)}/{len(nocap)}")
    if mk:
        by_m = collections.defaultdict(lambda: [0, 0])
        for c in U:
            m = mk.get(c, "(없음)")
            by_m[m][1] += 1
            by_m[m][0] += core_c[c] >= 1
        print("[시장 값별 '중심 문서 1건 이상']", {k: f"{a}/{b}" for k, (a, b) in by_m.items()})
    # 채널별 문서 수(중복 뺀 것)와 종목 연결 문서 비율
    ch = collections.defaultdict(lambda: [0, 0])
    for d in ok:
        name = os.path.relpath(d["f"], LOCAL).split(os.sep)[0]
        ch[name][0] += 1
        ch[name][1] += bool(d["stocks"] or d["explicit"])
    top = sorted(ch.items(), key=lambda x: -x[1][0])
    print("\n[채널별 문서 수 / 종목 연결 문서 수] (채널 이름은 공개 저장소 설정에 이미 있음)")
    for n, (a, b) in top:
        print(f"  {n}: {a} / {b}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
