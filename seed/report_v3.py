"""보고서 v3: 투자를 고려할 종목만 근거와 함께 선별해 한 쪽으로 보여 준다.

입력은 최신_국내_수치.json 의 picks(점수 상위 종목) 한 가지뿐이며 계산 모형은 바꾸지 않는다.
칸 순서(cells): 종가, 5일, 20일, 12-1개월 모멘텀, 52주 고점 대비, 외국인 20일, 기관 20일.
"""
import html


def pct(s):
    """'+5.8%'·'−0.5%'(유니코드 마이너스) → 5.8·-0.5. 산출 불가('—')는 None."""
    s = (s or "").replace("−", "-").replace("%", "").replace("+", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def evaluate(p):
    """종목 하나의 유리·불리 근거와 매수 검토 조건 상태를 만든다."""
    c = p["cells"]
    d5, d20, mom, hi, frg, ins = (pct(c[i]) for i in range(1, 7))
    a1, a2, bn = p.get("ax1"), p.get("ax2"), p.get("bonus")
    pro, con = [], []
    if a1 is not None and a2 is not None and min(a1, a2) >= 80:
        pro.append(f"가격 {a1}점·재무 {a2}점으로 두 항목 모두 상위")
    elif (a1 or a2 or 0) >= 85 and (a1 is None or a2 is None):
        pro.append(f"{'가격' if a1 is not None else '재무'} 항목 {a1 or a2}점으로 상위")
    if bn is not None:
        pro.append(f"실적 가산 대상(실적 백분위 {bn})")
    if hi is not None and hi >= -15:
        pro.append(f"52주 고점 대비 {hi:+.1f}%로 고점 근처")
    if frg is not None and ins is not None and frg > 0 and ins > 0:
        pro.append(f"외국인({frg:+.1f}%)·기관({ins:+.1f}%) 20일 동반 순매수")
    if d20 is not None and d5 is not None and d20 > 0 and d5 > 0:
        pro.append(f"5일 {d5:+.1f}%·20일 {d20:+.1f}% 동반 상승")
    if "prev" in p and p["prev"]["rank"] > p["rank"]:
        pro.append(f"순위 {p['prev']['rank']}위→{p['rank']}위로 상승")
    if hi is not None and hi <= -30:
        con.append(f"52주 고점 대비 {hi:+.1f}%로 낙폭 큼")
    if frg is not None and ins is not None and frg < 0 and ins < 0:
        con.append("외국인·기관 20일 동반 순매도")
    if d20 is not None and d20 <= -5:
        con.append(f"20일 {d20:+.1f}% 하락")
    # 매수 검토 조건: 지금 상태에서 아직 안 맞는 것을 구체적으로 적는다.
    need = []
    if not (frg is not None and ins is not None and frg > 0 and ins > 0):
        need.append("외국인·기관 20일 순매수가 모두 +로 전환")
    if hi is not None and hi < -15:
        need.append("52주 고점 대비 −15% 이내로 접근")
    if d5 is not None and d5 <= 0:
        need.append("5일 등락률이 +로 전환")
    return {"pro": pro, "con": con, "need": need, "hi": hi, "d5": d5, "d20": d20}


def select(picks, n_max=5, min_days=250):
    """근거가 충분하고 불리한 근거가 적은 종목만 남긴다. 억지로 채우지 않는다."""
    out = []
    for p in picks:
        if p.get("days", 0) < min_days:      # 가격 기록이 짧은 신규 상장은 비교 불가
            continue
        e = evaluate(p)
        net = len(e["pro"]) - 2 * len(e["con"])
        if len(e["pro"]) >= 3 and not e["con"]:
            out.append((net, -p["rank"], p, e))
    out.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [(p, e) for _, _, p, e in out[:n_max]]



# ── 진입가·목표가·손절가: 종목별 변동성(최근 20일 일간 등락률 표준편차) 기준
STOP_K, TARGET_K = 4.0, 6.0        # 일간 변동성의 배수(손절 4배, 목표 6배 = 보상 1.5배)
STOP_MIN, STOP_MAX = 5.0, 12.0     # 손절 폭 범위(%) — 너무 좁거나 넓지 않게


def levels(p, entry=None):
    """진입가는 기본이 현재 종가. 손절·목표 폭은 일간 변동성에 비례하고 20거래일 보유를 전제로 한다."""
    px, vol = p.get("px"), p.get("vol20")
    if px is None or vol is None or vol <= 0:
        return None
    entry = float(entry if entry else px)
    stop_pct = min(max(vol * STOP_K, STOP_MIN), STOP_MAX)
    target_pct = stop_pct * TARGET_K / STOP_K
    return {"entry": entry, "stop": entry * (1 - stop_pct / 100), "target": entry * (1 + target_pct / 100),
            "stop_pct": stop_pct, "target_pct": target_pct, "vol": vol}


def price_conditions(p, e):
    """매수 검토 조건 중 가격으로 바꿀 수 있는 것(52주 고점 −15% 이내)을 가격으로 적는다."""
    out = []
    if p.get("hi52_px") and e["hi"] is not None and e["hi"] < -15:
        out.append(f"종가 {p['hi52_px'] * 0.85:,.0f}원 이상(52주 고점 −15% 이내)")
    return out


# ── 선별 기록: 날짜·종목 코드만 CSV 로 쌓아 연속 선별 일수를 센다(시세 없음)
LOG_COLS = ["date", "code", "name", "rank"]


def read_log(path):
    import csv, os
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def append_log(path, day, sel):
    """같은 날짜 기록은 새로 덮어쓴다(재실행해도 중복 없음)."""
    import csv
    rows = [r for r in read_log(path) if r["date"] != day]
    rows += [{"date": day, "code": p["code"], "name": p["name"], "rank": p["rank"]} for p, _ in sel]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLS)
        w.writeheader()
        w.writerows(rows)


def streaks(log, day, codes):
    """오늘(day) 포함 연속으로 선별된 일수. 기록에 없던 종목은 1(오늘 신규)."""
    dates = sorted({r["date"] for r in log if r["date"] < day})
    by_date = {d: {r["code"] for r in log if r["date"] == d} for d in dates}
    out = {}
    for c in codes:
        n = 1
        for d in reversed(dates):
            if c in by_date[d]:
                n += 1
            else:
                break
        out[c] = n
    return out


def dropped(log, day, today_codes, all_picks):
    """어제 선별됐다가 오늘 빠진 종목과 이유, 그때까지 연속 선별 일수."""
    dates = sorted({r["date"] for r in log if r["date"] < day})
    if not dates:
        return []
    by_date = {d: {r["code"] for r in log if r["date"] == d} for d in dates}
    by_code = {p["code"]: p for p in all_picks}
    out = []
    for r in (x for x in log if x["date"] == dates[-1]):
        c = r["code"]
        if c in today_codes:
            continue
        p = by_code.get(c)
        if p is None:
            why = "점수 상위 20위 밖으로 밀림"
        else:
            e = evaluate(p)
            if p.get("days", 0) < 250:
                why = "가격 기록이 짧아 비교에서 제외"
            elif e["con"]:
                why = " · ".join(e["con"])
            else:
                why = "유리한 근거가 3개 미만으로 줄어듦"
        n = 0
        for d in reversed(dates):
            if c not in by_date[d]:
                break
            n += 1
        out.append({"name": r["name"], "code": c, "days": n, "why": why})
    return out


def narrative(p, e, mkt_chg=None):
    """종목 한 개를 사람이 읽는 문단으로 쓴다. 계산된 값만 사용한다."""
    from seed.report_v2 import josa
    c = p["cells"]
    d5, d20, mom, hi, frg, ins = (pct(c[i]) for i in range(1, 7))
    a1, a2, bn = p.get("ax1"), p.get("ax2"), p.get("bonus")
    nm = p["name"]
    t = [f"{nm}{josa(nm, '은', '는')} 점수 {p['score']}점으로 {p['rank']}위입니다."]
    if a1 is not None and a2 is not None:
        t.append(f"가격 항목 {a1}점, 재무 항목 {a2}점으로 한쪽에 치우치지 않고 두 항목이 함께 높습니다.")
    elif a1 is not None:
        t.append(f"가격 항목이 {a1}점으로 높습니다. 재무 항목은 산출되지 않아 점수는 가격 한 축의 상대순위입니다.")
    elif a2 is not None:
        t.append(f"재무 항목이 {a2}점으로 높습니다. 가격 항목은 산출되지 않아 점수는 재무 한 축의 상대순위입니다.")
    if bn is not None:
        t.append(f"최근 실적 공시로 실적 가산이 붙어 있습니다(실적 백분위 {bn}).")
    if hi is not None and mom is not None and d20 is not None:
        t.append(f"1년 최고가 대비 {hi:+.1f}%로 {'고점에 가깝고' if hi >= -10 else '고점에서 다소 떨어져 있고'}, "
                 f"12-1개월 등락률 {mom:+.1f}%, 최근 20일 {d20:+.1f}%입니다.")
    if frg is not None and ins is not None:
        if frg > 0 and ins > 0:
            t.append(f"외국인이 20일간 거래대금의 {frg:.1f}%, 기관이 {ins:.1f}%를 순매수해 두 주체가 함께 사고 있습니다.")
        elif frg > 0 or ins > 0:
            b, sd = ("외국인", ins) if frg > 0 else ("기관", frg)
            bv = frg if frg > 0 else ins
            o = "기관" if frg > 0 else "외국인"
            t.append(f"{b}이 20일간 거래대금의 {bv:.1f}%를 순매수했고 {o}은 {sd:+.1f}%입니다.")
    if mkt_chg is not None and mkt_chg <= -2 and d5 is not None:
        t.append(f"코스피가 이날 {mkt_chg:+.2f}% 하락했지만 이 종목의 5일 등락률은 {d5:+.1f}%입니다.")
    return " ".join(t)


def market_block(sm, esc):
    from seed.report_v2 import digest
    h = ["<h2 class='m'>오늘 시장</h2>"]
    dg = digest(sm)
    if dg:
        h.append(f"<p>{esc(dg)}</p>")
    f = sm.get("facts", {})
    rows = [(k, f[k]) for k in ("시장 폭", "거래 쏠림", "수급 1위", "업종") if k in f]
    if rows:
        h.append("<table class='kv'>" + "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in rows) + "</table>")
    return "".join(h)


def basis(p):
    """점수가 어느 축으로 나온 값인지. 한 축만 있으면 그 축의 상대순위(0~100)라서 종합 점수와 같은 잣대가 아니다."""
    a1, a2 = p.get("ax1"), p.get("ax2")
    if a1 is not None and a2 is not None:
        return "가격·재무 종합"
    if a1 is not None:
        return "가격 단일"
    if a2 is not None:
        return "재무 단일"
    return ""


def render(D, sel, sm=None, extra=None, streak=None, drop=None):
    """한 쪽 HTML. sm 은 report_v2.parse_summary 결과, extra 는 {코드: {'sector':..,'product':..}}."""
    extra = extra or {}
    esc = html.escape
    mkt_chg = None
    if sm:
        for r in sm.get("idx", []):
            if r and r[0] == "코스피" and len(r) >= 3:
                mkt_chg = pct(r[2].replace("-", "−") if r[2][:1] == "-" else r[2])
    h = ["<h1>오늘의 관찰 보고</h1>", f"<p class='d'>기준일 {esc(str(D.get('asof', '')))}</p>"]
    if sm:
        h.append(market_block(sm, esc))
    h.append(f"<h2 class='m'>투자를 고려할 종목 {len(sel)}개</h2>")
    if not sel:
        h.append("<p>오늘은 투자를 고려할 종목이 없습니다.</p>")
    for k, (p, e) in enumerate(sel, 1):
        c = p["cells"]
        x = extra.get(p["code"], {})
        sub = " · ".join(v for v in (x.get("sector"), x.get("product")) if v)
        n_st = (streak or {}).get(p["code"])
        tag = "" if n_st is None else (f" · {n_st}일째 선별" if n_st > 1 else " · 오늘 신규")
        h.append(f"<div class='s'><h2>{k}. {esc(p['name'])} <span>{esc(p['code'])} · 점수 {p['rank']}위 ({basis(p) or '평가축 없음'}){tag}</span></h2>")
        if sub:
            h.append(f"<p class='sub'>{esc(sub)}</p>")
        h.append("<table class='st'><tr><th>종가</th><th>5일</th><th>20일</th><th>12-1개월</th><th>고점 대비</th><th>외국인 20일</th><th>기관 20일</th><th>점수</th></tr><tr>"
                 + "".join(f"<td>{esc(v)}</td>" for v in c[:7]) + f"<td><b>{esc(p['score'])}</b></td></tr></table>")
        h.append(f"<p>{esc(narrative(p, e, mkt_chg))}</p>")
        if "prev" in p:
            pr = p["prev"]
            mv = pr["rank"] - p["rank"]
            how = f"{mv}계단 올랐습니다" if mv > 0 else (f"{-mv}계단 내렸습니다" if mv < 0 else "순위는 그대로입니다")
            h.append(f"<p><b>어제와 달라진 점</b> 어제 {pr['rank']}위({pr['score']:.0f}점)에서 오늘 {p['rank']}위({esc(p['score'])}점)로 {how}.</p>")
        else:
            h.append("<p><b>어제와 달라진 점</b> 오늘 처음 상위 20위 안에 들어왔습니다.</p>")
        if e["need"]:
            conds = [t for t in e["need"] if "고점" not in t] + price_conditions(p, e) + [t for t in e["need"] if "고점" in t and not price_conditions(p, e)]
            h.append("<p><b>매수 검토 조건</b> " + " · ".join(esc(t) for t in conds) + ". 이 조건이 맞으면 검토합니다.</p>")
        else:
            h.append("<p class='ok'><b>매수 검토 조건</b> 위 항목(수급 동반 순매수, 고점 근접, 5일 상승)을 모두 충족해 지금 검토할 수 있습니다.</p>")
        lv = levels(p)
        if lv:
            h.append(f"<table class='st'><tr><th>진입가</th><th>목표가</th><th>손절가</th><th>일간 변동성</th></tr><tr>"
                     f"<td>{lv['entry']:,.0f}원</td><td>{lv['target']:,.0f}원 (+{lv['target_pct']:.1f}%)</td>"
                     f"<td>{lv['stop']:,.0f}원 (−{lv['stop_pct']:.1f}%)</td><td>{lv['vol']:.2f}%</td></tr></table>")
        h.append("</div>")
    if drop:
        h.append("<h2 class='m'>선별 해제</h2><table class='kv'>" + "".join(
            f"<tr><th>{esc(d['name'])}</th><td>{d['days']}일 연속 선별 후 해제 · {esc(d['why'])}</td></tr>" for d in drop) + "</table>")
    css = ("body{font-family:'Noto Sans CJK KR','Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:780px;margin:24px auto;color:#222}"
           "h1{font-size:22px;margin:0}.d{color:#777;margin:2px 0 14px}h2.m{font-size:17px;border-bottom:2px solid #333;padding-bottom:3px;margin:22px 0 8px}"
           ".s{border-top:1px solid #bbb;padding:10px 0 4px}h2{font-size:16px;margin:0 0 4px}h2 span{font-size:12px;color:#666;font-weight:400}"
           ".sub{margin:0 0 6px;color:#444}p{font-size:14px;line-height:1.65;margin:5px 0}.ok{color:#0a6b2d}"
           "table{border-collapse:collapse;width:100%;margin:6px 0}.st th,.st td{font-size:12px;border:1px solid #ddd;padding:3px 5px;text-align:center}"
           ".st th{background:#f3f3f3;font-weight:600}.kv th{text-align:left;width:90px;font-size:13px;padding:3px 6px;background:#f3f3f3;border:1px solid #ddd}"
           ".kv td{font-size:13px;padding:3px 6px;border:1px solid #ddd}")
    return f"<!doctype html><meta charset='utf-8'><style>{css}</style>" + "".join(h)
