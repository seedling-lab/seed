import os, sys
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from freshness import judge, apply

D = "2026-12-07"
OK = {"state_size": 100, "md_head": f"# 국내 수치 보고 — 자료 {D}", "flow_size": 10, "flow_count": "2600/2700",
      "fin_newest": "2026-11-20T01:00:00Z"}


def test_all_good():
    assert judge("KR", D, OK, today=date(2026, 12, 7)) == []
    assert judge("US", D, {"state_size": 1, "md_head": f"자료 {D}"}) == []


def test_stale_panel_is_caught():  # 12-06 사고: 작업은 정상, 최신 수치는 옛 날짜
    bad = judge("KR", D, dict(OK, md_head="# 국내 수치 보고 — 자료 2026-11-30"), today=date(2026, 12, 7))
    assert any("2026-11-30" in b for b in bad)


def test_missing_files_and_short_flow():
    bad = judge("KR", D, dict(OK, state_size=0, flow_count="100/2700"), today=date(2026, 12, 7))
    assert "그날 상태 파일 없음" in bad and any("100/2700" in b for b in bad)
    assert "투자자·프로그램 매일 파일 없음" in judge("KR", D, dict(OK, flow_size=0), today=date(2026, 12, 7))


def test_old_financials_warn():
    bad = judge("KR", D, OK, today=date(2027, 4, 15))
    assert any("재무" in b for b in bad)


def test_apply_marks_warning_but_keeps_failure():
    s = apply({"결과": "정상", "내용": "a"}, ["x"])
    assert s["결과"] == "경고" and s["내용"].endswith("저장 확인: x")
    assert apply({"결과": "실패"}, ["x"])["결과"] == "실패"
    assert apply({"결과": "정상"}, []) == {"결과": "정상"}


def test_fin_loader_keeps_newest_file_per_code(tmp_path):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from seed import finfactors
    head = "구분,재무 연월,예상치 구분,EPS\n"
    (tmp_path / "000001_옛이름.csv").write_text(head + "손익계산서·분기,202409,0,1\n", encoding="utf-8-sig")
    (tmp_path / "000001_새이름.csv").write_text(head + "손익계산서·분기,202409,0,2\n", encoding="utf-8-sig")
    os.utime(tmp_path / "000001_옛이름.csv", (1, 1))
    df = finfactors.load_fin_long(str(tmp_path))
    assert len(df) == 1


def test_run_decodes_cut_in_middle_of_korean_char(monkeypatch):
    """rclone cat --count 200 은 바이트 수라 한글 중간에서 끊길 수 있다 → 깨진 글자는 바꿔 읽고 멈추지 않는다."""
    import subprocess
    from tools import freshness as fr
    raw = ("# 국내 수치 보고 — 자료 2026-12-07\n오늘 한 줄 " * 8).encode("utf-8")[:199]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=raw, stderr=b""))
    assert "자료 2026-12-07" in fr._run(["rclone", "cat", "x"])
