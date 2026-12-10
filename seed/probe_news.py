"""국내 기업 뉴스 제공처 표본 비교(읽기만). 중소형 포함 표본 회사별로 '실제로 몇 건 확보되는지'만 센다.
 - Google 뉴스 RSS(키 없음): 건수·출처 수·기간만 (제목·본문·회사 이름은 로그에 찍지 않는다)
 - DART 공시(기존 수집 자료와 같은 원천): 최근 1년 건수
 - 기존 텔레그램 리서치 글·PDF: 회사 이름 언급 건수
키가 필요한 제공처(네이버 검색 API·빅카인즈)는 호출하지 않는다(키 없음 → 미검증).
실행: python3 -m seed.probe_news   (rclone 설정·poppler·DART_API_KEY 필요)
"""
import collections
import csv
import io
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

from seed.dart_data import Api, fetch_corpcodes, KST
from seed.probe_supply import R, T, lsf, head
from seed.probe_research import read_pdf

LOCAL = "news_tmp"


def gnews(name, days):
    q = urllib.parse.quote(f'"{name}" when:{days}d')
    url = f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research; personal use)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__ + str(getattr(e, "code", ""))
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None, "parse"
    items = []
    for it in root.iter("item"):
        src = it.find("source")
        pd = it.findtext("pubDate")
        try:
            dt = parsedate_to_datetime(pd) if pd else None
        except Exception:  # noqa: BLE001
            dt = None
        items.append(((src.text if src is not None else "") or "", dt))
    return items, "ok"


def main():
    key = os.environ.get("DART_API_KEY", "").strip()
    api = Api(key, gap=0.25, max_calls=200)
    cm = fetch_corpcodes(api)
    names = {c: v["회사명"] for c, v in cm.items()}
    state = sorted(x for x in lsf(f"{R}/01_그날상태/KR/2026") if x.endswith("_국내_상태.csv"))[-1]
    rows = list(csv.DictReader(io.StringIO(head(f"{R}/01_그날상태/KR/2026/{state}", 60_000_000).lstrip("﻿"))))
    capcol = next((k for k in rows[0] if "시가총액" in k and "비중" not in k), None)
    cap = {}
    for r in rows:
        if (r.get("종류") or "ST") != "ST":
            continue
        try:
            cap[(r.get("종목코드") or "").strip()] = float(str(r.get(capcol, "")).replace(",", ""))
        except ValueError:
            pass
    rank_codes = [c for c in sorted((c for c in cap if c in names and cap[c] > 0), key=lambda c: -cap[c])]
    n = len(rank_codes)
    tiers = {"대형(1~100위)": (0, 100), "중형(301~600위)": (300, 600), "소형(801~1100위)": (800, 1100), "초소형(1500위~)": (1500, n)}
    sample = {}
    for t, (a, b) in tiers.items():
        pool = rank_codes[a:b]
        step = max(1, len(pool) // 6)
        sample[t] = pool[::step][:6]
    print(f"시총 순위 종목 {n}개 · 표본 {sum(len(v) for v in sample.values())}개(구간 {len(tiers)} × 6)")

    # 기존 텔레그램 리서치 글·PDF 에서 언급
    os.makedirs(LOCAL, exist_ok=True)
    subprocess.run(["rclone", "copy", T + "/증권사_텔레그램", LOCAL, "--include", "*.txt", "--include", "*.pdf", "--transfers", "8"], capture_output=True)
    texts = []
    for dp, _, fs in os.walk(LOCAL):
        for fn in fs:
            p = os.path.join(dp, fn)
            try:
                texts.append(open(p, encoding="utf-8", errors="replace").read() if fn.endswith(".txt") else read_pdf(p))
            except Exception:  # noqa: BLE001
                pass
    print(f"리서치 글·PDF {len(texts)}개 읽음")

    today = datetime.now(KST)
    bgn = (today - timedelta(days=365)).strftime("%Y%m%d"); end = today.strftime("%Y%m%d")
    res = collections.defaultdict(list)
    fail = collections.Counter()
    for t, codes in sample.items():
        for c in codes:
            nm = names[c]
            mention = sum(1 for tx in texts if nm in tx) if len(nm) >= 3 else None
            st, drows, _ = api.json("list.json", corp_code=cm[c]["고유번호"], bgn_de=bgn, end_de=end, page_count=100)
            d_n = len(drows) if st == "000" else 0
            g30, s30 = gnews(nm, 30); time.sleep(1.0)
            g365, s365 = gnews(nm, 365); time.sleep(1.0)
            if g30 is None:
                fail[s30] += 1
            if g365 is None:
                fail[s365] += 1
            srcs = len({s for s, _ in (g365 or []) if s})
            dts = sorted(d for _, d in (g365 or []) if d)
            span = (dts[-1] - dts[0]).days if len(dts) > 1 else 0
            res[t].append({"mention": mention, "dart": d_n, "g30": len(g30) if g30 is not None else None, "g365": len(g365) if g365 is not None else None, "src": srcs, "span": span})
    print("\n[구간별 표본 6개 — 개수는 회사별 값을 작은 순으로 나열]")
    for t, lst in res.items():
        def col(k):
            v = sorted(x[k] for x in lst if x[k] is not None)
            return v if v else "측정 못함"
        print(f"  {t}: 리서치 언급 {col('mention')} · DART 공시(1년) {col('dart')} · Google뉴스 30일 {col('g30')} · 365일(최대 약 100) {col('g365')} · 출처 수 {col('src')} · 기사 기간(일) {col('span')}")
    print("Google 뉴스 RSS 실패:", dict(fail) or "없음")
    print("호출", api.calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
