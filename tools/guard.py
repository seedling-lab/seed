"""놓친 일 챙기기 — GitHub 예약(schedule)이 늦거나 빠져도 그날 할 일이 되게 한다.

guard.yml 이 하루 여러 번 이 판단을 돌리고, 빠진 일만 workflow_dispatch(손 실행과 같은 방식, 잘 안 빠짐)로 다시 건다.
이미 한 일·하는 중인 일은 다시 걸지 않는다. 같은 일이 그날 두 번 '실패'면 더 걸지 않는다(메일로 이미 알림).

입력(워크플로가 드라이브·GitHub 에서 받아 둠)
  --journal   드라이브 00_안내/수집일지.csv
  --today     오늘 보고서 폴더 파일 목록(rclone lsf 결과, 줄마다 하나)
  --tomorrow  내일 보고서 폴더 파일 목록
  --active    지금 대기·실행 중인 워크플로 파일 이름들(쉼표)
출력: 표준출력에 한 줄씩 "워크플로 키=값 ..." (워크플로가 gh workflow run 으로 실행)
실행: python3 tools/guard.py --journal j.csv --today t.txt --tomorrow n.txt --active daily.yml,report.yml [--now 2026-11-30T21:50]
"""
import argparse
import csv
import os
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
DONE = ("정상", "휴장", "경고", "진행중", "완료")
KR_CLOSE = 15 * 60 + 40  # 이 시각 전 국내 수집 기록은 장중 값이라 끝난 것으로 안 침


def kind_of(d):
    wd = d.weekday()
    return None if wd == 6 else ("주간" if wd == 5 else "매일")


def hm(t):
    return t.hour * 60 + t.minute


def journal_rows(path):
    if not path or not os.path.exists(path) or not os.path.getsize(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _row_min(r):
    try:
        return int((r.get("시각") or "")[11:13]) * 60 + int((r.get("시각") or "")[14:16])
    except ValueError:
        return 0


def attempts(rows, job, market, day, after=0):
    """그날(한국 날짜) 그 작업 기록 → (끝난 적 있나, 실패 횟수). after = 이 시각(분) 이전에 남은 '끝남' 기록은 안 침
    (12-01: 국내 수집이 장중 10:12 에 돌아 '정상'이 남았는데, 그게 밤 수집을 끝난 것으로 보이게 함)"""
    rs = [r for r in rows if r.get("작업") == job and r.get("시장", "") == market and (r.get("시각") or "")[:10] == day]
    done = any((r.get("결과") or "").startswith(DONE) and _row_min(r) >= after for r in rs)
    return done, sum((r.get("결과") or "").startswith("실패") for r in rs)


def prepped(files):
    """준비가 됐나 — 2026-12-02 부터 daily 가 날짜 폴더에 요약_국내·요약_미국 문서를 먼저 넣으므로, 폴더가 비었는지가 아니라 준비 문서로 본다"""
    return any(f.startswith(("가람_보고서", "벼리_분석", "가람_분석", "합본", "발송완료")) for f in files)


def lines(path):
    if not path or not os.path.exists(path):
        return []
    return [x.strip() for x in open(path, encoding="utf-8") if x.strip()]


def decide(now, rows, today_files, tomorrow_files, active):
    """할 일 목록 [(워크플로, {입력})]"""
    out = []
    d = now.date()
    day = d.isoformat()
    t = hm(now)
    wd = d.weekday()  # 0=월

    # 1) 국내 매일 수집: 평일 20:45 이후 ~ 23:59 (12-07 정규 시작 20:10 → 35분 여유. 저녁 덩어리 20:00~22:30 안에서 끝나게) (자정 넘으면 daily.py 가 날짜를 다음 날로 봐서 휴장 처리하므로 그 전에만)
    if wd <= 4 and t >= 20 * 60 + 45 and "daily.yml" not in active:
        done, fails = attempts(rows, "매일", "KR", day, KR_CLOSE)
        if not done and fails < 2:
            out.append(("daily.yml", {"market": "KR", "limit": "0"}))

    # 1-2) 국내 분봉(12-07): 21:30 예약이 빠지면 그날 분봉이 영영 없다(국내 분봉 API 는 그날 하루치만 줌). 저녁 덩어리(20:00~22:30) 안에서
    #      끝나도록 22:15 까지만 다시 걸고, 국내 매일 수집이 끝난 뒤에만(상태 파일이 그날 것이어야 함). 같은 날 실패 두 번이면 더 안 건다.
    if wd <= 4 and 21 * 60 + 30 <= t <= 22 * 60 + 15 and not {"daily.yml", "minutes-kr.yml"} & set(active):
        if attempts(rows, "매일", "KR", day, KR_CLOSE)[0]:
            done, fails = attempts(rows, "분봉", "KR", day, KR_CLOSE)
            if not done and fails < 2:
                out.append(("minutes-kr.yml", {}))

    # 2) 미국 매일 수집: 화~토(뉴욕 월~금 장 다음 날) 06:30 ~ 13:30 (뉴욕 날짜가 바뀌기 전). 12-01: 06:45→06:30(06:58 에야 구조돼 요약이 07:37 에 나옴)
    if 1 <= wd <= 5 and 6 * 60 + 30 <= t <= 13 * 60 + 30 and "daily.yml" not in active:
        done, fails = attempts(rows, "매일", "US", day)
        if not done and fails < 2:
            out.append(("daily.yml", {"market": "US", "limit": "0"}))

    # 2-2) 미국 분봉(12-08): 06:25 예약이 빠지면 미국 매일이 끝난 뒤(07:38 쯤) 아침 덩어리(08:00 전)에 한 번 더 건다.
    #      미국 분봉은 약 1년치를 다시 받을 수 있어 못 건 날이 있어도 자료는 안 사라지지만, 구간 밖(08시 이후)엔 안 건다.
    #      짧게(budget 10분) 돌려 시간이 모자라면 열쇠를 저장하고 다음 실행이 잇는다.
    if 1 <= wd <= 5 and 6 * 60 + 30 <= t <= 7 * 60 + 55 and not {"daily.yml", "minutes.yml"} & set(active):
        if attempts(rows, "매일", "US", day)[0]:
            done, fails = attempts(rows, "분봉", "US", day)
            if not done and fails < 2:
                out.append(("minutes.yml", {"budget": "10"}))

    kr_pending = any(w == "daily.yml" and i.get("market") == "KR" for w, i in out)
    rep_busy = "report.yml" in active

    # 3) 내일 보고서 준비: 23:30 이후, 내일이 보고서 날이고 내일 폴더가 비었으면.
    #    평일 밤이면 국내 수집이 끝난 뒤에만(안 그러면 새 요약이 없다고 휴장 처리됨)
    tm = d + timedelta(days=1)
    if t >= 23 * 60 + 30 and kind_of(tm) and not prepped(tomorrow_files) and not rep_busy:
        kr_ok = wd > 4 or (attempts(rows, "매일", "KR", day, KR_CLOSE)[0] and "daily.yml" not in active and not kr_pending)
        if kr_ok:
            out.append(("report.yml", {"mode": "prep", "date": tm.isoformat()}))

    # 4) 오늘 보고서: 새벽까지 준비가 안 됐으면 준비, 합본·발송이 시각을 넘겨 안 됐으면 다시
    k = kind_of(d)
    if k and not rep_busy:
        # 2026-12-02: 합본 평일 07:40(가람 보고서 08:00 전), 토 08:06(08:30 전). 깨우기 07:50·08:15 에 구조되게 +8분
        merge_at, send_at = (8 * 60 + 6, 8 * 60 + 59) if k == "주간" else (7 * 60 + 40, 8 * 60 + 24)
        if not prepped(today_files) and t < 7 * 60:
            out.append(("report.yml", {"mode": "prep", "date": day}))
        elif prepped(today_files) and t < 12 * 60:
            names = " ".join(today_files)
            if t >= merge_at + 8 and "합본" not in names and "발송완료" not in names:
                out.append(("report.yml", {"mode": "merge", "date": day}))
            # 발송 기록: 폴더의 발송완료 또는 수집일지의 오늘 발송 줄(메일은 갔는데 뒤처리에서 멈춘 경우도 다시 보내지 않게)
            sent_log = any((r.get("시각") or "")[:10] == day and r.get("작업") in ("보고서발송", "매일보고서", "주간보고서")
                           for r in rows)
            if t >= send_at + 15 and "발송완료" not in names and not sent_log:
                out.append(("report.yml", {"mode": "send", "date": day}))
        # 12-06: 수치만 보고 체제에선 날짜 폴더에 준비 문서가 없어 위 길로는 발송을 못 챙긴다(12-05 토: 예약이 6시간 늦게 돌았는데
        # guard 가 두 번 보고도 지나침). 폴더가 아니라 수집일지로 '오늘 보냈나'를 본다.
        elif t < 12 * 60 and t >= send_at + 15 and not any(w == "report.yml" for w, _ in out):
            if send_rescue_needed(rows, day, today_files, wd, "daily.yml" in active):
                out.append(("report.yml", {"mode": "send", "date": day}))
    return out


def send_rescue_needed(rows, day, today_files, wd, daily_busy):
    """오늘 보고서를 아직 안 보냈고, 다시 걸어도 되는 상태인가"""
    if "발송완료" in " ".join(today_files):
        return False
    mine = [r for r in rows if (r.get("시각") or "")[:10] == day]
    # 이미 보냈음(정상)
    if any(r.get("작업") in ("매일보고서", "주간보고서") and (r.get("결과") or "").startswith("정상") for r in mine):
        return False
    # 07시 전 예약 실행이 남긴 '건너뜀' 줄은 시도로 안 침. 나머지 발송 줄: 실패는 두 번까지, 그 밖(이미 보냄·휴장 건너뜀)은 더 걸지 않음
    tries = [r for r in mine if r.get("작업") == "보고서발송" and "07시 전" not in (r.get("내용") or "")]
    if any(not (r.get("결과") or "").startswith("실패") for r in tries):
        return False
    if sum((r.get("결과") or "").startswith("실패") for r in tries) >= 2:
        return False
    # 화~토는 미국 수집이 끝난 뒤에만(안 끝났으면 수집 구조가 먼저 걸림)
    if 1 <= wd <= 5:
        if daily_busy or not attempts(rows, "매일", "US", day)[0]:
            return False
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal")
    ap.add_argument("--today")
    ap.add_argument("--tomorrow")
    ap.add_argument("--active", default="")
    ap.add_argument("--now", default="")
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now).replace(tzinfo=KST) if a.now else datetime.now(KST)
    active = {x.strip() for x in a.active.split(",") if x.strip()}
    todo = decide(now, journal_rows(a.journal), lines(a.today), lines(a.tomorrow), active)
    for wf, inp in todo:
        print(wf + " " + " ".join(f"{k}={v}" for k, v in inp.items()))
    if not todo:
        print("# 놓친 일 없음", file=__import__("sys").stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
