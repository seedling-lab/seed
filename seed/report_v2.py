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
    sym = {"up": "▲", "dn": "▼", "eq": "●"}[k] if mark else ""
    body = t.lstrip("+−-") if k in ("up", "dn", "eq") else t
    sign = {"up": "+", "dn": "−", "eq": ""}[k]
    return f"<td class='num {k}'>{sym}{sign}{esc(body)}</td>"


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
    mm = re.search(r">\s*(이 시험은[^\n]*)", text)
    if mm:
        o["note"] = mm.group(1).strip()
    lim = re.search(r"##\s*한계[^\n]*\n(.*)$", text, re.S)
    if lim:
        for ln in lim.group(1).splitlines():
            ln = ln.strip()
            if ln.startswith("- "):
                o["limits"].append(ln[2:].strip())
    return o


# ── 조각
def head_block(day, D, sm):
    d = date.fromisoformat(day)
    asof = D.get("asof", "")
    sdate = sm.get("date") or ""
    rows = [("작성일", f"{day} ({WD[d.weekday()]})"), ("자료 기준일", f"{esc(asof)} 종가 (직전 거래일)" if asof else "—")]
    if sdate and sdate != asof:
        rows.append(("시장 동향 기준일", esc(sdate)))
    rows.append(("대상", "국내 상장 주식 중 유동성 기준 통과 종목 " + (f"{D['n_universe']:,}개" if D.get("n_universe") else "")))
    t = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    return (f"<div class='title'>국내 주식시장 일일 수치 보고서</div><table class='meta'>{t}</table>")


def sec_market(sm):
    h = ["<h2><span class='no'>Ⅰ</span> 시장 동향</h2>"]
    if sm["idx"]:
        h.append("<table class='t'><thead><tr><th>지수</th><th>종가</th><th>등락률</th><th>상승 종목</th><th>하락 종목</th></tr></thead><tbody>")
        for r in sm["idx"][:4]:
            if len(r) >= 5:
                pct = r[2] if r[2][:1] in "+-−" else "+" + r[2] if r[2] not in ("0.00", "0") else r[2]
                pct = pct.replace("-", "−") + "%"
                h.append(f"<tr><td class='lbl'>{esc(r[0])}</td><td class='num'>{fmt_close(r[1])}</td>{cell(pct)}<td class='num'>{esc(r[3])}</td><td class='num'>{esc(r[4])}</td></tr>")
        h.append("</tbody></table><p class='note'>상승·하락 종목 수는 해당 지수 구성 종목 기준.</p>")
    f = sm["facts"]
    rows = []
    if sm["head"]:
        m = re.search(r"주식 거래대금 합계\s*([\d,]+억)", sm["head"])
        m2 = re.search(r"주식 상승\s*([\d,]+)\s*/\s*하락\s*([\d,]+)\s*/\s*거래 없음\s*([\d,]+)", sm["head"])
        if m2:
            rows.append(("상승·하락 종목 수(전 시장 주식)", f"상승 {m2.group(1)} · 하락 {m2.group(2)} · 거래 없음 {m2.group(3)}"))
        if m:
            rows.append(("주식 거래대금 합계", m.group(1)))
    for k, lab in (("시장 폭", "52주 신고가·신저가"), ("거래 쏠림", "거래 집중도"), ("수급 1위", "수급 1위")):
        if k in f:
            v = f[k]
            if k == "시장 폭":
                mm = re.search(r"52주 신고가\s*([\d,]+)\s*/\s*신저가\s*([\d,]+)", v)
                v = f"신고가 {mm.group(1)} · 신저가 {mm.group(2)}" if mm else v
            rows.append((lab, v))
    if rows:
        h.append("<table class='t kv'><tbody>" + "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in rows) + "</tbody></table>")
    sec = [r for r in sm.get("sectors", []) if len(r) >= 7]
    if sec:
        def sect_tbl(rows, title):
            body = "".join(f"<tr><td class='lbl'>{esc(r[0])}</td>{cell(('+' if r[2][:1] not in '+-' and r[2] not in ('0.00', '0') else '') + r[2].replace('-', '−') + '%')}"
                           f"<td class='num'>{esc(r[4])}/{esc(r[5])}</td><td class='num'>{esc(r[6])}</td></tr>" for r in rows)
            return (f"<div class='half'><div class='cap'>{title}</div><table class='t'><thead><tr><th>업종</th><th>시총가중<br>등락률</th>"
                    f"<th>상승/하락<br>종목</th><th>거래대금<br>(억원)</th></tr></thead><tbody>{body}</tbody></table></div>")
        h.append(sect_tbl(sec[:5], "업종 강세 상위 5") + sect_tbl(sec[-5:][::-1], "업종 약세 하위 5"))
        h.append(f"<p class='note clear'>업종 = 거래소 업종코드 기준 {len(sec)}개 중 3종목 이상 업종, 시총가중 등락률 순. '기타(코드)'는 업종 이름을 찾지 못한 코드입니다.</p>")
    elif "업종" in f:
        m = re.search(r"강한\s*(.*?)\s*/\s*약한\s*(.*)$", f["업종"])
        if m:
            h.append("<table class='t kv'><tbody>"
                     f"<tr><th>업종 강세 (시총가중 등락률)</th><td class='up'>{esc(m.group(1))}</td></tr>"
                     f"<tr><th>업종 약세 (시총가중 등락률)</th><td class='dn'>{esc(m.group(2))}</td></tr></tbody></table>")
    for key, title in (("flow_f", "외국인 순매수 상위 5"), ("flow_i", "기관 순매수 상위 5")):
        rows = sm[key]
        if rows:
            body = "".join(f"<tr><td class='num'>{i}</td><td class='lbl'>{esc(r[0])}</td><td class='num'>{esc(r[1])}</td>{cell(r[2].replace('-', '−') + '%' if r[2][:1] in '+-' else r[2] + '%')}<td class='num'>{esc(r[3])}</td></tr>"
                           for i, r in enumerate(rows, 1) if len(r) >= 4)
            h.append(f"<div class='half'><div class='cap'>{title}</div><table class='t'><thead><tr><th>#</th><th>종목</th><th>코드</th><th>등락률</th><th>순매수대금*</th></tr></thead><tbody>{body}</tbody></table></div>")
    if sm["flow_f"] or sm["flow_i"]:
        h.append("<p class='note clear'>* 순매수대금은 메리츠 통합(KRX+NXT) 순위 자료의 표기 단위 그대로이며, 등락률은 KRX 종가 기준입니다.</p>")
    return "".join(h)


def sec_picks(D):
    h = ["<h2><span class='no'>Ⅱ</span> 주요 관찰 종목 <span class='sub'>점수 상위 20</span></h2>"]
    P = D.get("picks", [])
    if not P:
        return "".join(h) + "<p class='note'>이번 회차에는 점수 상위 종목이 없습니다.</p>"
    # 칸 순서(마크다운 표와 같음): 종가, 5일, 20일, 12-1개월, 52주 고점 대비, 외국인, 기관
    head = ("<thead><tr><th>순위</th><th>종목</th><th>종가(원)</th><th>5일<br>등락률</th><th>20일<br>등락률</th>"
            "<th>모멘텀<br>12-1개월</th><th>52주 고점<br>대비</th><th>외국인<br>20일</th><th>기관<br>20일</th><th>점수</th></tr></thead>")
    body = []
    for p in P:
        c = p["cells"]
        mark = " <span class='fl'>†</span>" if (p.get("ax1") is None and p.get("ax2") is not None) else ""
        body.append(f"<tr><td class='num'>{p['rank']}</td><td class='lbl'>{esc(p['name'])}<span class='cd'>{esc(p['code'])}</span>{mark}</td>"
                    f"{plain(c[0])}{cell(c[1])}{cell(c[2])}{cell(c[3])}{cell(c[4], mark=False)}{cell(c[5], mark=False)}{cell(c[6], mark=False)}<td class='num sc'>{esc(p['score'])}</td></tr>")
    h.append(f"<table class='t keep'>{head}<tbody>{''.join(body)}</tbody></table>")
    h.append("<p class='note'>등락률은 종가 기준 %. 모멘텀 12-1개월 = 12개월 전 종가 대비 1개월 전 종가 등락률(최근 1개월 제외). "
             "외국인·기관 20일 = 최근 20거래일 순매수대금 ÷ 20일 거래대금(%, 거래대금 대비 비율). "
             "— 는 산출 불가(상장 후 가격 기록 부족 등)이며 0 이 아닙니다.</p>")
    # 선정 근거
    if D.get("plan"):
        has_prev = any("prev" in p for p in P)
        head = ("<thead><tr><th>순위</th><th>종목</th><th>점수</th>"
                + (f"<th>직전 보고<br>순위 (점수)</th><th>순위<br>변화</th>" if has_prev or D.get("prev_date") else "")
                + "<th>가격 축</th><th>재무 축</th><th>실적 가산</th><th>점수 산정</th></tr></thead>")
        body = []
        n_fin = n_price = 0
        for p in P:
            n_fin += p.get("ax1") is None and p.get("ax2") is not None
            n_price += p.get("ax2") is None and p.get("ax1") is not None
        body = []
        for p in P:
            a1, a2, bn = p.get("ax1"), p.get("ax2"), p.get("bonus")
            basis = "가격+재무" if (a1 is not None and a2 is not None) else ("재무 축만" if a2 is not None else ("가격 축만" if a1 is not None else "—"))
            if "prev" in p:
                pr = p["prev"]
                dif = pr["rank"] - p["rank"]
                chg = f"+{dif}" if dif > 0 else (f"−{-dif}" if dif < 0 else "0")
                prev_cell = f"<td class='num'>{pr['rank']} ({pr['score']:.0f})</td>{cell(chg, mark=False)}"
            else:
                prev_cell = "<td class='num na'>신규 진입</td><td class='num na'>—</td>"
            cls = " class='fl'" if basis in ("재무 축만", "가격 축만") else ""
            body.append(f"<tr><td class='num'>{p['rank']}</td><td class='lbl'>{esc(p['name'])}</td><td class='num sc'>{esc(p['score'])}</td>"
                        + (prev_cell if (has_prev or D.get("prev_date")) else "")
                        + f"{plain('—' if a1 is None else a1)}{plain('—' if a2 is None else a2)}{plain('—' if bn is None else bn)}<td class='lbl'{cls}>{basis}</td></tr>")
        h.append("<div class='cap'>선정 근거 — 점수 구성</div>"
                 f"<table class='t keep'>{head}<tbody>{''.join(body)}</tbody></table>")
        notes = ["가격 축·재무 축·실적 가산은 유동성 기준 통과 종목 내 상대순위(백분위, 0~100)입니다. 점수 = 두 축 평균(한 축만 있으면 그 축), "
                 "실적 가산 대상은 0.8×축 평균 + 0.2×실적 백분위. 직전 보고 순위·점수는 직전 보고일 상위 20 기록 기준(밖이었던 종목은 신규 진입)."]
        if n_fin:
            notes.append(f"† 상장 후 가격 기록이 짧아(약 200거래일 미만) 가격 축 없이 재무 축만으로 점수가 매겨진 종목 {n_fin}개. "
                         "이 경우 재무 축 순위 하나가 곧 점수이므로, 점수 100은 재무 축 1위일 뿐 두 축을 모두 통과했다는 뜻이 아닙니다.")
        if n_price:
            notes.append(f"재무 축 값이 없어(금융업 등) 가격 축만으로 점수가 매겨진 종목 {n_price}개(점수 산정 열에 '가격 축만' 표시).")
        h.append("".join(f"<p class='note'>{esc(n)}</p>" for n in notes))
    return "".join(h)


def sec_changes(D):
    h = ["<h2><span class='no'>Ⅲ</span> 관찰 종목 변동 현황</h2>"]
    H = D.get("H", 20)
    h.append(f"<p class='lead'>유지 <b>{D.get('keep_n', 0)}</b> · 신규 편입 <b class='up'>{len(D.get('new', []))}</b> · 편출 <b class='dn'>{len(D.get('exits', []))}</b></p>")
    if D.get("new"):
        body = "".join(f"<tr><td class='lbl'>{esc(x['name'])}<span class='cd'>{esc(x['code'])}</span></td>{plain(x['close'])}<td class='num'>{x['rank']}</td><td class='num'>0</td></tr>" for x in D["new"])
        h.append(f"<div class='cap'>신규 편입</div><table class='t keep'><thead><tr><th>종목</th><th>종가(원)</th><th>현재 순위</th><th>경과 거래일</th></tr></thead><tbody>{body}</tbody></table>")
    else:
        h.append("<p class='note'>신규 편입 없음.</p>")
    if D.get("exits"):
        body = "".join(f"<tr><td class='lbl'>{esc(x['name'])}<span class='cd'>{esc(x['code'])}</span></td><td class='num'>{esc(x['since'])}</td><td class='num'>{x['days']}</td>{cell(x['ret'])}<td class='lbl'>{esc(x['why'])}</td></tr>" for x in D["exits"])
        h.append(f"<div class='cap'>편출</div><table class='t keep'><thead><tr><th>종목</th><th>편입일</th><th>경과<br>거래일</th><th>편입 후<br>등락률</th><th>편출 사유</th></tr></thead><tbody>{body}</tbody></table>")
    else:
        h.append("<p class='note'>편출 없음.</p>")
    why = D.get("n_excluded")
    h.append(f"<div class='cap'>편입·편출 기준</div><p class='note b'>편입: 점수 상위 20 첫 진입. 편출: 편입 후 {H}거래일 경과 · 점수 하위 20% 밖으로 이동 · 유동성 기준 탈락 · "
             f"야간 수익률 상위 10% 해당(이번 회차 {why}종목). 편입 이후 등락률은 편입일 종가 대비 자료 기준일 종가입니다(비용 미반영).</p>")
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
    h.append("<p class='note'>실제 선정 이후 관찰 성과입니다(과거 모의검증과 별개). 수익률 = 선정일 종가 → 자료 기준일 종가, 거래비용·세금 미반영. "
             "비교 대상 = 유동성 기준 통과 전체 종목의 단순 평균이며 시장지수(코스피·코스닥)가 아닙니다. 초과수익률 = 선정 종목 평균 − 비교 대상 평균.</p>")
    most = D.get("track_most", 0)
    H = D.get("H", 20)
    if most < H:
        h.append(f"<p class='warn'>관찰 기간 부족으로 성과 판단 유보 — 가장 긴 기록이 {most}거래일이며 점수는 {H}거래일 단위로 검증했습니다. {H}거래일 이상 누적되기 전에는 이 표로 평가모형의 적합성을 판단하지 않습니다.</p>")
    return "".join(h)


def sec_model(D, oos):
    h = ["<h2><span class='no'>Ⅴ</span> 현행 평가모형 검증</h2>"]
    P = D.get("perf")
    if D.get("plan"):
        h.append("<div class='cap'>종목 평가 기준 (국내 복합안2)</div><table class='t kv'><tbody>"
                 "<tr><th>가격 축 (50%)</th><td>52주 고점 근접도 + 모멘텀 경로 연속성(F06: 12-1개월 구간 상승일−하락일 비율)</td></tr>"
                 "<tr><th>재무 건전성 및 현금창출력 축 (50%)</th><td>영업현금흐름/EV(F17) + F-스코어 8점 점검(F19). 금융업은 재무 축 값 없음</td></tr>"
                 "<tr><th>실적 가산 (20%)</th><td>EPS 서프라이즈(F18). 실적 발표 후 20거래일, 해당 값이 50종목 이상인 날만</td></tr>"
                 f"<tr><th>제외</th><td>야간 수익률 상위 10%({D.get('n_excluded', 0)}종목), 20일 평균 거래대금 10억원 미만·종가 1,000원 미만</td></tr>"
                 "<tr><th>점수</th><td>유동성 통과 종목 내 상대순위 평균을 0~100으로 표시(절대 평가 아님)</td></tr></tbody></table>")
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
                 "초과수익 달성률 = 비교 대상을 이긴 회차 비율. 점수 구성은 과거 성적을 보고 정한 고정 방식이라 실제 성과는 이보다 낮을 수 있습니다.</p>")
    if oos and oos.get("rows"):
        h.append("<div class='cap'>표본외 검증 결과 (2019년 이후 구간, 익일 종가 체결, 비용 0.3%)</div>")
        body = "".join(f"<tr><td class='lbl'>{esc(r[0])}</td><td class='num'>{esc(r[1])}</td><td class='num'>{esc(r[2])}</td><td class='lbl'>{esc(r[3])}</td></tr>" for r in oos["rows"])
        h.append("<table class='t keep'><thead><tr><th>점검</th><th>측정값</th><th>기준</th><th>결과</th></tr></thead><tbody>" + body + "</tbody></table>")
        lim = oos.get("limits", [])[:4]
        notes = ([oos["note"]] if oos.get("note") else []) + lim
        if notes:
            h.append("<ul class='lim'>" + "".join(f"<li>{esc(n)}</li>" for n in notes) + "</ul>")
        h.append("<p class='note'>출처: 표본외 검증 결과 문서(12_퀀트/표본외검증_KR). 평가모형 상세·단일 기준별 과거 성적은 별도 문서에 보존합니다.</p>")
    else:
        h.append("<p class='note'>표본외 검증 결과 파일을 읽지 못해 이번 보고서에는 싣지 않았습니다.</p>")
    return "".join(h)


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
.t td { padding: 1.35pt 3.5pt; border-bottom: 0.5pt solid #d5d9e0; }
.t tbody tr:nth-child(even) td { background: #f7f9fc; }
.t tr { page-break-inside: avoid; } .t thead { display: table-header-group; }
td.num { text-align: right; white-space: nowrap; } td.lbl { text-align: left; } td.sc { font-weight: 700; }
.cd { font-size: 6.8pt; color: #888; margin-left: 3pt; }
.up { color: #c62828; } .dn { color: #1e5bc6; } .eq { color: #555; } .na { color: #999; }
.kv th { background: #f1f3f7; color: #333; text-align: left; font-weight: 600; width: 27%; padding: 2.2pt 5pt; border: 0; border-bottom: 0.5pt solid #d5d9e0; }
.kv td { text-align: left; padding: 2.2pt 5pt; border-bottom: 0.5pt solid #d5d9e0; } .kv tbody tr:nth-child(even) td { background: none; }
.note { font-size: 7.4pt; color: #555; margin: 1.5pt 0 3pt; line-height: 1.35; } .note.b { color: #333; font-size: 8pt; }
.warn { font-size: 8.2pt; margin: 5pt 0; padding: 3.5pt 6pt; border: 1pt solid #b58105; background: #fff8e6; color: #5c4200; }
.lead { font-size: 9.5pt; margin: 2pt 0 3pt; } .fl { color: #b26a00; font-weight: 700; }
.half { width: 49%; display: inline-block; vertical-align: top; margin-right: 1%; } .clear { clear: both; }
.lim { font-size: 7.8pt; color: #444; margin: 3pt 0 3pt 12pt; padding: 0; } .lim li { margin: 1pt 0; }
.keep { page-break-inside: avoid; }
"""


def build_html(day, D, summary_text="", oos_text=""):
    sm = parse_summary(summary_text) if summary_text else {"date": "", "idx": [], "facts": {}, "flow_f": [], "flow_i": [], "head": "", "sectors": []}
    oos = parse_oos(oos_text)
    parts = [head_block(day, D, sm), sec_market(sm), sec_picks(D), sec_changes(D), sec_track(D), sec_model(D, oos),
             "<p class='note' style='margin-top:10pt'>본 보고서는 모의 관찰 기록이며 주문을 내지 않습니다. 투자 판단과 책임은 사용자에게 있습니다. 시세 자료는 본인 투자 목적 전용입니다.</p>"]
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
