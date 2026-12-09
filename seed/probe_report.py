"""사업·반기·분기보고서 원문 표본 시험(읽기만) — 핵심 정보가 실제로 들어 있는지, 저장 방식별 용량·정보 손실.
로그에는 건수·바이트·비율만 찍는다(원문 내용·종목 이름은 찍지 않는다). 키는 찍지 않는다.
실행: python3 -m seed.probe_report [--n 36]
"""
import argparse
import gzip
import io
import lzma
import os
import re
import statistics
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime

from seed.dart_data import Api, fetch_corpcodes, KST

ITEMS = {  # 항목: 본문에서 찾을 말(하나라도 있으면 '있음')
    "주요 사업·제품": ["주요 제품", "주요제품", "주요 사업", "사업의 개요"],
    "사업·제품별 매출 구성": ["매출실적", "매출 실적", "매출 구성", "제품별 매출"],
    "주요 고객·매출처": ["주요 고객", "주요고객", "매출처", "판매처", "주요 매출처"],
    "수주잔고·공급계약": ["수주잔고", "수주상황", "수주 상황", "공급계약", "수주총액"],
    "생산능력·실적·가동률": ["생산능력", "생산실적", "가동률", "가동 률"],
    "시설투자·증설": ["시설투자", "신규 시설투자", "증설", "투자 계획", "투자계획"],
    "연구개발·신제품": ["연구개발", "연구 개발", "신제품", "신사업"],
    "해외 매출·수출": ["수출", "내수", "해외 매출", "지역별 매출"],
    "원재료·제품 가격 변동": ["가격변동", "가격 변동", "가격 추이", "원재료"],
    "계열회사·타법인 출자": ["계열회사", "타법인 출자", "타법인출자"],
}
TABLE_HEAD = ["매출", "수주", "생산", "가동", "설비", "투자", "연구", "수출", "가격", "고객", "계열", "출자", "제품"]


def strip_tags(x):
    x = re.sub(r"<TABLE.*?</TABLE>", " ", x, flags=re.S)
    x = re.sub(r"<[^>]+>", " ", x)
    return re.sub(r"\s+", " ", x)


def tables_of(x):
    out = []
    for t in re.findall(r"<TABLE.*?</TABLE>", x, flags=re.S):
        rows = []
        for tr in re.findall(r"<TR.*?</TR>", t, flags=re.S):
            cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<T[DEH][^>]*>(.*?)</T[DEH]>", tr, flags=re.S)]
            rows.append("\t".join(cells))
        out.append("\n".join(rows))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=36)
    a = ap.parse_args(argv)
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 없음")
        return 1
    api = Api(key, gap=0.25, max_calls=900)
    cm = fetch_corpcodes(api)
    codes = sorted(cm)
    today = datetime.now(KST).strftime("%Y%m%d")
    cand = codes[:: max(1, len(codes) // 140)][:140] + ["005930", "000660", "005380", "035420"]
    info = {}
    for c in cand:
        st, rows, _ = api.json("company.json", corp_code=cm[c]["고유번호"])
        if st == "000":
            r = rows[0]
            info[c] = (r.get("corp_cls", ""), (r.get("induty_code") or "")[:2])
    # 시장·업종을 골고루
    picked, seen_ind = [], {}
    for c in sorted(info, key=lambda x: (seen_ind.get(info[x][1], 0), x)):
        pass
    by_ind = {}
    for c, (cls, ind) in info.items():
        by_ind.setdefault((cls, ind), []).append(c)
    keys = sorted(by_ind)
    i = 0
    while len(picked) < a.n and keys:
        k = keys[i % len(keys)]
        if by_ind[k]:
            picked.append(by_ind[k].pop(0))
        else:
            keys.remove(k)
            continue
        i += 1
    for big in ("005930", "000660"):
        if big in info and big not in picked:
            picked[0:0] = [big]
    picked = picked[: a.n]
    cls_n = {}
    for c in picked:
        cls_n[info[c][0]] = cls_n.get(info[c][0], 0) + 1
    print(f"표본 회사 {len(picked)}개 · 법인구분별 {cls_n} · 업종(2자리) {len({info[c][1] for c in picked})}종")

    kinds = {"사업보고서": "A001", "반기보고서": "A002", "분기보고서": "A003"}
    stat = {k: [] for k in kinds}   # 종류별 레코드
    for c in picked:
        for kname, ty in kinds.items():
            st, rows, _ = api.json("list.json", corp_code=cm[c]["고유번호"], bgn_de="20250101", end_de=today, pblntf_detail_ty=ty, page_count=10)
            rows = [r for r in rows if "정정" not in r.get("report_nm", "")] or rows
            if not rows:
                stat[kname].append({"code": c, "none": True})
                continue
            rc = rows[0]["rcept_no"]
            try:
                b = api.raw("document.xml", rcept_no=rc)
            except Exception:  # noqa: BLE001
                stat[kname].append({"code": c, "err": True})
                continue
            if b[:2] != b"PK":
                stat[kname].append({"code": c, "err": True})
                continue
            z = zipfile.ZipFile(io.BytesIO(b))
            xml = b""
            for n in z.namelist():
                xml += z.read(n)
            txt = xml.decode("utf-8", "replace")
            full = strip_tags(txt)
            span = ""
            starts = [m.start() for m in re.finditer(r"[ⅡII]{1,2}\.\s*사업의\s*내용", full)]
            for s0 in starts:
                m = re.search(r"[ⅢIII]{1,3}\.\s*재무에\s*관한\s*사항", full[s0:])
                seg = full[s0: s0 + m.start()] if m else full[s0: s0 + 400000]
                if len(seg) > len(span):
                    span = seg
            tabs = tables_of(txt)
            key_tabs = [t for t in tabs if any(h in t.split("\n")[0] for h in TABLE_HEAD)] or []
            keyword_text = full  # 계열·출자 등은 다른 장에도 있어 전체에서 찾음
            found = {k: any(w in (span if k not in ("계열회사·타법인 출자",) else keyword_text) for w in ws) for k, ws in ITEMS.items()}
            tsv = "\n\n".join(tabs).encode("utf-8")
            rec = {
                "code": c, "zip": len(b), "xml": len(xml), "span_chars": len(span), "tables": len(tabs), "key_tables": len(key_tabs),
                "found": found,
                "text_b": len(full.encode("utf-8")), "span_b": len(span.encode("utf-8")), "tsv_b": len(tsv),
                "key_tsv_b": len("\n\n".join(key_tabs).encode("utf-8")),
                "xz_xml": len(lzma.compress(xml, preset=6)), "gz_xml": len(gzip.compress(xml, 6)),
                "xz_text_tsv": len(lzma.compress(full.encode("utf-8") + tsv, preset=6)),
                "xz_span_key": len(lzma.compress(span.encode("utf-8") + "\n\n".join(key_tabs).encode("utf-8"), preset=6)),
                "has_span": bool(span),
            }
            stat[kname].append(rec)
    print("호출", api.calls)

    def pct(v, q):
        v = sorted(v)
        return v[min(len(v) - 1, int(len(v) * q))] if v else 0

    for kname, recs in stat.items():
        ok = [r for r in recs if "zip" in r]
        print(f"\n[{kname}] 표본 {len(recs)}건 중 원문 받음 {len(ok)}, 해당 보고서 없음 {sum('none' in r for r in recs)}, 오류 {sum('err' in r for r in recs)}")
        if not ok:
            continue
        for f, nm in (("zip", "원본 ZIP"), ("xml", "압축 풀린 XML"), ("text_b", "전체 본문 글(표 제외)"), ("tsv_b", "표 전체 TSV"),
                      ("span_b", "'사업의 내용' 장 글"), ("key_tsv_b", "핵심 표(제목에 매출·수주 등)"),
                      ("xz_xml", "XML을 xz 무손실 압축"), ("xz_text_tsv", "글+표를 xz 무손실 압축"), ("xz_span_key", "사업의내용 글+핵심표 xz")):
            v = [r[f] for r in ok]
            print(f"  {nm}: 평균 {statistics.mean(v)/1024:.0f}KB · 중앙 {statistics.median(v)/1024:.0f}KB · 90% {pct(v,0.9)/1024:.0f}KB · 최대 {max(v)/1024:.0f}KB")
        if kname == "사업보고서":
            sp = [r for r in ok if r["has_span"]]
            print(f"  '사업의 내용' 장 찾음 {len(sp)}/{len(ok)}, 표 개수 평균 {statistics.mean(r['tables'] for r in ok):.0f}, 핵심 표 평균 {statistics.mean(r['key_tables'] for r in ok):.1f}")
            for k in ITEMS:
                n = sum(r["found"][k] for r in sp)
                print(f"  항목 확보 · {k}: {n}/{len(sp)}")
            small = sorted(ok, key=lambda r: r["zip"])[:3]
            print("  가장 작은 3건 ZIP(KB):", [round(r["zip"] / 1024) for r in small], "· 사업의내용 글자수:", [r["span_chars"] for r in small])
    return 0


if __name__ == "__main__":
    sys.exit(main())
