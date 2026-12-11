"""국내 주식시장 일일 수치 보고서 — 개선판(v2) 렌더러.

숫자는 새로 계산하지 않는다. quant.analyze 가 마크다운 옆에 남기는 구조화 값(.json)과
09_요약 국내 요약(.md), 표본외 검증 결과(.md)를 읽어 Ⅰ~Ⅴ 구성으로 다시 배치할 뿐이다.
문자열 값은 기존 마크다운 보고서와 같은 것을 그대로 쓴다(숫자 대조 가능).
읽지 못한 값은 '—' 로 두고, 산출 불가(—)·실제 0(0.0%)·미제공을 섞지 않는다.
"""
import html
import json
import os
import re
import sys
from datetime import date

PICKS_NOTE = "상위 20"
WD = "월화수목금토일"


def esc(x):
    return html.escape(str(x))


# ── 숫자 표시: 부호·색·기호를 한 규칙으로(한국식: 상승 빨강 ▲ / 하락 파랑 ▼ / 0·없음 회색)
def tone(txt):
    t = str(txt).strip()
    if t in ("", "—", "-", "–"):
        return "na"
    if not any(c in "123456789" for c in t.split("%")[0].split("p")[0]) and any(c.isdigit() for c in t):
        return "eq"  # 반올림해 0.0 인 값은 상승·하락 표시 없이 중립
    if t[0] in "+":
        return "up"
    if t[0] in "−-":
        return "dn"
    return "eq"


def cell(txt, kind="num", mark=True):
    """등락·수익률 칸. 부호 문자열 그대로(+1.2%·−3.4%·—)에 ▲▼ 를 앞에 붙인다."""
    t = str(txt).strip()
    k = tone(t)
    if k == "na":
        return "<td class='num na'>—</td>"
    sym = {"up": "▲", "dn": "▼", "eq": "●"}[k]
    body = t.lstrip("+−-") if k in ("up", "dn", "eq") else t
    return f"<td class='num {k}'>{sym}{esc(body)}</td>"


def plain(txt, cls="num"):
    t = str(txt).strip()
    return f"<td class='{cls}{' na' if t in ('', '—') else ''}'>{esc(t) if t not in ('', '—') else '—'}</td>"


# ── 요약(.md) 읽기
def md_sections(text):
    out, cur, buf = {}, "", []
    for ln in text.splitlines():
        m = re.match(r"^##\s+(.*)$", ln)
        if m:
            if cur:
                out[cur] = "\n".join(buf)
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(ln)
    if cur:
        out[cur] = "\n".join(buf)
    return out


def md_table(block):
    rows = []
    for ln in block.splitlines():
        ln = ln.strip()
        if ln.startswith("|") and not re.match(r"^\|[\s\-:|]+\|$", ln):
            rows.append([c.strip() for c in ln.strip("|").split("|")])
    return rows[0], rows[1:]  # header, body


def find(secs, *keys):
    for k, v in secs.items():
        if all(x in k for x in keys):
            return v
    return ""


def num(s):
    return re.sub(r"[^0-9.\-]", "", str(s))


def eok(v):
    """메리츠 통합 순위 자료의 순매수대금(백만원, 원자료 응답 검증) → 억원 문자열(부호 유지)."""
    t = str(v).replace(",", "").replace("−", "-").strip()
    try:
        x = float(t) / 100.0
    except ValueError:
        return str(v)
    return f"{x:+,.0f}".replace("-", "−") if x else "0"


def fmt_close(s):
    try:
        v = float(num(s))
        return f"{v:,.2f}"
    except ValueError:
        return esc(s)


def parse_summary(text):
    """09_요약 국내 요약 → 시장 동향 재료. 못 읽은 항목은 빠짐(None)."""
    info = {"date": "", "idx": [], "facts": {}, "flow_f": [], "flow_i": [], "head": "", "sectors": []}
    m = re.search(r"(\d{4}-\d{2}-\d{2})\s*국내", text)
    info["date"] = m.group(1) if m else ""
    m = re.search(r"^(전 종목.*)$", text, re.M)
    info["head"] = m.group(1).strip() if m else ""
    secs = md_secs = md_sections(text)
    g = find(secs, "한눈에")
    for ln in g.splitlines():
        mm = re.match(r"^\s*[-*]\s*([^:：]+)[:：]\s*(.*)$", ln.replace("\\-", "-"))
        if mm:
            info["facts"][mm.group(1).strip()] = mm.group(2).strip()
    t = find(secs, "지수")
    if t.strip():
        try:
            h, b = md_table(t)
            info["idx"] = b
        except (ValueError, IndexError):
            pass
    info["sectors"] = []
    t = find(secs, "업종별 흐름")
    if t.strip():
        try:
            h, b = md_table(t)
            info["sectors"] = b
        except (ValueError, IndexError):
            pass
    for key, name in (("외국인 순매수 상위", "flow_f"), ("기관 순매수 상위", "flow_i")):
        t = find(secs, key)
        if t.strip():
            try:
                h, b = md_table(t)
                info[name] = b[:5]
            except (ValueError, IndexError):
                pass
    return info


# ── 표본외 검증 결과(.md) 읽기
def parse_oos(text):
    o = {"rows": [], "main": None, "limits": [], "note": ""}
    if not text:
        return o
    for ln in text.splitlines():
        ln = ln.strip()
        m = re.match(r"^\|\s*([①②③][^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|", ln)
        if m:
            o["rows"].append([x.strip() for x in m.groups()])
        m = re.match(r"^\|\s*(A 주 시험[^|]*)\|(.*)\|\s*$", ln)
        if m:
            o["main"] = [m.group(1).strip()] + [c.strip() for c in m.group(2).split("|")]
    mm = re.search(r"뒤 기간: 신호일\s*(\d{4})-(\d{2})-(\d{2}) 이후, 청산일\s*(\d{4}-\d{2}-\d{2}) 이전", text)
    o["period"] = f"{mm.group(1)}-{mm.group(2)}-{mm.group(3)} ~ {mm.group(4)}" if mm else ""
    return o


# ── 조각
def head_block(day, D, sm):
    d = date.fromisoformat(day)
    asof = D.get("asof", "")
    sdate = sm.get("date") or ""
    rows = [("작성일", f"{day} ({WD[d.weekday()]})"), ("자료 기준일", f"{esc(asof)} 종가 (직전 거래일)" if asof else "—")]
    if sdate and sdate != asof:
        rows.append(("시장 동향 기준일", esc(sdate)))
    rows.append(("종목 평가 대상", "국내 상장 주식 중 유동성 기준(20일 평균 거래대금 10억원·종가 1,000원 이상) 통과 종목 " + (f"{D['n_universe']:,}개" if D.get("n_universe") else "")))
    t = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    return (f"<div class='title'>국내 주식시장 일일 수치 보고서</div><table class='meta'>{t}</table>")


def josa(word, with_final, without_final):
    """마지막 글자의 받침 유무로 조사를 고른다(한글이 아니면 받침 없음으로 본다)."""
    w = str(word).strip()
    ch = w[-1:] if w else ""
    if "가" <= ch <= "힣":
        return with_final if (ord(ch) - 0xAC00) % 28 else without_final
    return without_final


def _pct_abs(t):
    """'−1.27%' / '+0.67' → (부호, 절댓값 문자열)"""
    t = str(t).replace("−", "-").replace("%", "").strip()
    try:
        x = float(t)
    except ValueError:
        return 0, ""
    return (1 if x > 0 else (-1 if x < 0 else 0)), f"{abs(x):.2f}"


def sect_label(name):
    """코드만 있고 이름을 못 찾은 업종은 임의 추정하지 않고 '업종명 미확인(코드)' 로 표시."""
    # 12-11 공식 확인: 메리츠 지수 일봉 0건·이름 없음, KRX 공식 지수 목록에도 대응 지수 없음 → 산출되는 업종지수가 없는 코드
    name = re.sub(r"기타\((KGS15P|QGS48P|QGS77P)\)", r"업종지수 없음(\1)", name)
    return re.sub(r"기타\(([A-Z0-9]+)\)", r"업종명 미확인(\1)", name)


def breadth_nums(sm):
    m = re.search(r"\(주식\s*([\d,]+)\)\s*·\s*주식 상승\s*([\d,]+)\s*/\s*하락\s*([\d,]+)\s*/\s*거래 없음\s*([\d,]+)(?:\s*/\s*보합\s*([\d,]+))?", sm.get("head", ""))
    if not m:
        return None
    tot, up, dn, halt, flat = (int(x.replace(",", "")) if x else None for x in m.groups())
    return {"total": tot, "up": up, "dn": dn, "halt": halt, "flat": flat}


def digest(sm):
    """시장 핵심 요약 2~3문장 — 수집·계산된 사실만 사용(원인·전망 없음)."""
    out = []
    idx = {r[0]: r for r in sm.get("idx", []) if len(r) >= 3}
    kp, kq = idx.get("코스피"), idx.get("코스닥")
    b = breadth_nums(sm)
    if kp and kq:
        (sp, vp), (sq, vq) = _pct_abs(kp[2]), _pct_abs(kq[2])
        if vp and vq:
            if sp < 0 and sq < 0:
                mv = f"코스피와 코스닥은 각각 {vp}%, {vq}% 하락했"
            elif sp > 0 and sq > 0:
                mv = f"코스피와 코스닥은 각각 {vp}%, {vq}% 상승했"
            else:
                f = lambda s_, v: f"{v}% {'상승' if s_ > 0 else ('하락' if s_ < 0 else '보합')}"
                mv = f"코스피는 {f(sp, vp)}, 코스닥은 {f(sq, vq)}했".replace("보합했", "보합이었")
            if b and b["up"] != b["dn"]:
                more_up = b["up"] > b["dn"]
                idx_dir = -1 if (sp < 0 and sq < 0) else (1 if (sp > 0 and sq > 0) else 0)
                tail = "상승 종목이 하락 종목보다 많았다" if more_up else "하락 종목이 상승 종목보다 많았다"
                conj = "으나" if (idx_dir and ((idx_dir < 0) == more_up)) else "고"
                out.append(f"{mv}{conj} 전체 시장(주식 {b['total']:,}종목)에서는 {tail}(상승 {b['up']:,}·하락 {b['dn']:,}).")
            elif b:
                out.append(f"{mv}으며 전체 시장(주식 {b['total']:,}종목)의 상승·하락 종목 수는 같았다(각 {b['up']:,}).")
            else:
                out.append(f"{mv}다.")
    # 업종: 거래대금 비중 5% 이상 업종 중 등락률 절댓값이 가장 큰 곳(이름 확인된 업종만, ±1% 이상일 때)
    tv = re.search(r"주식 거래대금 합계\s*([\d,]+)억", sm.get("head", ""))
    tot_tv = float(tv.group(1).replace(",", "")) if tv else 0
    cand = []
    for r in sm.get("sectors", []):
        if len(r) < 7 or "기타(" in r[0]:
            continue
        try:
            chg = float(r[2].replace("−", "-")); val = float(r[6].replace(",", ""))
        except ValueError:
            continue
        if tot_tv and val / tot_tv >= 0.05:
            cand.append((abs(chg), chg, r[0]))
    if cand:
        _, chg, nm = max(cand)
        if abs(chg) >= 1.0:
            out.append(f"거래대금 비중 5% 이상 업종 중 {nm}{josa(nm, '이', '가')} 시가총액 가중 {abs(chg):.2f}% {'상승' if chg > 0 else '하락'}해 등락 폭이 가장 컸다.")
    ff, fi = sm.get("flow_f", []), sm.get("flow_i", [])
    if ff and fi:
        a, c = ff[0][0], fi[0][0]
        out.append(f"외국인과 기관 모두 {a}{josa(a, '을', '를')} 순매수대금 1위로 기록했다." if a == c else f"순매수대금 1위는 외국인 {a}, 기관 {c}이다.")
    elif ff:
        out.append(f"외국인 순매수대금 1위는 {ff[0][0]}이다.")
    return " ".join(out[:3])


def sec_market(sm):
    h = ["<h2><span class='no'>Ⅰ</span> 시장 동향</h2>"]
    dg = digest(sm)
    if dg:
        h.append(f"<p class='digest'>{esc(dg)}</p>")
    idx_html = ""
    if sm["idx"]:
        h.append("<div class='half'><div class='cap'>주요 지수</div><table class='t'><thead><tr><th>지수</th><th>종가</th><th>등락률</th><th>상승 종목</th><th>하락 종목</th></tr></thead><tbody>")
        for r in sm["idx"][:4]:
            if len(r) >= 5:
                pct = r[2] if r[2][:1] in "+-−" else "+" + r[2] if r[2] not in ("0.00", "0") else r[2]
                pct = pct.replace("-", "−") + "%"
                h.append(f"<tr><td class='lbl'>{esc(r[0])}</td><td class='num'>{fmt_close(r[1])}</td>{cell(pct)}<td class='num'>{esc(r[3])}</td><td class='num'>{esc(r[4])}</td></tr>")
        h.append("</tbody></table><p class='note'>지수 표의 상승·하락 종목은 해당 지수 구성 종목 기준(거래소 집계, 보합 제외)이며 오른쪽 전체 시장 집계와 범위가 다릅니다.</p></div>")
    f = sm["facts"]
    rows = []
    b = breadth_nums(sm)
    m = re.search(r"주식 거래대금 합계\s*([\d,]+억)", sm["head"]) if sm["head"] else None
    if b:
        flat = f" · 보합 {b['flat']:,}" if b["flat"] is not None else ""
        rows.append(("전체 시장 집계", f"주식 {b['total']:,}종목: 상승 {b['up']:,} · 하락 {b['dn']:,}{flat} · 거래 없음 {b['halt']:,}"))
    if m:
        rows.append(("주식 거래대금 합계", m.group(1).replace("억", "억원")))
    for k, lab in (("시장 폭", "52주 신고가·신저가"), ("거래 쏠림", "거래 집중도"), ("수급 1위", "순매수대금 1위")):
        if k in f:
            v = f[k]
            if k == "시장 폭":
                mm = re.search(r"52주 신고가\s*([\d,]+)\s*/\s*신저가\s*([\d,]+)", v)
                v = f"신고가 {mm.group(1)} · 신저가 {mm.group(2)}" if mm else v
            if k == "거래 쏠림":
                v = v.replace("억 중", "억원 중").replace("억)", "억원)")
            rows.append((lab, v))
    if rows:
        h.append("<div class='half'><div class='cap'>전체 시장</div><table class='t kv w'><tbody>" + "".join(f"<tr><th>{esc(a)}</th><td>{esc(c)}</td></tr>" for a, c in rows) + "</tbody></table>"
                 "<p class='note'>전체 시장 = 유동성 기준 적용 전 코스피·코스닥 상장 주식(ETF·ETN 등 제외, 종목 평가 대상과 다름). 상승·하락·보합은 전일 종가 대비 등락률이 0 초과·0 미만·0(거래 있음)인 종목, 거래 없음은 당일 거래량 0인 종목이며 서로 겹치지 않습니다.</p></div>")
    sec = [r for r in sm.get("sectors", []) if len(r) >= 7]
    if sec:
        def sect_tbl(rows_, title):
            body = "".join(f"<tr><td class='lbl'>{esc(sect_label(r[0]))}</td>{cell(('+' if r[2][:1] not in '+-' and r[2] not in ('0.00', '0') else '') + r[2].replace('-', '−') + '%')}"
                           f"<td class='num'>{esc(r[4])}/{esc(r[5])}</td><td class='num'>{esc(r[6])}</td></tr>" for r in rows_)
            return (f"<div class='half'><div class='cap'>{title}</div><table class='t'><thead><tr><th>업종</th><th>시총가중<br>등락률</th>"
                    f"<th>상승/하락<br>종목</th><th>거래대금<br>(억원)</th></tr></thead><tbody>{body}</tbody></table></div>")
        h.append(sect_tbl(sec[:5], "업종 강세 상위 5") + sect_tbl(sec[-5:][::-1], "업종 약세 하위 5"))
        h.append(f"<p class='note clear'>거래소 업종코드 기준 {len(sec)}개 업종(3종목 이상), 시가총액 가중 등락률 순. 업종명을 공식 자료에서 확인하지 못한 코드는 '업종명 미확인'으로 표시합니다.</p>")
    elif "업종" in f:
        m_ = re.search(r"강한\s*(.*?)\s*/\s*약한\s*(.*)$", f["업종"])
        if m_:
            h.append("<table class='t kv'><tbody>"
                     f"<tr><th>업종 강세 (시총가중 등락률)</th><td class='up'>{esc(sect_label(m_.group(1)))}</td></tr>"
                     f"<tr><th>업종 약세 (시총가중 등락률)</th><td class='dn'>{esc(sect_label(m_.group(2)))}</td></tr></tbody></table>")
    for key, title in (("flow_f", "외국인 순매수 상위 5"), ("flow_i", "기관 순매수 상위 5")):
        rows_ = sm[key]
        if rows_:
            body = "".join(f"<tr><td class='num'>{i}</td><td class='lbl'>{esc(r[0])}</td><td class='cdc'>{esc(r[1])}</td>{cell(r[2].replace('-', '−') + '%' if r[2][:1] in '+-' else r[2] + '%')}<td class='num'>{esc(eok(r[3]))}</td></tr>"
                           for i, r in enumerate(rows_, 1) if len(r) >= 4)
            h.append(f"<div class='half'><div class='cap'>{title}</div><table class='t'><thead><tr><th>#</th><th>종목</th><th>코드</th><th>등락률</th><th>순매수대금<br>(억원)*</th></tr></thead><tbody>{body}</tbody></table></div>")
    if sm["flow_f"] or sm["flow_i"]:
        h.append("<p class='note clear'>* 순매수대금은 KRX·NXT 통합 순위 자료이며 원자료 단위(백만원)를 억원으로 환산했습니다(원자료의 순매수대금÷순매수수량이 종가 수준임을 응답으로 확인). "
                 "종가·등락률은 KRX 기준이어서 통합 자료와 소폭 차이가 있을 수 있습니다.</p>")
    return "".join(h)


def sec_picks(D):
    h = ["<h2><span class='no'>Ⅱ</span> 주요 관찰 종목 <span class='sub'>점수 상위 20</span></h2>"]
    P = D.get("picks", [])
    if not P:
        return "".join(h) + "<p class='note'>이번 회차에는 점수 상위 종목이 없습니다.</p>"
    plan = bool(D.get("plan"))
    # 칸 순서(마크다운 표와 같음): 종가, 5일, 20일, 12-1개월, 52주 고점 대비, 외국인, 기관
    head = ("<thead><tr><th rowspan='2'>순위</th><th rowspan='2'>종목</th><th rowspan='2'>코드</th><th rowspan='2'>종가<br>(원)</th>"
            "<th colspan='3'>등락률</th><th colspan='3'>고점 대비·수급</th><th rowspan='2'>점수</th>"
            + ("<th colspan='2'>직전 보고</th><th colspan='4'>점수 구성</th>" if plan else "")
            + "</tr><tr><th>5일</th><th>20일</th><th>12-1개월<br>모멘텀</th><th>52주<br>고점 대비</th><th>외국인<br>20일</th><th>기관<br>20일</th>"
            + ("<th>순위<br>(점수)</th><th>변동</th><th>가격</th><th>재무</th><th>실적<br>가산</th><th>적용 항목</th>" if plan else "")
            + "</tr></thead>")
    n_fin = n_price = n_both = 0
    body = []
    for p in P:
        c = p["cells"]
        a1, a2, bn = p.get("ax1"), p.get("ax2"), p.get("bonus")
        n_fin += a1 is None and a2 is not None
        n_price += a2 is None and a1 is not None
        n_both += a1 is not None and a2 is not None
        mark = " <span class='fl'>†</span>" if (a1 is None and a2 is not None) else ""
        row = (f"<tr><td class='num'>{p['rank']}</td><td class='lbl'>{esc(p['name'])}{mark}</td><td class='cdc'>{esc(p['code'])}</td>"
               f"{plain(c[0])}{cell(c[1])}{cell(c[2])}{cell(c[3])}{cell(c[4])}{cell(c[5])}{cell(c[6])}<td class='num sc'>{esc(p['score'])}</td>")
        if plan:
            basis = "가격·재무" if (a1 is not None and a2 is not None) else ("단일(재무)" if a2 is not None else ("단일(가격)" if a1 is not None else "—"))
            if "prev" in p:
                pr = p["prev"]
                dif = pr["rank"] - p["rank"]
                chg = f"+{dif}" if dif > 0 else (f"−{-dif}" if dif < 0 else "0")
                prev_cell = f"<td class='num'>{pr['rank']} ({pr['score']:.0f})</td>{cell(chg)}"
            else:
                prev_cell = "<td class='num na'>신규</td><td class='num na'>—</td>"
            cls = " fl" if basis.startswith("단일") else ""
            row += (prev_cell + f"{plain('—' if a1 is None else a1)}{plain('—' if a2 is None else a2)}{plain('—' if bn is None else bn)}"
                    f"<td class='lbl{cls}'>{basis}</td>")
        body.append(row + "</tr>")
    h.append(f"<table class='t keep wide'>{head}<tbody>{''.join(body)}</tbody></table>")
    h.append("<p class='note'>등락률은 종가 기준이며 모멘텀 12-1개월은 최근 1개월을 제외한 12개월 등락률, 외국인·기관 20일은 20거래일 순매수대금 ÷ 거래대금입니다. "
             "▲ 상승·순매수 ▼ 하락·순매도 ● 0 — 산출 불가(0 아님).</p>")
    if plan:
        notes = ["점수 구성은 유동성 통과 종목 내 상대순위(백분위 0~100)이며 점수는 가격·재무 항목의 평균입니다. 한 항목만 산출되는 종목은 단일 평가항목이 적용되어 그 항목의 순위가 곧 점수입니다. "
                 "실적 가산 대상은 0.8×항목 평균 + 0.2×실적 백분위입니다. 직전 보고 순위(점수)는 직전 보고일 상위 20 기록이며 기록에 없던 종목은 신규로 표시합니다. "
                 f"적용 항목 집계(실제 계산값): 가격·재무 {n_both} · 단일(가격) {n_price} · 단일(재무) {n_fin} (합계 {len(P)})."]
        if n_fin:
            notes.append(f"† 단일(재무) {n_fin}개: 상장 후 가격 기록이 짧아(약 200거래일 미만) 가격 항목을 산출하지 못했습니다. 점수 100은 재무 항목 1위를 뜻하며 가격 항목 평가는 반영되지 않았습니다.")
        if n_price:
            notes.append(f"단일(가격) {n_price}개: 재무 항목이 산출되지 않는 종목(금융업 등)입니다.")
        notes.append("실적 가산(F18)은 증권사 컨센서스 대비 서프라이즈가 아니라 과거 EPS 시계열로 산출한 지표이며, 실적 공개 시점은 실제 공시일이 아닌 추정일(분기말+45일, 결산기말+90일)입니다.")
        h.append("".join(f"<p class='note'>{esc(n)}</p>" for n in notes))
    return "".join(h)


EXIT_WHY = {"밤사이 너무 많이 오름": "야간 수익률 상위 10% 해당", "거래가 너무 적어짐": "유동성 기준 미달",
            "점수가 아래 20% 쪽으로 밀림": "점수 상위 20% 경계 미만"}


def sec_changes(D):
    h = ["<h2><span class='no'>Ⅲ</span> 관찰 종목 변동 현황</h2>"]
    H = D.get("H", 20)
    h.append(f"<p class='lead'>유지 <b>{D.get('keep_n', 0)}</b> · 신규 편입 <b>{len(D.get('new', []))}</b> · 편출 <b>{len(D.get('exits', []))}</b></p>")
    if D.get("new"):
        body = "".join(f"<tr><td class='lbl'>{esc(x['name'])}</td><td class='cdc'>{esc(x['code'])}</td>{plain(x['close'])}<td class='num'>{x['rank']}</td><td class='num'>0</td></tr>" for x in D["new"])
        h.append(f"<div class='cap'>신규 편입</div><table class='t keep'><thead><tr><th>종목</th><th>코드</th><th>종가(원)</th><th>현재 순위</th><th>경과 거래일</th></tr></thead><tbody>{body}</tbody></table>")
    else:
        h.append("<p class='note'>신규 편입: 해당 없음</p>")
    if D.get("exits"):
        body = "".join(f"<tr><td class='lbl'>{esc(x['name'])}</td><td class='cdc'>{esc(x['code'])}</td><td class='num'>{esc(x['since'])}</td><td class='num'>{x['days']}</td>{cell(x['ret'])}<td class='lbl'>{esc(EXIT_WHY.get(x['why'], x['why']))}</td></tr>" for x in D["exits"])
        h.append(f"<div class='cap'>편출</div><table class='t keep'><thead><tr><th>종목</th><th>코드</th><th>편입일</th><th>경과<br>거래일</th><th>편입 후<br>등락률</th><th>편출 사유</th></tr></thead><tbody>{body}</tbody></table>")
    else:
        h.append("<p class='note'>편출: 해당 없음</p>")
    why = D.get("n_excluded")
    h.append(f"<div class='cap'>편입·편출 기준</div><p class='note b'>편입: 점수 상위 20 첫 진입. 편출(하나라도 해당 시): 편입 후 {H}거래일 경과 · 점수가 상위 20% 경계(전체 종목 점수의 80번째 백분위) 미만 · "
             f"유동성 기준 미달 · 야간 수익률 상위 10% 해당(이번 회차 {why}종목). 편입 후 등락률은 편입일 종가 대비 자료 기준일 종가이며 거래비용·세금은 반영하지 않았습니다.</p>")
    return "".join(h)


def sec_track(D):
    h = ["<h2><span class='no'>Ⅳ</span> 관찰 종목 성과</h2>"]
    T = D.get("track", [])
    if not T:
        h.append("<p class='note'>기록 없음(오늘부터 누적).</p>")
        return "".join(h)
    body = "".join(f"<tr><td class='num'>{esc(t['date'])}</td><td class='num'>{t['days']}</td><td class='num'>{t['n']}</td>{cell(t['mine'])}{cell(t['all'])}{cell(t['diff'].replace('%', '%p'))}<td class='num'>{esc(t['up'])}</td></tr>" for t in T)
    h.append("<table class='t keep'><thead><tr><th>선정일</th><th>경과<br>거래일</th><th>종목 수</th><th>선정 종목<br>평균 수익률</th>"
             "<th>비교 대상<br>평균 수익률</th><th>초과수익률<br>(%p)</th><th>상승 종목<br>비율</th></tr></thead>"
             f"<tbody>{body}</tbody></table>")
    h.append("<p class='note b'>선정일 종가 기준 관찰 성과이며 실제 매매 수익률이 아닙니다. 보고서는 다음 거래일 아침에 발송되므로 선정일 종가로는 매매할 수 없었고, "
             "거래비용·세금도 반영하지 않았습니다. 비교 대상은 유동성 기준 통과 전체 종목의 단순 평균이며 시장지수(코스피·코스닥)가 아닙니다. "
             "초과수익률 = 선정 종목 평균 − 비교 대상 평균.</p>")
    most = D.get("track_most", 0)
    H = D.get("H", 20)
    if most < H:
        h.append(f"<p class='warn'>관찰 기간 부족으로 평가 유보 — 가장 긴 기록이 {most}거래일이며 평가모형은 {H}거래일 단위로 검증되었습니다.</p>")
    return "".join(h)


def _f2(v, pp=False):
    if v is None or not isinstance(v, (int, float)) or v != v:
        return "—"
    v = 0.0 if abs(v) < 0.005 else v
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.2f}" + ("%p" if pp else "%")


def sec_track_fix(D):
    """개선판 Ⅳ(REPORT_FIX=1): 관찰 성과와 매매 가능 성과를 나눠 적고, 비교 대상을 주석 정의(유동성 통과)와 맞춘다."""
    T = D.get("track2")
    if not T:
        return sec_track(D)
    h = ["<h2><span class='no'>Ⅳ</span> 관찰 종목 성과</h2>"]
    cost = D.get("track2_cost", 0.3)
    body = []
    for t in T:
        dd = None if t.get("trd_mine") is None or t.get("trd_all") is None else t["trd_mine"] - t["trd_all"]
        miss = f"<span class='fl'>*</span>" if t.get("trd_miss") else ""
        body.append(f"<tr><td class='num'>{esc(t['date'])}</td><td class='num'>{t['days']}</td><td class='num'>{t['n']}</td>"
                    f"{cell(_f2(t['obs_mine']))}{cell(_f2(t['obs_all']))}{cell(_f2(t['obs_mine'] - t['obs_all'], True))}<td class='num'>{t.get('obs_up', 0):.0f}%</td>"
                    f"{cell(_f2(t.get('trd_mine')))}{cell(_f2(t.get('trd_all')))}{cell(_f2(dd, True))}{miss}</tr>")
    h.append("<table class='t keep wide'><thead><tr><th rowspan='2'>선정일</th><th rowspan='2'>경과<br>거래일</th><th rowspan='2'>종목<br>수</th>"
             "<th colspan='4'>관찰 성과(선정일 종가 기준)</th><th colspan='3'>매매 가능 성과(다음 거래일 시가·비용 반영)</th></tr>"
             "<tr><th>선정 종목</th><th>비교 대상</th><th>초과(%p)</th><th>상승 비율</th><th>선정 종목</th><th>비교 대상</th><th>초과(%p)</th></tr></thead>"
             f"<tbody>{''.join(body)}</tbody></table>")
    h.append(f"<p class='note b'>평균 수익률이며 점수가 아닙니다. 관찰 성과는 선정일 종가 기준(보고서 발송 전 가격이라 실제 매매 불가), "
             f"매매 가능 성과는 다음 거래일 시가 매수·최근 종가 평가에 선정 종목 거래비용 {cost}% 차감(세금·호가 미반영). "
             "비교 대상 = 선정일 유동성 기준 통과 종목 단순 평균(시장지수 아님)."
             + (" * 다음 거래일 시가가 없는 종목은 빼고 평균." if any(t.get("trd_miss") for t in T) else "") + "</p>")
    most = max((t["days"] for t in T), default=0)
    H = D.get("H", 20)
    if most < H:
        h.append(f"<p class='warn'>관찰 기간 부족으로 평가 유보 — 가장 긴 기록이 {most}거래일이며 평가모형은 {H}거래일 단위로 검증되었습니다.</p>")
    return "".join(h)


def sec_model(D, oos, fix=False):
    h = ["<h2><span class='no'>Ⅴ</span> 현행 평가모형 검증</h2>"]
    pub = "실적 공개일(정기보고서 실제 접수일, 없으면 추정일)" if fix else "실적 공개 추정일"
    P = D.get("perf")
    if D.get("plan"):
        h.append("<div class='cap'>종목 평가 기준</div><table class='t kv'><tbody>"
                 "<tr><th>가격 항목 (50%)</th><td>52주 고점 근접도 + 모멘텀 경로 연속성(F06: 12-1개월 구간 상승일−하락일 비율)</td></tr>"
                 "<tr><th>재무 건전성 및 현금창출력 항목 (50%)</th><td>영업현금흐름/EV(F17) + F-스코어 8점 점검(F19). 금융업은 산출하지 않음</td></tr>"
                 "<tr><th>실적 가산 (20%)</th><td>과거 EPS 시계열 기반 SUE(F18, 컨센서스 아님). " + pub + " 후 20거래일, 해당 값이 50종목 이상인 날만 적용</td></tr>"
                 f"<tr><th>제외</th><td>야간 수익률 상위 10%({D.get('n_excluded', 0)}종목), 20일 평균 거래대금 10억원 미만, 종가 1,000원 미만</td></tr>"
                 "<tr><th>점수</th><td>유동성 통과 종목 내 상대순위 평균(0~100). 절대 평가가 아니며, 산출 가능한 항목이 하나뿐이면 단일 평가항목을 적용</td></tr></tbody></table>")
    if P:
        h.append(f"<div class='cap'>모의검증 성과 (과거 {esc(P['first'])} ~ {esc(P['last'])}, {P['n']}회 · {D.get('H', 20)}거래일 간격 · 점수 상위 10% 동일가중 · 거래비용 {D.get('cost', 0.3)}% 차감)</div>")
        rows = [("검증 기간 · 횟수", f"{P['first']} ~ {P['last']} · {P['n']}회", None),
                ("연환산 수익률", P["annual_top"], P["annual_all"]),
                ("1회(20거래일)당 평균 수익률", P["per_top"], P["per_all"]),
                ("1회당 평균 초과수익률", P["per_exc"].replace("%", "%p"), None),
                ("초과수익 달성률", P["hit"], None),
                ("최악의 1회 수익률", P["worst_top"], P["worst_all"]),
                (f"최근 {P['recent_n']}회(약 1년) 평균 초과수익률", P["recent_exc"].replace("%", "%p"), None)]
        body = []
        for lab, a, b in rows:
            ca = cell(a) if re.match(r"^[+−-]|^—$", str(a)) else (plain(a) if a else "<td></td>")
            cb = "<td></td>" if b is None else cell(b)
            body.append(f"<tr><td class='lbl'>{lab}</td>{ca}{cb}</tr>")
        h.append("<table class='t keep'><thead><tr><th>항목</th><th>점수 상위 10%</th><th>비교 대상 평균*</th></tr></thead><tbody>" + "".join(body) + "</tbody></table>")
        h.append("<p class='note'>* 비교 대상 = 유동성 기준 통과 전체 종목 평균(시장지수 아님). 평균 초과수익률 = 상위 10% 수익률 − 비교 대상 수익률의 회차 평균, "
                 "초과수익 달성률 = 비교 대상을 상회한 회차 비율. 평가모형이 전체 기간의 자료를 활용하여 선정되었으므로 이 성과는 실제 성과보다 높게 나타날 수 있습니다.</p>")
    h.append("<div class='cap'>기간 분할 재검증 결과</div>")
    if oos and oos.get("rows"):
        per = oos.get("period") or "2019년 이후"
        h.append(f"<p class='note b'>전체 기간 자료로 선정한 평가모형을 앞 기간(2011~2018)에서 신호를 재판정한 뒤 뒤 기간({esc(per)})에 고정 적용한 결과이며, "
                 "독립적인 표본외 검증이 아닙니다. 20거래일 간격, 다음 거래일 종가 체결, 거래비용 0.3% 차감 기준입니다.</p>")
        body = "".join(f"<tr><td class='lbl'>{esc(OOS_LABEL.get(r[0].split(' ', 1)[-1], r[0]))}</td><td class='num'>{esc(r[1])}</td><td class='num'>{esc(r[2])}</td><td class='lbl'>{esc(r[3])}</td></tr>" for r in oos["rows"])
        h.append("<table class='t keep'><thead><tr><th>점검</th><th>측정값</th><th>사전 설정 기준</th><th>기준 대비</th></tr></thead><tbody>" + body + "</tbody></table>")
    else:
        h.append("<p class='note'>기간 분할 재검증 결과 자료를 읽지 못해 이번 보고서에는 수록하지 않았습니다.</p>")
    if fix:
        h.append("<p class='warn'>검증 상태: 구간을 미리 나누고 실제 공시일·실제 시가총액을 반영한 정밀 재검증에서 개발 구간 기준 미달 — 현행 모형은 '검증 제한'이며 점수는 참고용 상대순위입니다.</p>")
    h.append("<ul class='lim'>" + "".join(f"<li>{esc(n)}</li>" for n in (LIMITS_FIX if fix else LIMITS)) + "</ul>")
    return "".join(h)


OOS_LABEL = {"평균 순초과": "평균 초과수익률(비용 차감 후)", "이긴 회차 비율": "초과수익 달성률", "최근 3년 순초과": "최근 3년 평균 초과수익률"}
LIMITS = [
    "평가모형 선정 과정의 한계: 모형 구성이 전체 기간의 자료를 활용하여 선정되었으며, 기간 분할 재검증은 이를 사후에 나누어 본 것으로 완전한 표본외 검증보다 신뢰도가 낮습니다.",
    "생존편향: 분석 대상이 현재 상장 종목에 한정되어 상장폐지 종목이 빠져 있으며, 그 영향 수준은 미검증입니다.",
    "재무자료: 정정 공시로 수정된 값의 영향은 미검증이며, 재무 공개 시점은 실제 공시일이 아닌 추정일(분기말+45일, 결산기말+90일)입니다.",
    "시가총액: 과거 시가총액은 현재 상장주식수 × 수정종가로 근사한 값이며 당시 실제 주식수를 반영하지 않습니다.",
    "F17·F19는 간이 계산이며 F18은 컨센서스가 아닌 EPS 시계열 기반입니다.",
    "거래비용은 일률적으로 0.3%를 적용하였으며, 실제 수수료·세금·호가 및 거래정지 등에 따른 개별 거래 제약은 반영하지 않았습니다.",
]

LIMITS_FIX = [
    LIMITS[0],
    "생존편향: 상장폐지 종목 자료가 없어 영향을 측정할 수 없으며, 과거 성과가 실제보다 높게 나타날 수 있습니다.",
    "재무자료: 최신 정정본 값(최초 공시 수치 미보존)이며, 공개 시점은 정기보고서 실제 최초 접수일(기록이 없으면 분기말+45일·결산기말+90일 추정일)입니다.",
    LIMITS[3],
    LIMITS[4],
    LIMITS[5],
]


CSS = """
@page { size: A4; margin: 11mm 12mm 13mm 12mm;
  @bottom-center { content: "국내 주식시장 일일 수치 보고서 · " counter(page) " / " counter(pages); font-size: 7.5pt; color: #777; } }
* { box-sizing: border-box; }
body { font-family: 'Noto Sans CJK KR', 'Noto Sans KR', sans-serif; font-size: 9pt; line-height: 1.42; color: #1c1c1c; }
.title { font-size: 17pt; font-weight: 700; margin: 0 0 4pt; padding-bottom: 3pt; border-bottom: 2.2pt solid #1f3864; color: #1f3864; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
table.meta { width: auto; margin: 0 0 6pt; font-size: 8.8pt; } table.meta th { text-align: left; color: #555; font-weight: 500; padding: 0.8pt 12pt 0.8pt 0; } table.meta td { padding: 0.8pt 0; }
h2 { font-size: 11.5pt; margin: 10pt 0 4pt; padding: 2pt 6pt; background: #eef2f8; border-left: 4pt solid #1f3864; color: #1f3864; page-break-after: avoid; }
h2 .no { margin-right: 4pt; } h2 .sub { font-size: 8.3pt; font-weight: 400; color: #555; margin-left: 6pt; }
.cap { font-size: 9pt; font-weight: 700; margin: 6pt 0 2pt; color: #333; page-break-after: avoid; }
.t { font-size: 8pt; margin: 0 0 3pt; }
.t th { background: #1f3864; color: #fff; font-weight: 600; padding: 2.5pt 3pt; text-align: center; border: 0.5pt solid #1f3864; line-height: 1.25; }
.t td { padding: 1.15pt 3.5pt; border-bottom: 0.5pt solid #d5d9e0; }
.t tbody tr:nth-child(even) td { background: #f7f9fc; }
.t tr { page-break-inside: avoid; } .t thead { display: table-header-group; }
td.num { text-align: right; white-space: nowrap; } td.lbl { text-align: left; } td.sc { font-weight: 700; }
.cdc { font-size: 7.4pt; color: #777; text-align: center; font-family: 'DejaVu Sans Mono', monospace; white-space: nowrap; }
.digest { font-size: 9.4pt; line-height: 1.5; margin: 2pt 0 5pt; padding: 4pt 8pt; background: #f4f7fb; border-left: 3pt solid #1f3864; }
.up { color: #c62828; } .dn { color: #1e5bc6; } .eq { color: #555; } .na { color: #999; }
.kv.w th { width: 36%; } .kv th { background: #f1f3f7; color: #333; text-align: left; font-weight: 600; width: 27%; padding: 2.2pt 5pt; border: 0; border-bottom: 0.5pt solid #d5d9e0; }
.kv td { text-align: left; padding: 2.2pt 5pt; border-bottom: 0.5pt solid #d5d9e0; } .kv tbody tr:nth-child(even) td { background: none; }
.note { font-size: 7.4pt; color: #555; margin: 1.5pt 0 3pt; line-height: 1.35; } .note.b { color: #333; font-size: 8pt; }
.warn { font-size: 8.2pt; margin: 5pt 0; padding: 3.5pt 6pt; border: 1pt solid #b58105; background: #fff8e6; color: #5c4200; }
.lead { font-size: 9.5pt; margin: 2pt 0 3pt; } .fl { color: #b26a00; font-weight: 700; }
.half { width: 49%; display: inline-block; vertical-align: top; margin-right: 1%; } .clear { clear: both; }
.lim { font-size: 7.8pt; color: #444; margin: 3pt 0 3pt 12pt; padding: 0; } .lim li { margin: 1pt 0; }
.keep { page-break-inside: avoid; } .sect { page-break-inside: avoid; } .wide { font-size: 7.4pt; } .wide th { padding: 2pt 1.5pt; } .wide td { padding: 1.1pt 2.2pt; }
"""


def build_html(day, D, summary_text="", oos_text="", fix=None):
    if fix is None:
        fix = os.environ.get("REPORT_FIX", "") == "1"   # 기본 꺼짐: 운영 보고서는 그대로
    sm = parse_summary(summary_text) if summary_text else {"date": "", "idx": [], "facts": {}, "flow_f": [], "flow_i": [], "head": "", "sectors": []}
    oos = parse_oos(oos_text)
    gate_bad = []
    if fix:
        from seed.report_gate import check
        gate_bad, gate_warn = check(D, day)
        for x in gate_bad + gate_warn:
            print(("수치 검증 실패: " if x in gate_bad else "수치 검증 경고: ") + x, file=sys.stderr)
    if gate_bad:
        body = [f"<h2><span class='no'>Ⅱ~Ⅴ</span> 종목 평가 수치 — 검증 실패로 미수록</h2><p class='warn'>발송 전 자동 점검에서 수치 자료 오류가 확인되어 이번 보고서에는 종목 평가·성과 수치를 싣지 않았습니다. 사유: "
                + esc(" · ".join(gate_bad)) + "</p>"]
    else:
        body = [sec_picks(D), sec_changes(D), f"<div class='sect'>{sec_track_fix(D) if fix else sec_track(D)}</div>", sec_model(D, oos, fix)]
    parts = [head_block(day, D, sm), sec_market(sm), *body,
             "<p class='note' style='margin-top:8pt'>본 보고서는 모의 관찰 기록이며 매매를 권유하지 않습니다. 투자 판단과 책임은 사용자에게 있으며, 시세 자료는 개인 투자 목적으로만 사용합니다.</p>"]
    return f"<html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{''.join(parts)}</body></html>"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--quant", required=True, help="quant.analyze 마크다운(옆에 .json)")
    ap.add_argument("--summary", default="")
    ap.add_argument("--oos", default="")
    ap.add_argument("--day", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    D = json.load(open(os.path.splitext(a.quant)[0] + ".json", encoding="utf-8"))
    rd = lambda p: open(p, encoding="utf-8").read() if p and os.path.exists(p) else ""
    h = build_html(a.day, D, rd(a.summary), rd(a.oos))
    if a.out.endswith(".html"):
        open(a.out, "w", encoding="utf-8").write(h)
    else:
        from weasyprint import HTML
        HTML(string=h).write_pdf(a.out)
    print("만듦:", a.out)


if __name__ == "__main__":
    sys.exit(main())
