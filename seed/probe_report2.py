"""사업·반기·분기보고서 '전체 글·표 보존' 시험(읽기만) + xz/Zstd 압축 비교.
로그에는 건수·바이트·비율·시간·메모리만 찍는다(원문 내용·종목 이름은 찍지 않는다). 키는 찍지 않는다.
실행: python3 -m seed.probe_report2 [--n 18]
"""
import argparse
import hashlib
import io
import json
import lzma
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import datetime
from html.parser import HTMLParser

from seed.dart_data import Api, fetch_corpcodes, KST

KINDS = {"사업보고서": "A001", "반기보고서": "A002", "분기보고서": "A003"}
LINK = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={}"


class Extract(HTMLParser):
    """DART 원문 XML → 순서를 지킨 블록 목록(제목·글·표). 표는 행·열·병합·단위 글을 유지."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.tags, self.stack = [], Counter(), []
        self.text_all = []          # 원본에 나온 글자 전부(순서대로)
        self.cur = []               # 지금 문단
        self.tbl = None             # 지금 표 {rows:[[cell]]}
        self.row = None
        self.cell = None
        self.depth_tbl = 0
        self.section = []

    def _flush(self, kind="p"):
        t = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        self.cur = []
        if t:
            self.blocks.append({"t": kind, "x": t, "sec": list(self.section)})

    def handle_starttag(self, tag, attrs):
        tag = tag.upper(); self.tags[tag] += 1; d = dict(attrs)
        if tag.startswith("SECTION"):
            self._flush(); self.section = self.section[: int(tag[-1]) - 1] if tag[-1].isdigit() else self.section
        elif tag == "TITLE":
            self._flush(); self.stack.append("TITLE")
        elif tag == "TABLE":
            self._flush(); self.depth_tbl += 1
            if self.depth_tbl == 1:
                self.tbl = {"t": "table", "rows": [], "sec": list(self.section), "attr": {k: v for k, v in d.items() if k.lower() in ("border", "width")}}
        elif tag == "TR" and self.tbl is not None:
            self.row = []
        elif tag in ("TD", "TH", "TE", "TU") and self.tbl is not None and self.depth_tbl == 1:
            self.cell = {"x": [], "cs": int(d.get("colspan", d.get("COLSPAN", 1)) or 1), "rs": int(d.get("rowspan", d.get("ROWSPAN", 1)) or 1), "tag": tag}
        elif tag in ("IMG", "IMAGE", "PICTURE"):
            self._flush(); self.blocks.append({"t": "img", "x": d.get("src") or d.get("SRC") or d.get("alt") or "", "sec": list(self.section)})
        elif tag in ("P", "BR", "PGBRK") and self.tbl is None:
            self._flush()

    def handle_endtag(self, tag):
        tag = tag.upper()
        if tag == "TITLE" and self.stack and self.stack[-1] == "TITLE":
            self.stack.pop(); t = re.sub(r"\s+", " ", "".join(self.cur)).strip(); self.cur = []
            if t:
                self.section.append(t); self.blocks.append({"t": "h", "x": t, "sec": list(self.section)})
        elif tag in ("TD", "TH", "TE", "TU") and self.cell is not None and self.row is not None:
            self.cell["x"] = re.sub(r"\s+", " ", "".join(self.cell["x"])).strip(); self.row.append(self.cell); self.cell = None
        elif tag == "TR" and self.row is not None and self.tbl is not None:
            self.tbl["rows"].append(self.row); self.row = None
        elif tag == "TABLE":
            self.depth_tbl -= 1
            if self.depth_tbl == 0 and self.tbl is not None:
                self.blocks.append(self.tbl); self.tbl = None
        elif tag == "P" and self.tbl is None:
            self._flush()

    def handle_data(self, data):
        if data.strip():
            self.text_all.append(data)
        if self.cell is not None:
            self.cell["x"].append(data)
        elif self.tbl is None:
            self.cur.append(data)

    def close(self):
        super().close(); self._flush()


def norm(s):
    return re.sub(r"\s+", "", s)


def extract(xml_text):
    p = Extract(); p.feed(xml_text); p.close()
    return p


def fidelity(p):
    """원본의 글자 순서 vs 추출 블록을 순서대로 이은 글자 — 같은지."""
    orig = norm("".join(p.text_all))
    out = []
    for b in p.blocks:
        if b["t"] == "table":
            for r in b["rows"]:
                for c in r:
                    out.append(c["x"])
        elif b["t"] != "img":
            out.append(b["x"])
    got = norm("".join(out))
    n = min(len(orig), len(got))
    same_prefix = 0
    # 앞에서부터 같은 길이(순서 보존 확인)
    for i in range(0, n, 1000):
        if orig[i:i + 1000] == got[i:i + 1000]:
            same_prefix += min(1000, n - i)
    return len(orig), len(got), same_prefix


_WORKER = r"""
import sys, time, resource, hashlib, lzma, io
mode, path, out = sys.argv[1], sys.argv[2], sys.argv[3]
data = open(path, 'rb').read()
t = time.time()
if mode == 'xzdec':
    r = lzma.decompress(data)
elif mode == 'zstddec':
    import zstandard as z
    r = z.ZstdDecompressor().decompress(data, max_output_size=1<<31)
elif mode.startswith('xz'):
    r = lzma.compress(data, preset=int(mode[2:] or 6))
elif mode.startswith('zstd'):
    import zstandard as z
    lvl = int(mode[4:].split('l')[0] or 3)
    if 'long' in mode:
        pr = z.ZstdCompressionParameters.from_level(lvl, window_log=27, enable_ldm=True)
        r = z.ZstdCompressor(compression_params=pr).compress(data)
    else:
        r = z.ZstdCompressor(level=lvl).compress(data)
else:
    raise SystemExit('mode')
dt = time.time() - t
open(out, 'wb').write(r)
print(len(r), round(dt, 4), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
"""


def run_worker(mode, src, dst):
    p = subprocess.run([sys.executable, "-c", _WORKER, mode, src, dst], capture_output=True, text=True, timeout=900)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-300:])
    n, dt, rss = p.stdout.split()
    return int(n), float(dt), int(rss) / 1024.0  # MiB (리눅스 ru_maxrss는 KiB)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=18)
    a = ap.parse_args(argv)
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 없음"); return 1
    api = Api(key, gap=0.25, max_calls=900)
    cm = fetch_corpcodes(api)
    codes = sorted(cm)
    today = datetime.now(KST).strftime("%Y%m%d")
    cand = codes[:: max(1, len(codes) // 90)][:90] + ["005930", "000660"]
    info = {}
    for c in cand:
        st, rows, _ = api.json("company.json", corp_code=cm[c]["고유번호"])
        if st == "000":
            r = rows[0]; info[c] = (r.get("corp_cls", ""), (r.get("induty_code") or "")[:2])
    by = {}
    for c, k in info.items():
        by.setdefault(k, []).append(c)
    picked, keys, i = [], sorted(by), 0
    while len(picked) < a.n and keys:
        k = keys[i % len(keys)]
        if by[k]:
            picked.append(by[k].pop(0))
        else:
            keys.remove(k); continue
        i += 1
    print(f"표본 회사 {len(picked)}개 · 법인구분 {dict(Counter(info[c][0] for c in picked))}")

    tmp = tempfile.mkdtemp(prefix="rep2_")
    docs = []          # (kind, rcept, zipbytes, 목록행)
    corr_pairs = 0
    zip_member_ext, zip_member_bytes = Counter(), Counter()
    for c in picked:
        for kname, ty in KINDS.items():
            st, rows, _ = api.json("list.json", corp_code=cm[c]["고유번호"], bgn_de="20240101", end_de=today, pblntf_detail_ty=ty, page_count=20)
            if not rows:
                continue
            fixes = [r for r in rows if "정정" in r.get("report_nm", "")]
            base = [r for r in rows if "정정" not in r.get("report_nm", "")]
            use = base[:1] + (fixes[:1] if kname == "사업보고서" else [])
            for r in use:
                try:
                    b = api.raw("document.xml", rcept_no=r["rcept_no"])
                except Exception:  # noqa: BLE001
                    continue
                if b[:2] != b"PK":
                    continue
                docs.append((kname, r["rcept_no"], b, r, c))
                if "정정" in r.get("report_nm", ""):
                    corr_pairs += 1
    print(f"원문 받음 {len(docs)}건 (정정 {corr_pairs}건 포함) · DART 호출 {api.calls}")

    rows_out = []
    tag_counter = Counter()
    for kname, rc, b, r, c in docs:
        z = zipfile.ZipFile(io.BytesIO(b))
        names = z.namelist()
        for n in names:
            ext = os.path.splitext(n)[1].lower() or "(없음)"
            zip_member_ext[ext] += 1; zip_member_bytes[ext] += z.getinfo(n).file_size
        xml_parts = [z.read(n) for n in names if n.lower().endswith(".xml")]
        xml = b"".join(xml_parts)
        txt = xml.decode("utf-8", "replace")
        p = extract(txt)
        tag_counter.update(p.tags)
        nt = sum(1 for x in p.blocks if x["t"] == "table")
        nr = sum(len(x["rows"]) for x in p.blocks if x["t"] == "table")
        nc = sum(len(rw) for x in p.blocks if x["t"] == "table" for rw in x["rows"])
        raw_tables = len(re.findall(r"<TABLE\b", txt, flags=re.I)); raw_tr = len(re.findall(r"<TR\b", txt, flags=re.I))
        raw_cell = len(re.findall(r"<T[DHEU]\b", txt, flags=re.I))
        o_len, g_len, same = fidelity(p)
        img = sum(1 for x in p.blocks if x["t"] == "img") + len(re.findall(r"<IMG\b", txt, flags=re.I))
        head = [x for x in p.blocks if x["t"] == "h"]
        jl = "\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in p.blocks).encode("utf-8")
        meta = {"rcept_no": rc, "corp_code": r.get("corp_code"), "stock_code": r.get("stock_code"), "report_nm": r.get("report_nm"),
                "rcept_dt": r.get("rcept_dt"), "link": LINK.format(rc), "kind": kname}
        rows_out.append({"kind": kname, "rc": rc, "zip": len(b), "xml": len(xml), "members": len(names), "non_xml": sum(1 for n in names if not n.lower().endswith(".xml")),
                         "blocks": len(p.blocks), "headings": len(head), "tables": nt, "rows": nr, "cells": nc, "raw_tables": raw_tables, "raw_tr": raw_tr, "raw_cell": raw_cell,
                         "orig_chars": o_len, "got_chars": g_len, "same_chars": same, "img": img, "jsonl": len(jl), "corr": "정정" in (r.get("report_nm") or ""),
                         "meta_ok": all(meta.get(k) for k in ("rcept_no", "corp_code", "rcept_dt", "link", "report_nm"))})
        # 파일로 저장해 압축 시험에 씀
        open(f"{tmp}/{rc}.xml", "wb").write(xml); open(f"{tmp}/{rc}.jsonl", "wb").write(jl); open(f"{tmp}/{rc}.zip", "wb").write(b)
    print(f"추출 비교 대상 {len(rows_out)}건")

    def stat(v):
        return f"평균 {statistics.mean(v)/1024:.0f}KB · 중앙 {statistics.median(v)/1024:.0f}KB · 최대 {max(v)/1024:.0f}KB"

    print("\n[ZIP 안 파일 종류] (건수 / 압축 풀린 바이트)")
    for ext, n in zip_member_ext.most_common(8):
        print(f"  {ext}: {n}개 / {zip_member_bytes[ext]/1024:.0f}KB")
    print("\n[보존 검증: 원본 XML ↔ 글·표 추출]")
    ok_tab = sum(1 for r in rows_out if r["tables"] == r["raw_tables"]); ok_tr = sum(1 for r in rows_out if r["rows"] == r["raw_tr"])
    print(f"  표 개수 일치 {ok_tab}/{len(rows_out)} · 행 개수 일치 {ok_tr}/{len(rows_out)}")
    print(f"  칸 개수: 추출 {sum(r['cells'] for r in rows_out)} / 원본 {sum(r['raw_cell'] for r in rows_out)} (병합 칸 속성은 cs·rs로 보존)")
    og, gt, sm = sum(r["orig_chars"] for r in rows_out), sum(r["got_chars"] for r in rows_out), sum(r["same_chars"] for r in rows_out)
    print(f"  글자 수(공백 제외): 원본 {og} · 추출 {gt} · 같은 순서로 일치한 글자 {sm} ({100*sm/max(1,min(og,gt)):.2f}%)")
    print(f"  제목 블록 평균 {statistics.mean(r['headings'] for r in rows_out):.0f}개 · 그림 태그 합계 {sum(r['img'] for r in rows_out)} · 메타(접수번호·고유번호·공시일·링크·보고서명) 완전 {sum(r['meta_ok'] for r in rows_out)}/{len(rows_out)}")
    print("  원본에 나온 태그 상위:", ", ".join(f"{k}:{v}" for k, v in tag_counter.most_common(25)))
    for kname in KINDS:
        rr = [r for r in rows_out if r["kind"] == kname]
        if rr:
            print(f"\n[{kname}] {len(rr)}건 — ZIP {stat([r['zip'] for r in rr])} · XML {stat([r['xml'] for r in rr])} · 추출 JSONL {stat([r['jsonl'] for r in rr])}")

    # 압축 비교: 개별(보고서 단위) / 묶음(한 덩어리)
    xmls = [f"{tmp}/{r['rc']}.xml" for r in rows_out]; jls = [f"{tmp}/{r['rc']}.jsonl" for r in rows_out]
    modes = ["xz6", "xz9", "zstd3", "zstd10", "zstd19"]
    print("\n[압축 비교 — 개별 보고서 단위, 대상=원문 XML 전체] (합계는 표본 전체)")
    tot_in = sum(os.path.getsize(f) for f in xmls)
    print(f"  원본 XML 합계 {tot_in/1024/1024:.1f}MiB")
    res = {}
    for m in modes:
        tin = tout = 0; tc = td = 0.0; mc = md = 0.0; ok = 0
        for f in xmls:
            n, dt, rss = run_worker(m, f, f + "." + m)
            tout += n; tc += dt; mc = max(mc, rss)
            dm = "xzdec" if m.startswith("xz") else "zstddec"
            n2, dt2, rss2 = run_worker(dm, f + "." + m, f + ".dec")
            td += dt2; md = max(md, rss2)
            ok += sha(open(f, "rb").read()) == sha(open(f + ".dec", "rb").read())
            os.remove(f + ".dec"); os.remove(f + "." + m)
        res[m] = (tout, tc, td, mc, md, ok)
        print(f"  {m}: 압축 {tout/1024/1024:.2f}MiB (원본의 {100*tout/tot_in:.1f}%) · 압축 {tc:.1f}초 · 해제 {td:.1f}초 · 최대 메모리 압축 {mc:.0f}MiB/해제 {md:.0f}MiB · 해제 후 원본 일치 {ok}/{len(xmls)}")
    # 묶음(solid)
    blob = f"{tmp}/all.xml"
    with open(blob, "wb") as w:
        for f in xmls:
            w.write(open(f, "rb").read())
    for m in ("xz6", "xz9", "zstd19", "zstd19long"):
        n, dt, rss = run_worker(m, blob, blob + "." + m)
        dm = "xzdec" if m.startswith("xz") else "zstddec"
        n2, dt2, rss2 = run_worker(dm, blob + "." + m, blob + ".dec")
        same = sha(open(blob, "rb").read()) == sha(open(blob + ".dec", "rb").read())
        print(f"  묶음 한 덩어리 {m}: {n/1024/1024:.2f}MiB (원본의 {100*n/tot_in:.1f}%) · 압축 {dt:.1f}초/해제 {dt2:.1f}초 · 메모리 {rss:.0f}/{rss2:.0f}MiB · 일치 {same}")
        os.remove(blob + ".dec"); os.remove(blob + "." + m)
    # 사전(dictionary) — 절반으로 학습, 나머지 절반으로 시험
    try:
        import zstandard as z
        half = len(xmls) // 2
        train = [open(f, "rb").read() for f in xmls[:half]]
        d = z.train_dictionary(112640, train)
        test = [open(f, "rb").read() for f in xmls[half:]]
        c_d = z.ZstdCompressor(level=19, dict_data=d); c_n = z.ZstdCompressor(level=19)
        a1 = sum(len(c_n.compress(t)) for t in test); a2 = sum(len(c_d.compress(t)) for t in test)
        okd = all(z.ZstdDecompressor(dict_data=d).decompress(c_d.compress(t), max_output_size=1 << 31) == t for t in test[:3])
        print(f"  사전 학습(앞 {half}건) → 뒤 {len(test)}건 zstd19: 사전 없음 {a1/1024/1024:.2f}MiB · 사전 있음 {a2/1024/1024:.2f}MiB(개선 {100*(1-a2/a1):.1f}%) · 사전 크기 {len(d.as_bytes())/1024:.0f}KiB · 해제 일치 {okd}")
    except Exception as e:  # noqa: BLE001
        print("  사전 시험 건너뜀:", type(e).__name__)
    # 추출 JSONL 압축(검색용 파생본)
    tot_j = sum(os.path.getsize(f) for f in jls)
    for m in ("xz6", "zstd19"):
        tout = 0
        for f in jls:
            n, _, _ = run_worker(m, f, f + "." + m); tout += n; os.remove(f + "." + m)
        print(f"  추출본(글·표 JSONL) {m}: {tout/1024/1024:.2f}MiB (원본 XML 압축 xz6 대비 {100*tout/res['xz6'][0]:.0f}%) · JSONL 합계 {tot_j/1024/1024:.1f}MiB")
    print("\n호출 합계", api.calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
