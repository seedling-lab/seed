"""09_요약 — 그날 받은 한글 CSV(out/)로 사람과 벼리·가람이 바로 읽는 요약(마크다운)을 만든다.

국내: 지수 · 등락률 상위/하위 · 거래대금 상위 · 거래량 급증 · 52주 신고가/신저가 · 업종별 흐름 · 외국인/기관 순매수 · 주요 공시
미국: 지수 · 매크로(환율·원자재) · 등락률 상위/하위(시총 10억달러↑) · 거래대금 상위 · 거래량 급증 · 52주 신고가/신저가 · 시총 상위 · 업종별 흐름 · 큰 회사 주요 공시
실행: python3 -m seed.summary KR|US 날짜(YYYY-MM-DD) [--out out]
"""
import argparse
import re
import csv
import os
import sys

from seed import brief

KEY_DISC = ("영업(잠정)실적", "실적", "유상증자", "무상증자", "자기주식", "자사주", "최대주주", "합병", "분할", "단일판매",
            "공급계약", "감자", "전환사채", "신주인수권", "교환사채", "영업정지", "상장폐지", "관리종목", "소송", "타법인주식")
US_FORMS = ("8-K", "10-K", "10-Q", "S-1", "SC 13D", "SC 13G", "DEF 14A", "6-K", "20-F")



# 지수 파일에 이름이 없는 업종코드 중 메리츠 지수 시세 조회로 공식 이름을 확인한 것(12-11). 업종지수가 없는 코드(QGS48P·KGS15P·QGS77P)는 넣지 않는다.
IDX_NAMES_CONFIRMED = {"KGS25P": "부동산", "KGS26P": "IT 서비스", "QGS95P": "통신", "QGS96P": "IT 서비스"}   # 메리츠 이름에서 시장 머리말(코스피·코스닥)은 빼고 저장(요약이 따로 붙임)

def read(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(x):
    try:
        return float(str(x).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def fmt(v, nd=0):
    if isinstance(v, str):
        return v
    return f"{v:,.{nd}f}"


def table(title, head, rows, note=""):
    out = [f"## {title}", ""]
    if note:
        out += [note, ""]
    if not rows:
        return out + ["(없음)", ""]
    out.append("| " + " | ".join(head) + " |")
    out.append("|" + "---|" * len(head))
    signed = [bool(SIGN_COL.search(h)) for h in head]
    for r in rows:
        out.append("| " + " | ".join((sign(x) if i < len(signed) and signed[i] else str(x)).replace("|", "/")
                                     for i, x in enumerate(r)) + " |")
    return out + [""]


# 색이 없으니 오름·늘어남은 +, 내림·줄어듦은 − 를 꼭 붙인다(사용자 2026-11-30): 머리글에 이런 말이 있는 칸
SIGN_COL = re.compile(r"%|순매수|순매도|변화|대비|등락")


def sign(x):
    """'4.79' → '+4.79', '-3' → '-3', '0' → '0', 숫자 아니면 그대로"""
    t = str(x).strip()
    if not t or t[0] in "+-−" or not re.match(r"^\d[\d,]*(\.\d+)?$", t):
        return t
    return t if float(t.replace(",", "")) == 0 else "+" + t


DASH = {}   # PDF 그림용 숫자(요약과 같은 이름의 .json 으로 저장)


def sec_pairs(items):
    out = []
    for t in items:
        m = re.match(r"(.*)\s([+\-]?[\d.]+)%$", t)
        if m:
            out.append([m.group(1), float(m.group(2))])
    return out


def kr(out, day, prev=None):
    y = day[:4]
    st = [r for r in read(f"{out}/01_그날상태/KR/{y}/{day}_국내_상태.csv")]
    if not st:
        return None
    stocks = [r for r in st if r.get("종류") == "ST"]
    up = sum(num(r.get("전일대비율")) > 0 for r in stocks)
    dn = sum(num(r.get("전일대비율")) < 0 for r in stocks)
    halt = sum(num(r.get("누적거래량")) == 0 for r in stocks)
    flat = sum(num(r.get("전일대비율")) == 0 and num(r.get("누적거래량")) > 0 for r in stocks)  # 거래 있고 등락 0 (거래 없음과 겹치지 않음)
    tv = sum(num(r.get("누적거래대금")) for r in stocks) / 1e8
    at = (st[0].get("수집시각") or "") if st else ""
    L = [f"# {day} 국내 시장 요약", "",
         f"수집 상태: 상태 {len(st):,}종목 · 수집 {at} · 데이터 날짜 {day}", "",
         f"전 종목 {len(st):,}개(주식 {len(stocks):,}) · 주식 상승 {up:,} / 하락 {dn:,} / 거래 없음 {halt:,} / 보합 {flat:,} · 주식 거래대금 합계 {tv:,.0f}억 · 거래대금 단위 억원", ""]

    idx = read(f"{out}/05_시장/지수/{y}/{day}_국내지수.csv")
    main = [r for r in idx if r.get("지수코드") in ("KGG01P", "QGG01P", "K2G01P", "XGG01P")]
    L += table("지수", ["지수", "종가", "등락률%", "상승", "하락"],
               [[r.get("한글종목명"), r.get("현재지수"), r.get("전일대비율"), r.get("상승종목수"), r.get("하락종목수")] for r in main])

    def row(r):
        return [r.get("종목명"), r.get("종목코드"), r.get("주식현재가"), r.get("전일대비율"),
                fmt(num(r.get("누적거래대금")) / 1e8), fmt(num(r.get("시가총액")))]
    head = ["종목", "코드", "종가", "등락률%", "거래대금(억)", "시총(억)"]
    liquid = [r for r in stocks if num(r.get("누적거래대금")) >= 10e8]  # 거래대금 10억 이상
    L += table("오른 종목 상위 15 (거래대금 10억↑)", head, [row(r) for r in sorted(liquid, key=lambda r: -num(r.get("전일대비율")))[:15]])
    L += table("내린 종목 상위 15 (거래대금 10억↑)", head, [row(r) for r in sorted(liquid, key=lambda r: num(r.get("전일대비율")))[:15]])
    L += table("거래대금 상위 15", head, [row(r) for r in sorted(stocks, key=lambda r: -num(r.get("누적거래대금")))[:15]])
    surge = [r for r in liquid if num(r.get("전일거래량")) > 0]
    surge.sort(key=lambda r: -num(r.get("누적거래량")) / num(r.get("전일거래량")))
    L += table("거래량 급증 15 (전일 대비 배수, 거래대금 10억↑)", head + ["배수"],
               [row(r) + [fmt(num(r.get("누적거래량")) / num(r.get("전일거래량")), 1)] for r in surge[:15]])
    traded = [r for r in stocks if num(r.get("누적거래량")) > 0]  # 거래정지 종목 제외
    hi = [r for r in traded if num(r.get("52주최고가")) and num(r.get("고가")) >= num(r.get("52주최고가"))]  # 장중 신고가 경신
    lo = [r for r in traded if num(r.get("52주최저가")) and 0 < num(r.get("저가")) <= num(r.get("52주최저가"))]
    L += table(f"52주 신고가 {len(hi)}종목 (시총 상위 20)", head, [row(r) for r in sorted(hi, key=lambda r: -num(r.get("시가총액")))[:20]])
    L += table(f"52주 신저가 {len(lo)}종목 (시총 상위 20)", head, [row(r) for r in sorted(lo, key=lambda r: -num(r.get("시가총액")))[:20]])

    L += kr_sectors(out, day, stocks, idx)

    # 순위 자료는 통합(KRX+NXT, mrkt_div_code TJ) 기준이라 종가·등락률이 KRX 종가(상태 파일, J)와 조금 다를 수 있음
    # (예: 11-27 삼성전자 KRX 179,500 +4.79% / 통합 179,400 +4.73%) → 표의 등락률은 KRX 값으로 통일
    krx = {r.get("종목코드"): r.get("전일대비율") for r in st}
    note = "등락률은 KRX 종가 기준(위 표들과 같음). 순매수 순위 자체는 메리츠 통합(KRX+NXT) 순위"
    fr = [r for r in read(f"{out}/05_시장/순위/{y}/{day}_외국인.csv") if r.get("구분") == "순매수·금액"]
    L += table("외국인 순매수 상위 15 (금액)", ["종목", "코드", "등락률%", "순매수대금(메리츠 단위)"],
               [[r.get("한글종목명"), r.get("단축종목코드"), krx.get(r.get("단축종목코드"), r.get("전일대비율")),
                 r.get("외국인순매수거래대금")] for r in fr[:15]], note)
    og = [r for r in read(f"{out}/05_시장/순위/{y}/{day}_기관.csv") if r.get("구분") == "기관합계·순매수·금액"]
    L += table("기관 순매수 상위 15 (금액)", ["종목", "코드", "등락률%", "순매수대금(메리츠 단위)"],
               [[r.get("한글종목명"), r.get("단축종목코드"), krx.get(r.get("단축종목코드"), r.get("전일대비율")),
                 r.get("기관순매수거래대금")] for r in og[:15]], note)
    # 반대 방향 수급: 순매도 상위(순매도대금은 음수로 옴)
    fs = [r for r in read(f"{out}/05_시장/순위/{y}/{day}_외국인.csv") if r.get("구분") == "순매도·금액"]
    L += table("외국인 순매도 상위 10 (금액)", ["종목", "코드", "등락률%", "순매수대금(메리츠 단위)"],
               [[r.get("한글종목명"), r.get("단축종목코드"), krx.get(r.get("단축종목코드"), r.get("전일대비율")),
                 r.get("외국인순매수거래대금")] for r in fs[:10]])
    gs = [r for r in read(f"{out}/05_시장/순위/{y}/{day}_기관.csv") if r.get("구분") == "기관합계·순매도·금액"]
    L += table("기관 순매도 상위 10 (금액)", ["종목", "코드", "등락률%", "순매수대금(메리츠 단위)"],
               [[r.get("한글종목명"), r.get("단축종목코드"), krx.get(r.get("단축종목코드"), r.get("전일대비율")),
                 r.get("기관순매수거래대금")] for r in gs[:10]])
    fbuy = {r.get("단축종목코드") for r in fr[:30]}
    gbuy = {r.get("단축종목코드") for r in og[:30]}
    opp = [[r.get("한글종목명"), r.get("단축종목코드"), "외국인 순매수 · 기관 순매도"] for r in gs[:30] if r.get("단축종목코드") in fbuy] + \
          [[r.get("한글종목명"), r.get("단축종목코드"), "기관 순매수 · 외국인 순매도"] for r in fs[:30] if r.get("단축종목코드") in gbuy]
    L += table("외국인·기관이 엇갈린 종목 (각 상위 30 기준)", ["종목", "코드", "방향"], opp[:15])

    # 연속 순매수(이전 순위 파일은 prev 에)
    for who in ("외국인", "기관"):
        res, nd = brief.streaks([out] + ([prev] if prev else []), day, who)
        multi = [x for x in res if x[0] >= 2]
        L += table(f"{who} 연속 순매수 (상위 30 에 연속으로 든 날, 자료 {nd}거래일)", ["연속(일)", "종목", "코드", "오늘 순매수(메리츠 단위)"],
                   [list(x) for x in multi[:15]],
                   "2일 이상만. 자료가 하루치뿐이면 비어 있음" if nd < 2 else "")
    # 기간 순매수(5일·20일) — 메리츠 기관·외국인 기간 순매수 상위(통합 기준, 금액)
    per = read(f"{out}/05_시장/순위/{y}/{day}_기간순매수.csv")
    if per:
        for n in ("5", "20"):
            for who in ("외국인", "기관합계", "연기금"):
                rs = [r for r in per if r.get("구분") == f"{who}·{n}일·순매수"][:10]
                L += table(f"{who} {n}일 누적 순매수 상위 10", ["종목", "코드", "오늘 등락률%", f"{n}일 순매수대금(메리츠 단위)"],
                           [[r.get("한글종목명"), r.get("단축종목코드"), krx.get(r.get("단축종목코드"), r.get("전일대비율")),
                             r.get("순매수거래대금")] for r in rs])
            f_ = {r.get("단축종목코드"): r for r in per if r.get("구분") == f"외국인·{n}일·순매수"}
            g_ = {r.get("단축종목코드"): r for r in per if r.get("구분") == f"기관합계·{n}일·순매수"}
            both = [c for c in f_ if c in g_]
            L += table(f"외국인·기관 {n}일 동시 순매수 (두 상위 목록 교집합)", ["종목", "코드", "외국인 순매수", "기관 순매수"],
                       [[f_[c].get("한글종목명"), c, f_[c].get("순매수거래대금"), g_[c].get("순매수거래대금")] for c in both[:15]])

    # 거래량 급증 + 최근 7일 공시
    dall = brief.disclosures(out, "KR")
    sd = []
    for r in surge[:40]:
        ds = [x for x in dall if x.get("종목코드") == r.get("종목코드")]
        if ds:
            sd.append(row(r)[:4] + [fmt(num(r.get("누적거래량")) / num(r.get("전일거래량")), 1),
                                    "; ".join(sorted({re.sub(r"\s+", " ", x.get("보고서명", "")).strip()[:30] for x in ds}))[:90]])
    L += table("거래량 급증 + 최근 7일 공시 (급증 상위 40 중)", ["종목", "코드", "종가", "등락률%", "배수", "공시"], sd[:15])
    # 어제 주목 종목 성적표
    rep, rday = brief.last_report(prev)
    pk = brief.picked_kr(rep, st)
    L += table(f"직전 보고서({rday or '?'}) 주목 종목 — 이번 거래일", head, [row(r) for r in pk],
               "가람 보고서 7절에 나온 국내 종목" if rep else "직전 보고서 없음")

    disc = read(f"{out}/07_공시/KR/{y}/{day}_공시.csv")
    listed = [r for r in disc if r.get("종목코드")]
    key = [r for r in listed if any(k in r.get("보고서명", "") for k in KEY_DISC)]
    L += table(f"주요 공시 (상장사 {len(listed):,}건 중 {len(key):,}건, 최대 40)", ["회사", "코드", "보고서", "링크"],
               [[r.get("회사명"), r.get("종목코드"), r.get("보고서명"), f"[원문]({r.get('공시링크')})"] for r in key[:40]],
               "보고서명에 실적·증자·자사주·최대주주·합병·분할·공급계약·전환사채 등이 들어간 공시")

    # 자동 후보 10 — 규칙 점수(AI 가 관찰 목록에 넣을지 고를 때 먼저 보는 목록)
    f30 = {r.get("단축종목코드") for r in fr[:30]}
    g30 = {r.get("단축종목코드") for r in og[:30]}
    v30 = {r.get("종목코드") for r in sorted(stocks, key=lambda r: -num(r.get("누적거래대금")))[:30]}
    hset = {r.get("종목코드") for r in hi}
    per5 = {r.get("단축종목코드") for r in per if r.get("구분") in ("외국인·5일·순매수", "기관합계·5일·순매수")} if per else set()
    cand = []
    for r in liquid:
        c, tags = r.get("종목코드"), []
        if c in f30:
            tags.append("외")
        if c in g30:
            tags.append("기")
        if c in per5:
            tags.append("5일")
        if c in v30:
            tags.append("대금")
        if c in hset:
            tags.append("신고")
        if r.get("종류") == "ST" and tags and num(r.get("전일대비율")) < 29:
            sc = len(tags) + (1 if "외" in tags and "기" in tags else 0)
            cand.append((sc, num(r.get("누적거래대금")), r, tags))
    cand.sort(key=lambda x: (-x[0], -x[1]))
    L += table("자동 후보 10 (규칙 점수 — AI 가 관찰 목록에 넣을 종목을 고를 때 먼저 보는 목록)",
               ["종목", "코드", "등락률%", "점수", "이유"],
               [[x[2].get("종목명"), x[2].get("종목코드"), x[2].get("전일대비율"), x[0], " ".join(x[3])] for x in cand[:10]],
               "이유: 외=외국인 순매수 상위30, 기=기관 상위30, 5일=5일 누적 순매수 상위, 대금=거래대금 상위30, 신고=52주 신고가. 상한가(+29%↑)는 뺌")
    DASH.update({"market": "KR", "day": day,
                 "cand": [[x[2].get("종목명"), x[2].get("종목코드"), num(x[2].get("전일대비율")), x[0], " ".join(x[3])] for x in cand[:10]],
                 "flows": {k: [[r.get("한글종목명"), num(r.get(col))] for r in rs[:6]] for k, rs, col in
                           (("외국인 순매수", fr, "외국인순매수거래대금"), ("외국인 순매도", fs, "외국인순매수거래대금"),
                            ("기관 순매수", og, "기관순매수거래대금"), ("기관 순매도", gs, "기관순매수거래대금"))}})

    # 한눈에(맨 위)
    def pct(code):
        r = next((x for x in idx if x.get("지수코드") == code), None)
        return f"{r.get('한글종목명')} {num(r.get('현재지수')):,.2f}({num(r.get('전일대비율')):+.2f}%)" if r else ""
    top2 = sorted(stocks, key=lambda r: -num(r.get("누적거래대금")))[:2]
    share = sum(num(r.get("누적거래대금")) for r in top2) / 1e8 / tv * 100 if tv else 0
    sec = kr_sector_rank(out, day, stocks, idx)
    head5 = ["## 한눈에 (자동)", "",
             f"- 지수: {pct('KGG01P')} · {pct('QGG01P')}",
             f"- 시장 폭: 주식 상승 {up:,} / 하락 {dn:,} · 52주 신고가 {len(hi)} / 신저가 {len(lo)}",
             f"- 거래 쏠림: 거래대금 {tv:,.0f}억 중 " + " + ".join(f"{r.get('종목명')}({num(r.get('누적거래대금')) / 1e8:,.0f}억)" for r in top2)
             + f" = {share:.1f}%",
             f"- 수급 1위: 외국인 {fr[0].get('한글종목명') if fr else '-'} · 기관 {og[0].get('한글종목명') if og else '-'}",
             f"- 업종: 강한 {', '.join(sec[:3]) or '-'} / 약한 {', '.join(sec[::-1][:3]) or '-'}", ""]
    cards = []
    for code in ("KGG01P", "QGG01P"):
        r = next((x for x in idx if x.get("지수코드") == code), None)
        if r:
            cards.append([r.get("한글종목명"), num(r.get("현재지수")), num(r.get("전일대비율"))])
    DASH.update({"cards": cards, "breadth": [up, dn, len(hi), len(lo)], "sectors": sec_pairs(sec),
                 "share": [[r.get("종목명"), num(r.get("누적거래대금")) / 1e8] for r in top2] + [["합계", tv]]})
    return L[:5] + [""] + head5 + L[5:]


def group_rows(groups, val, chg, cap, name):
    """업종별 묶음 → [키, 종목수, 상승, 하락, 거래대금 합, 시총가중 등락률, 대표 종목(거래대금 1위)]"""
    res = []
    for g, rs in groups.items():
        w = sum(cap(r) for r in rs)
        wchg = sum(cap(r) * chg(r) for r in rs) / w if w else 0.0
        top = max(rs, key=val)
        res.append([g, len(rs), sum(chg(r) > 0 for r in rs), sum(chg(r) < 0 for r in rs),
                    sum(val(r) for r in rs), wchg, f"{name(top)} {chg(top):+.2f}"])
    return res


def kr_sectors(out, day, stocks, idx):
    """국내 업종별 흐름 — 거래소 종목 목록의 업종코드(세분 업종 우선)로 묶고, 같은 코드의 업종 지수 등락률을 붙인다."""
    y = day[:4]
    lst = read(f"{out}/06_종목목록/KR/{y}/{day}_국내_종목목록.csv")
    if not lst:
        return table("업종별 흐름", [], [], "(종목 목록 파일 없음)")
    names = {**IDX_NAMES_CONFIRMED, **{r.get("지수코드"): r.get("한글종목명") for r in idx if r.get("한글종목명")}}
    ichg = {r.get("지수코드"): r.get("전일대비율") for r in idx}
    code_of = {}
    for r in lst:
        a, b = r.get("업종코드1") or "999999", r.get("업종코드2") or "999999"
        code_of[r.get("종목코드")] = b if b != "999999" else a
    groups = {}
    for r in stocks:
        c = code_of.get(r.get("종목코드"), "999999")
        if c == "999999":
            continue
        groups.setdefault(c, []).append(r)
    rows = group_rows(groups, lambda r: num(r.get("누적거래대금")) / 1e8, lambda r: num(r.get("전일대비율")),
                      lambda r: num(r.get("시가총액")), lambda r: r.get("종목명"))
    rows = [x for x in rows if x[1] >= 3]
    rows.sort(key=lambda x: -x[5])

    def label(c):
        n = names.get(c) or f"기타({c})"
        return n if n.startswith(("코스피", "코스닥")) else ("코스피 " if c.startswith("K") else "코스닥 ") + n
    return table(f"업종별 흐름 {len(rows)}개 (시총가중 등락률 순, 3종목↑)",
                 ["업종", "업종지수%", "시총가중%", "종목수", "상승", "하락", "거래대금(억)", "거래대금 1위"],
                 [[label(x[0]), ichg.get(x[0], "-"), fmt(x[5], 2), x[1], x[2], x[3], fmt(x[4]), x[6]] for x in rows],
                 "업종 = 거래소 종목 목록의 업종코드(세분 업종 우선). 업종지수% = 같은 코드 지수의 등락률, "
                 "시총가중% = 묶인 주식들의 시총 가중 평균. 지수 이름을 못 찾은 코드는 기타(코드)")


def kr_sector_rank(out, day, stocks, idx):
    """업종 이름을 시총가중 등락률 순으로(한눈에용)"""
    tb = kr_sectors(out, day, stocks, idx)
    names = [ln.split("|")[1].strip() for ln in tb if ln.startswith("| ") and not ln.startswith("| 업종 ")]
    pcts = [ln.split("|")[3].strip() for ln in tb if ln.startswith("| ") and not ln.startswith("| 업종 ")]
    return [f"{n} {p}%" for n, p in zip(names, pcts)]


def us_sectors(st):
    """미국 업종별 흐름 — 메리츠 업종 대분류 전체 + 중분류 강한·약한 10"""
    val, chg, cap = (lambda r: r["_val"]), (lambda r: num(r.get("전일대비율"))), (lambda r: r["_cap"])
    name = lambda r: r.get("종목코드")
    head = ["업종", "시총가중%", "종목수", "상승", "하락", "거래대금(백만$)", "거래대금 1위"]
    big, mid = {}, {}
    for r in st:
        b = r.get("업종대분류명") or "미분류"
        big.setdefault(b, []).append(r)
        m = r.get("업종중분류명")
        if m and b != "미분류":
            mid.setdefault(f"{b} > {m}", []).append(r)
    fr = lambda x: [x[0], fmt(x[5], 2), x[1], x[2], x[3], fmt(x[4]), x[6]]
    rb = sorted(group_rows(big, val, chg, cap, name), key=lambda x: -x[5])
    L = table("업종별 흐름 — 대분류 (시총가중 등락률 순)", head, [fr(x) for x in rb],
              "시총가중% = 업종 안 종목들의 시가총액 가중 평균 등락률(메리츠 시총 값). 미분류 = 메리츠가 업종을 안 준 종목(ETF 등)")
    # 작은 묶음이 위아래를 채우지 않게: 3종목↑, 묶음 시총이 중분류 묶음 시총 중앙값 이상
    mcap = {k: sum(cap(r) for r in v) for k, v in mid.items() if len(v) >= 3}
    cut = sorted(mcap.values())[len(mcap) // 2] if mcap else 0
    rm = sorted(group_rows({k: mid[k] for k, c in mcap.items() if c >= cut and c > 0}, val, chg, cap, name),
                key=lambda x: -x[5])
    L += table("업종별 흐름 — 중분류 강한 10", head, [fr(x) for x in rm[:10]], "중분류 중 3종목↑, 묶음 시총이 중앙값 이상인 것만")
    L += table("업종별 흐름 — 중분류 약한 10", head, [fr(x) for x in rm[::-1][:10]])
    return L


def us(out, day, prev=None):
    y = day[:4]
    st = read(f"{out}/01_그날상태/US/{y}/{day}_미국_상태.csv")
    if not st:
        return None
    for r in st:
        r["_val"] = num(r.get("현재가")) * num(r.get("누적거래량")) / 1e6  # 거래대금(백만달러)
        r["_cap"] = num(r.get("시가총액"))
    up = sum(num(r.get("전일대비율")) > 0 for r in st)
    dn = sum(num(r.get("전일대비율")) < 0 for r in st)
    at = (st[0].get("수집시각") or "") if st else ""
    L = [f"# {day} 미국 시장 요약 (뉴욕 날짜)", "",
         f"수집 상태: 상태 {len(st):,}종목 · 수집 {at}(한국 시각) · 데이터 날짜 {day}", "",
         f"전 종목 {len(st):,}개 · 상승 {up:,} / 하락 {dn:,} · 거래대금 = 종가×거래량(백만달러) · 시가총액은 메리츠 값 그대로", ""]
    idx = read(f"{out}/05_시장/지수/{y}/{day}_미국지수.csv")
    L += table("지수", ["지수", "코드", "종가", "등락률%"],
               [[r.get("한글종목명"), r.get("지수코드"), r.get("현재지수"), r.get("전일대비율")] for r in idx])
    # 매크로: 환율·원자재(달러인덱스 포함) — 메리츠 현재가 그대로, 일자는 시세 기준일
    fx = read(f"{out}/05_시장/환율/{y}/{day}_환율.csv")
    L += table(f"매크로 — 환율 {len(fx)}종", ["통화쌍", "코드", "현재", "등락률%", "기준일"],
               [[r.get("종목명"), r.get("종목코드") or r.get("코드"), r.get("현재가"), r.get("전일대비율"), r.get("일자")] for r in fx])
    cm = read(f"{out}/05_시장/원자재/{y}/{day}_원자재.csv")
    cm.sort(key=lambda r: -abs(num(r.get("전일대비율"))))
    L += table(f"매크로 — 원자재·달러인덱스 {len(cm)}종 (등락 큰 순)", ["품목", "코드", "현재", "등락률%", "기준일"],
               [[r.get("종목명"), r.get("종목코드") or r.get("코드"), r.get("현재가"), r.get("전일대비율"), r.get("일자")] for r in cm])

    def row(r):
        return [r.get("종목명")[:30], r.get("종목코드"), r.get("현재가"), r.get("전일대비율"), fmt(r["_val"], 1), r.get("업종대분류명", "")]
    head = ["종목", "티커", "종가", "등락률%", "거래대금(백만$)", "업종"]
    liquid = [r for r in st if r["_val"] >= 20]  # 2천만 달러 이상
    L += table("오른 종목 상위 15 (거래대금 2천만$↑)", head, [row(r) for r in sorted(liquid, key=lambda r: -num(r.get("전일대비율")))[:15]])
    L += table("내린 종목 상위 15 (거래대금 2천만$↑)", head, [row(r) for r in sorted(liquid, key=lambda r: num(r.get("전일대비율")))[:15]])
    L += table("거래대금 상위 15", head, [row(r) for r in sorted(st, key=lambda r: -r["_val"])[:15]])
    surge = [r for r in liquid if num(r.get("전일거래량")) > 0]
    surge.sort(key=lambda r: -num(r.get("누적거래량")) / num(r.get("전일거래량")))
    L += table("거래량 급증 15 (전일 대비 배수, 거래대금 2천만$↑)", head + ["배수"],
               [row(r) + [fmt(num(r.get("누적거래량")) / num(r.get("전일거래량")), 1)] for r in surge[:15]])
    traded = [r for r in st if num(r.get("누적거래량")) > 0]  # 거래 없는 종목 제외
    hi = [r for r in traded if num(r.get("52주최고가")) and num(r.get("고가")) >= num(r.get("52주최고가"))]
    lo = [r for r in traded if num(r.get("52주최저가")) and 0 < num(r.get("저가")) <= num(r.get("52주최저가"))]
    L += table(f"52주 신고가 {len(hi)}종목 (시총 상위 20)", head, [row(r) for r in sorted(hi, key=lambda r: -r["_cap"])[:20]])
    L += table(f"52주 신저가 {len(lo)}종목 (시총 상위 20)", head, [row(r) for r in sorted(lo, key=lambda r: -r["_cap"])[:20]])
    L += table("시가총액 상위 20", head, [row(r) for r in sorted(st, key=lambda r: -r["_cap"])[:20]])
    L += us_sectors(st)

    rep, rday = brief.last_report(prev)
    pk = brief.picked_us(rep, st)
    L += table(f"직전 보고서({rday or '?'}) 주목 종목 — 이번 거래일", head, [row(r) for r in pk],
               "가람 보고서 7절에 나온 미국 티커" if rep else "직전 보고서 없음")

    big = {r.get("종목코드") for r in sorted(st, key=lambda r: -r["_cap"])[:500]}
    disc = read(f"{out}/07_공시/US/{y}/{day}_공시.csv")
    key = [r for r in disc if r.get("서식") in US_FORMS and any(t in big for t in r.get("티커", "").split("/"))]
    L += table(f"큰 회사(시총 상위 500) 주요 공시 {len(key)}건 (최대 40)", ["회사", "티커", "서식", "링크"],
               [[r.get("회사명"), r.get("티커"), r.get("서식"), f"[원문]({r.get('공시링크')})"] for r in key[:40]],
               "8-K 수시·10-K 연간·10-Q 분기·S-1 상장·13D/13G 대량보유·DEF 14A 주총 등")

    # 자동 후보 10 (미국: 시총 상위 500 중 규칙 점수)
    v30 = {r.get("종목코드") for r in sorted(st, key=lambda r: -r["_val"])[:30]}
    hset = {r.get("종목코드") for r in hi}
    bigs = [r for r in st if r.get("종목코드") in big and (r.get("ETF여부") or "N") != "Y"]
    u30 = {r.get("종목코드") for r in sorted(bigs, key=lambda r: -num(r.get("전일대비율")))[:30]}
    ucand = []
    for r in bigs:
        c, tags = r.get("종목코드"), []
        if c in v30:
            tags.append("대금")
        if c in hset:
            tags.append("신고")
        if c in u30:
            tags.append("상승")
        if tags:
            ucand.append((len(tags), r["_val"], r, tags))
    ucand.sort(key=lambda x: (-x[0], -x[1]))
    L += table("자동 후보 10 (시총 상위 500·ETF 제외, 규칙 점수)", ["종목", "티커", "등락률%", "점수", "이유", "업종"],
               [[(x[2].get("종목명") or "")[:28], x[2].get("종목코드"), x[2].get("전일대비율"), x[0], " ".join(x[3]),
                 x[2].get("업종대분류명", "")] for x in ucand[:10]],
               "이유: 대금=거래대금 상위30, 신고=52주 신고가, 상승=시총 상위500 중 상승률 상위30")
    DASH.update({"market": "US", "day": day,
                 "cand": [[(x[2].get("종목명") or "")[:28], x[2].get("종목코드"), num(x[2].get("전일대비율")), x[0], " ".join(x[3])]
                          for x in ucand[:10]]})

    def ix(name):
        r = next((x for x in idx if x.get("한글종목명") == name), None)
        return f"{name} {num(r.get('현재지수')):,.2f}({num(r.get('전일대비율')):+.2f}%)" if r else ""
    usd = next((r for r in fx if (r.get("종목코드") or r.get("코드") or "").startswith("USDKRW")), None)
    dxy = next((r for r in cm if "DXY" in (r.get("종목코드") or r.get("코드") or "")), None)
    wti = next((r for r in cm if (r.get("종목명") or "").startswith("WTI")), None)
    gold = next((r for r in cm if (r.get("종목명") or "").startswith("금 ")), None)
    mac = " · ".join(f"{n} {r.get('현재가')}({num(r.get('전일대비율')):+.2f}%)" for n, r in
                     (("원/달러", usd), ("달러인덱스", dxy), ("WTI", wti), ("금", gold)) if r)
    grp = {}
    for r in st:
        b = r.get("업종대분류명") or "미분류"
        if b not in ("미분류", "기타"):
            grp.setdefault(b, []).append(r)
    sec = sorted(group_rows(grp, lambda r: r["_val"], lambda r: num(r.get("전일대비율")), lambda r: r["_cap"],
                            lambda r: r.get("종목코드")), key=lambda x: -x[5])
    tops = sorted(st, key=lambda r: -r["_val"])[:3]
    head5 = ["## 한눈에 (자동)", "",
             f"- 지수: {' · '.join(x for x in (ix('나스닥 종합'), ix('S&P 500'), ix('필라델피아 반도체')) if x)}",
             f"- 시장 폭: 상승 {up:,} / 하락 {dn:,} · 52주 신고가 {len(hi)} / 신저가 {len(lo)}",
             "- 거래대금 상위: " + ", ".join(f"{r.get('종목코드')} {num(r.get('전일대비율')):+.2f}%" for r in tops),
             f"- 매크로: {mac or '-'}",
             "- 업종(대분류): 강한 " + ", ".join(f"{x[0]} {x[5]:+.2f}%" for x in sec[:2]) + " / 약한 "
             + ", ".join(f"{x[0]} {x[5]:+.2f}%" for x in sec[::-1][:2]), ""]
    cards = []
    for nm in ("나스닥 종합", "S&P 500", "필라델피아 반도체", "다우 산업"):
        r = next((x for x in idx if x.get("한글종목명") == nm), None)
        if r:
            cards.append([nm, num(r.get("현재지수")), num(r.get("전일대비율"))])
    macro = [[n, num(r.get("현재가")), num(r.get("전일대비율"))] for n, r in
             (("원/달러", usd), ("달러인덱스", dxy), ("WTI", wti), ("금", gold)) if r]
    # 금리: 메리츠에 국채 금리가 없어 미국 국채 ETF 값으로 방향만(값이 내리면 금리는 오름)
    for tk, nm in (("IEF", "미 국채7~10년 ETF(IEF)"), ("TLT", "미 국채20년+ ETF(TLT)")):
        r = next((x for x in st if x.get("종목코드") == tk), None)
        if r:
            macro.append([nm, num(r.get("현재가")), num(r.get("전일대비율"))])
    DASH.update({"cards": cards, "macro": macro, "breadth": [up, dn, len(hi), len(lo)],
                 "sectors": [[x[0], x[5]] for x in sec]})
    return L[:5] + [""] + head5 + L[5:]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("market", choices=["KR", "US"])
    ap.add_argument("day")
    ap.add_argument("--out", default="out")
    ap.add_argument("--ledger", default="", help="주목 종목 장부 csv(seed/ledger.py)")
    ap.add_argument("--watch", default="", help="관찰목록 csv(seed/watch.py)")
    ap.add_argument("--prev", default="", help="이전 순위 파일·직전 가람_보고서.txt 가 든 폴더(tools/summary_prev.sh)")
    a = ap.parse_args(argv)
    pv = a.prev or None
    lines = kr(a.out, a.day, pv) if a.market == "KR" else us(a.out, a.day, pv)
    if a.ledger and os.path.exists(a.ledger):
        from seed import ledger
        rows = ledger.read(a.ledger)
        mine = [r for r in rows if r["시장"] == a.market]
        if mine:
            lines += [f"## 주목 종목 장부 — 성적 ({'국내' if a.market == 'KR' else '미국'}, 모의, 주문 없음)", "",
                      "보고서가 새로 편입한 종목을 기준일 종가에 샀다고 보고 1·5·10·20거래일 뒤 수익률. 지수대비 = 종목 − 같은 기간 지수(국내 코스피/코스닥, 미국 S&P 500). 괄호 = 건수", ""]
            lines += ledger.scoreboard(rows, a.market) + [""]
            recent = sorted(mine, key=lambda r: r["보고서날짜"], reverse=True)[:12]
            lines += table("장부 최근 종목", ["보고서", "종목", "고른AI", "기준일", "1일%", "5일%", "10일%", "20일%"],
                           [[r["보고서날짜"], r["종목명"], r["고른AI"], r["기준일"], r["1일_수익률%"] or "-",
                             r.get("5일_수익률%") or "-", r.get("10일_수익률%") or "-", r.get("20일_수익률%") or "-"] for r in recent])
    if not lines:
        print("요약: 상태 파일 없음 — 건너뜀")
        return 0
    if a.watch and os.path.exists(a.watch):
        from seed import watch
        wr = [r for r in watch.read(a.watch) if r.get("시장") == a.market]
        live = [r for r in wr if r["상태"] == "관찰"]
        gone = [r for r in wr if r["상태"] == "편출" and r["편출일"] == a.day]
        new_ = [r for r in live if r["편입보고서"] and r["경과일"] in ("0", "1")]
        sect = table(f"관찰 목록 ({'국내' if a.market == 'KR' else '미국'}) — {len(live)}종목 · 오늘 편입 {len(new_)} · 편출 {len(gone)}",
                     ["상태", "종목", "코드", "편입", "편입 뒤%", "지수대비%", "최고%", "최저%", "경과(일)", "고른AI", "최근판단"],
                     [[watch.status_mark(r), r["종목명"], r["종목코드"], r["편입보고서"], r["수익률%"] or "0", r["지수대비%"] or "-",
                       r["최고%"], r["최저%"], r["경과일"], r["고른AI"], r["최근판단"]] for r in live + gone],
                     "편출 규칙: 손절 −10% · 목표 +20% · 20거래일 · AI 둘 이상 '빼기' · 두 시장 합 15종목 넘으면 수익률 낮은 것부터. 모의 관리(주문 없음)")
        at = next((i for i, ln in enumerate(lines) if ln.startswith("## ") and i > 6 and not ln.startswith("## 한눈에")), len(lines))
        lines = lines[:at] + sect + lines[at:]
        DASH["watch"] = [{"상태": watch.status_mark(r), "종목": r["종목명"], "코드": r["종목코드"], "편입": r["편입보고서"],
                          "수익률": num(r["수익률%"]) if r["수익률%"] else 0.0, "지수대비": num(r["지수대비%"]) if r["지수대비%"] else None,
                          "경과": r["경과일"], "AI": r["고른AI"], "판단": r["최근판단"], "사유": r["편출사유"],
                          "편입가": r["편입가"], "현재가": r["최근가"] or r["편입가"],
                          "흐름": [x for x in r["흐름"].split(";") if x]} for r in live + gone]
    if a.ledger and os.path.exists(a.ledger):
        from seed import ledger as lg
        rows = [r for r in lg.read(a.ledger) if r["시장"] == a.market]
        sc = {}
        for name in ("전체",) + lg.AIS:
            g = rows if name == "전체" else [r for r in rows if name in r["고른AI"]]
            for h in lg.H:
                x = [num(r.get(f"{h}일_지수대비%")) for r in g if r.get(f"{h}일_지수대비%") not in ("", None)]
                sc.setdefault(name, {})[str(h)] = [sum(x) / len(x), len(x), sum(1 for y in x if y > 0) / len(x) * 100] if x else None
        DASH["score"] = sc
    kn = "국내" if a.market == "KR" else "미국"
    p = f"{a.out}/09_요약/{a.market}/{a.day[:4]}/{a.day}_{kn}_요약.md"
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    import json
    with open(p[:-3] + ".json", "w", encoding="utf-8") as f:
        json.dump(DASH, f, ensure_ascii=False)
    print(f"요약: {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
