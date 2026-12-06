import csv
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(__file__))


def run(tmp, old_rows, env=None):
    old = os.path.join(tmp, "old.csv")
    new = os.path.join(tmp, "new.csv")
    if old_rows is not None:
        with open(old, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(old_rows)
    e = dict(os.environ, **(env or {}))
    return subprocess.run([sys.executable, os.path.join(ROOT, "tools", "journal.py"), old, new, "매일", "KR"],
                          cwd=tmp, env=e, capture_output=True, text=True), new


def test_old_rows_padded_and_times_added(tmp_path):
    t = str(tmp_path)
    with open(os.path.join(t, "SUMMARY.json"), "w", encoding="utf-8") as f:
        f.write('{"시각":"2026-12-07 21:10:00","작업":"매일","시장":"KR","거래일":"2026-12-07","결과":"정상","걸린초":5,"호출":9,"내용":"x"}')
    old = [["시각", "작업", "시장", "거래일", "결과", "걸린초", "호출", "내용"], ["2026-12-06 21:00:00", "매일", "KR", "2026-12-04", "정상", "1", "2", "y"]]
    r, new = run(t, old, {"JOB_START": "1796644800", "GITHUB_EVENT_NAME": "schedule", "JOB_CRON": "10 11 * * 1-5"})
    assert r.returncode == 0, r.stderr
    rows = list(csv.reader(open(new, encoding="utf-8-sig")))
    assert rows[0][-5:] == ["시작", "끝", "합계분", "방식", "예약식"]
    assert len(rows[1]) == len(rows[0]) and rows[1][-5:] == [""] * 5  # 옛 줄
    assert rows[2][-2:] == ["예약", "10 11 * * 1-5"] and rows[2][8] != "" and rows[2][10] != ""


def test_no_start_env_leaves_blank(tmp_path):
    t = str(tmp_path)
    r, new = run(t, None, {"GITHUB_EVENT_NAME": "workflow_dispatch"})
    rows = list(csv.reader(open(new, encoding="utf-8-sig")))
    assert rows[1][8] == "" and rows[1][11] == "손·깨우기" and r.returncode == 1  # SUMMARY 없으면 실패 줄
