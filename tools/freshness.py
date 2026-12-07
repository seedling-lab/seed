"""저장 확인 (12-06) — 작업이 '정상'으로 끝나도 드라이브 자료가 실제로 늘었는지 본다.

매일 수집 끝(수집일지 쓰기 바로 앞)에 돈다. 문제가 있으면 SUMMARY.json 의 결과를 '경고'로 바꾸고
내용에 '저장 확인: …' 을 붙인다 → 수집일지 단계가 실패로 끝나 메일이 간다.

본다(시장 M, 거래일 D):
  ① 그날 상태 파일이 드라이브에 있고 비어 있지 않다
  ② 12_퀀트/최신_{국내|미국}_수치.md 제목의 '자료 날짜'가 D 다 (= 패널이 D 까지 이어졌다)
  ③ (국내) 투자자·프로그램 매일 파일이 있고, 거래일 행이 있는 종목이 충분하다
  ④ (국내) 재무 폴더의 가장 새 파일이 130일보다 오래되지 않았다 (분기 갱신이 빠졌나)

사용: python3 tools/freshness.py 시장 거래일 [--remote seed:seed자료]
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
FIN_MAX_DAYS = 130
FLOW_MIN_RATIO = 0.8


def judge(market, d, facts, today=None):
    """facts: state_size, md_head, flow_count('n/total' 또는 ''), flow_size, fin_newest(ISO 또는 '')
    돌려줌: 문제 목록(빈 목록 = 정상)"""
    bad = []
    if not facts.get("state_size"):
        bad.append("그날 상태 파일 없음")
    m = re.search(r"자료 (\d{4}-\d{2}-\d{2})", facts.get("md_head") or "")
    if not m:
        bad.append("최신 수치 파일 없음")
    elif m.group(1) != d:
        bad.append(f"최신 수치가 {m.group(1)} 자료(패널이 {d} 까지 안 이어짐)")
    if market == "KR":
        if not facts.get("flow_size"):
            bad.append("투자자·프로그램 매일 파일 없음")
        else:
            n, _, tot = (facts.get("flow_count") or "0/0").partition("/")
            if int(tot or 0) and int(n or 0) < FLOW_MIN_RATIO * int(tot):
                bad.append(f"투자자·프로그램 거래일 행 {n}/{tot}종목")
        fin = facts.get("fin_newest") or ""
        if not fin:
            bad.append("재무 파일 날짜 모름")
        else:
            today = today or datetime.now(KST).date()
            age = (today - datetime.fromisoformat(fin[:10]).date()).days
            if age > FIN_MAX_DAYS:
                bad.append(f"재무가 {age}일째 안 바뀜(분기 갱신 확인)")
    return bad


def apply(summary, bad):
    if not bad:
        return summary
    s = dict(summary)
    if not str(s.get("결과", "")).startswith("실패"):
        s["결과"] = "경고"
    s["내용"] = (str(s.get("내용", "")) + " · 저장 확인: " + ", ".join(bad)).strip(" ·")
    return s


def _run(args):
    r = subprocess.run(args, capture_output=True)   # 바이트로 받아 직접 풀기: rclone cat --count 는 글자 중간에서 끊길 수 있다
    return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else ""


def _size(remote, path):
    out = _run(["rclone", "lsjson", f"{remote}/{path}"])
    try:
        js = json.loads(out or "[]")
    except ValueError:
        return 0
    return js[0].get("Size", 0) if js else 0


def gather(market, d, remote):
    k = "국내" if market == "KR" else "미국"
    y = d[:4]
    f = {"state_size": _size(remote, f"01_그날상태/{market}/{y}/{d}_{k}_상태.csv"),
         "md_head": _run(["rclone", "cat", f"{remote}/12_퀀트/최신_{k}_수치.md", "--count", "200"])}
    if market == "KR":
        f["flow_size"] = _size(remote, f"03_투자자·프로그램/KR_매일/{y}/{d}_투자자·프로그램.csv")
        f["flow_count"] = open("FLOW_COUNT").read().strip() if os.path.exists("FLOW_COUNT") else ""
        out = _run(["rclone", "lsjson", f"{remote}/04_재무/KR", "--files-only", "--no-mimetype"])
        try:
            times = [x.get("ModTime", "") for x in json.loads(out or "[]")]
        except ValueError:
            times = []
        f["fin_newest"] = max(times) if times else ""
    return f


def main(argv=None):
    argv = argv or sys.argv[1:]
    market, d = argv[0], argv[1]
    remote = argv[argv.index("--remote") + 1] if "--remote" in argv else "seed:seed자료"
    bad = judge(market, d, gather(market, d, remote))
    print("저장 확인:", "정상" if not bad else ", ".join(bad))
    if os.path.exists("SUMMARY.json"):
        s = json.load(open("SUMMARY.json", encoding="utf-8"))
        json.dump(apply(s, bad), open("SUMMARY.json", "w", encoding="utf-8"), ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
