"""선정 종목의 업종·주요 제품 한 줄(참고용). 이미 드라이브에 있는 자료만 쓰고, 없으면 그 항목은 비운다(추정 없음).
자료: 14_DART/기업/개황.csv(업종코드), 14_DART/원문/색인.csv·{종목}/{접수번호}.tar.zst(사업보고서 원문).
업종명 표(seed/data/ksic.csv: 코드,이름)가 있으면 이름으로, 없으면 코드로 표시한다."""
import csv, io, os, re, subprocess, tarfile

ROOT = "seed:seed자료/14_DART"
KSIC = os.path.join(os.path.dirname(__file__), "data", "ksic.csv")


def _cat(remote):
    r = subprocess.run(["rclone", "cat", remote], capture_output=True, timeout=120)
    return r.stdout if r.returncode == 0 else None


def ksic_names(path=KSIC):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8-sig") as f:
        return {r["코드"]: r["이름"] for r in csv.DictReader(f)}


def sector_text(code, names):
    """업종코드 → '업종: 이름' 또는 '업종코드 123'. 코드가 없으면 빈 문자열."""
    if not code:
        return ""
    return f"업종: {names[code]}" if code in names else f"업종코드 {code}"


def product_text(xml, limit=150):
    """사업보고서 본문 XML 에서 '주요 제품' 표·문단 앞부분을 짧게. 못 찾으면 빈 문자열."""
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml))
    m = (re.search(r"부문별\s*주요\s*제품\s*\]?", t) or re.search(r"주요\s*제품\s*및\s*서비스", t)
         or re.search(r"주요\s*제품", t))
    if not m:
        return ""
    s = t[m.end():m.end() + 400]
    s = re.sub(r"^[\s\]:]*(부문\s*)?(주요\s*제품(\s*및\s*서비스)?)?\s*", "", s)
    s = re.split(r"\(1\)|\b1\.\s", s)[0].strip()
    return ("주요 제품: " + s[:limit].strip()) if len(s) >= 4 else ""


def _latest_annual(idx_rows, code):
    rows = [r for r in idx_rows if r["종목코드"] == code and r["보고서종류"] == "사업보고서"]
    return max(rows, key=lambda r: (r["접수일"], r["접수번호"]))["접수번호"] if rows else None


def load(codes):
    """{종목코드: {'sector': .., 'product': ..}} — 어디서든 실패하면 그 항목만 빠진다."""
    out = {c: {} for c in codes}
    try:
        names = ksic_names()
        raw = _cat(f"{ROOT}/기업/개황.csv")
        ind = {}
        if raw:
            for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
                ind[r.get("종목코드", "")] = (r.get("업종코드") or "").strip()
        for c in codes:
            s = sector_text(ind.get(c, ""), names)
            if s:
                out[c]["sector"] = s
        raw = _cat(f"{ROOT}/원문/색인.csv")
        idx = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")))) if raw else []
    except Exception as e:  # noqa: BLE001
        print("업종 자료 실패:", type(e).__name__)
        return out
    for c in codes:
        try:
            rc = _latest_annual(idx, c)
            b = _cat(f"{ROOT}/원문/{c}/{rc}.tar.zst") if rc else None
            if not b:
                continue
            import zstandard
            tf = tarfile.open(fileobj=io.BytesIO(zstandard.ZstdDecompressor().stream_reader(io.BytesIO(b)).read()))
            xml = tf.extractfile(f"{rc}.xml").read().decode("utf-8", "ignore")
            p = product_text(xml)
            if p:
                out[c]["product"] = p
        except Exception as e:  # noqa: BLE001
            print("주요 제품 실패:", c, type(e).__name__)
    return out
