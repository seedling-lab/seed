"""SUMMARY.json(없으면 실패 한 줄)을 수집일지 CSV 에 덧붙인다.
사용: python3 tools/journal.py 기존일지.csv 새일지.csv 작업이름 시장
경고·실패면 종료 코드 1 → 워크플로가 실패로 표시돼 사용자에게 메일이 간다."""
import csv
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone

COLS = ["시각", "작업", "시장", "거래일", "결과", "걸린초", "호출", "내용", "시작", "끝", "합계분", "방식", "예약식"]  # 12-07: 뒤 다섯 칸 추가(옛 줄은 빈칸)
old, new, job, market = sys.argv[1:5]
if os.path.exists("SUMMARY.json"):
    rec = json.load(open("SUMMARY.json", encoding="utf-8"))
else:
    rec = {"시각": datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S"), "작업": job,
           "시장": market, "결과": "실패", "내용": "프로그램이 도중에 멈춤(GitHub 실행 기록 확인)"}
if os.path.exists("DART_COUNT"):
    rec["내용"] = (rec.get("내용", "") + f" · 공시(최근7일) {open('DART_COUNT').read().strip()}").strip(" ·")
if os.path.exists("SEC_COUNT"):
    rec["내용"] = (rec.get("내용", "") + f" · 미국공시(최근7일) {open('SEC_COUNT').read().strip()}").strip(" ·")
KST = timezone(timedelta(hours=9))
end = datetime.now(KST)
rec["끝"] = end.strftime("%Y-%m-%d %H:%M:%S")
try:  # 첫 단계가 남긴 시작 시각(JOB_START, 초) — 기다린 시간은 빼고 '돌기 시작한 때'부터
    st = datetime.fromtimestamp(int(os.environ["JOB_START"]), KST)
    rec["시작"] = st.strftime("%Y-%m-%d %H:%M:%S")
    rec["합계분"] = round((end - st).total_seconds() / 60, 1)
except (KeyError, ValueError):
    pass
rec["방식"] = {"schedule": "예약", "workflow_dispatch": "손·깨우기"}.get(os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("GITHUB_EVENT_NAME", ""))
rec["예약식"] = os.environ.get("JOB_CRON", "")
rows = []
if os.path.exists(old) and os.path.getsize(old):
    rows = list(csv.reader(io.StringIO(open(old, encoding="utf-8-sig").read())))[1:]
    rows = [r + [""] * (len(COLS) - len(r)) for r in rows]  # 옛 줄은 새 칸을 비워 둔다
rows.append([str(rec.get(c, "")) for c in COLS])
buf = io.StringIO()
w = csv.writer(buf, lineterminator="\n")
w.writerow(COLS)
w.writerows(rows)
open(new, "wb").write(("﻿" + buf.getvalue()).encode("utf-8"))
print(" | ".join(rows[-1]))
sys.exit(1 if rec.get("결과", "").startswith(("경고", "실패")) else 0)
