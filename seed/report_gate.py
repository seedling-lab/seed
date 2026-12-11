"""보고서 수치 검증 게이트(작업 브랜치, REPORT_FIX=1 일 때만 보고서에 반영).

최신 수치 JSON 이 잘못됐을 때 정상 보고서처럼 보내지 않도록, 발송 전에 형식·범위·날짜·합계를 점검한다.
반환: (치명 오류 목록, 경고 목록). 치명 오류가 있으면 보고서는 수치 부분 대신 '검증 실패 사유'를 싣는다.
종목·가격 값은 사유 문구에 넣지 않는다(개수·항목 이름만).
"""
import datetime as _dt
import re

NUM = re.compile(r"^[+−-]?\d[\d,]*(\.\d+)?%?p?$")


def _f(x):
    try:
        return float(str(x).replace(",", "").replace("−", "-").rstrip("%p").rstrip("%"))
    except (TypeError, ValueError):
        return None


def check(D, day=None, max_lag_days=5, picks_n=20):
    bad, warn = [], []
    if not isinstance(D, dict) or not D:
        return ["수치 파일이 없거나 비어 있음"], warn
    asof = str(D.get("asof") or "")
    try:
        a = _dt.date.fromisoformat(asof)
    except ValueError:
        return [f"기준일 형식 오류({asof or '없음'})"], warn
    if day:
        try:
            d = _dt.date.fromisoformat(day)
            lag = (d - a).days
            if lag < 0:
                bad.append(f"수치 기준일이 보고서 날짜보다 뒤({asof} > {day})")
            elif lag > max_lag_days:
                bad.append(f"수치 기준일이 {lag}일 묵음({asof}) — 수치 갱신 실패 의심")
        except ValueError:
            warn.append("보고서 날짜 형식 오류")
    if a.weekday() >= 5:
        bad.append(f"수치 기준일이 주말({asof})")
    nu, ns, ne = D.get("n_universe"), D.get("n_scored"), D.get("n_excluded")
    if not isinstance(nu, int) or nu < 300:
        bad.append(f"유동성 통과 종목 수 비정상({nu})")
    elif not isinstance(ns, int) or not (0.5 * nu <= ns <= nu):
        bad.append(f"점수 산출 종목 수 비정상({ns}/{nu})")
    if isinstance(ne, int) and isinstance(nu, int) and not (0 <= ne <= 0.2 * nu):
        warn.append(f"야간 수익률 제외 수 범위 밖({ne})")
    P = D.get("picks") or []
    if D.get("plan") and len(P) != picks_n:
        bad.append(f"상위 종목 수 {len(P)}개(기대 {picks_n})")
    ranks = [p.get("rank") for p in P]
    if ranks != list(range(1, len(P) + 1)):
        bad.append("순위 번호가 1부터 연속이 아님")
    codes = [str(p.get("code") or "") for p in P]
    if len(set(codes)) != len(codes):
        bad.append("상위 종목 코드 중복")
    if any(not re.match(r"^[0-9A-Z]{6}$", c) for c in codes):
        bad.append("종목 코드 형식 오류(6자리 아님)")
    sc = [_f(p.get("score")) for p in P]
    if any(s is None or not (0 <= s <= 100) for s in sc):
        bad.append("점수가 0~100 범위 밖이거나 비어 있음")
    elif any(sc[i] + 0.05 < sc[i + 1] for i in range(len(sc) - 1)):
        bad.append("점수가 순위 순서와 맞지 않음(내림차순 아님)")
    for p in P:
        for k in ("ax1", "ax2", "bonus"):
            v = p.get(k)
            if v is not None and not (0 <= float(v) <= 100):
                bad.append(f"{k} 값 범위 밖")
                break
        if p.get("ax1") is None and p.get("ax2") is None:
            bad.append("가격·재무 항목이 모두 없는 종목이 순위에 있음")
            break
        cells = p.get("cells") or []
        if cells and any(c not in ("—", "") and not NUM.match(str(c)) for c in cells):
            warn.append("표 칸에 숫자 형식이 아닌 값")
            break
    for t in D.get("track") or []:
        if not isinstance(t.get("days"), int) or t["days"] <= 0:
            bad.append("관찰 성과 경과일 비정상")
            break
        m, al, df = _f(t.get("mine")), _f(t.get("all")), _f(t.get("diff"))
        if None not in (m, al, df) and abs((m - al) - df) > 0.15:
            bad.append(f"관찰 성과 초과수익 계산 불일치({t.get('date')})")
            break
    for t in D.get("track2") or []:
        if t.get("trd_n", 0) + t.get("trd_miss", 0) not in (0, t.get("n")):
            warn.append(f"매매 가능 성과 종목 수 불일치({t.get('date')})")
            break
    return bad, warn
