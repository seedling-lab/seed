import importlib.util, os
from datetime import datetime
spec = importlib.util.spec_from_file_location("guard", os.path.join(os.path.dirname(__file__), "..", "tools", "guard.py"))
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
T = lambda s: datetime.fromisoformat(s).replace(tzinfo=g.KST)
row = lambda at, job, m, res: {"시각": at, "작업": job, "시장": m, "결과": res}


def test_kr_missing_then_prep_waits():
    todo = g.decide(T("2026-11-30T21:47"), [], [], [], set())
    assert ("daily.yml", {"market": "KR", "limit": "0"}) in todo
    todo = g.decide(T("2026-11-30T23:43"), [], [], [], set())
    assert all(w != "report.yml" for w, _ in todo)  # 국내 수집 전엔 준비 안 함


def test_kr_done_prep():
    rows = [row("2026-11-30 21:12:00", "매일", "KR", "정상")]
    todo = g.decide(T("2026-11-30T23:43"), rows, [], [], set())
    assert todo == [("report.yml", {"mode": "prep", "date": "2026-12-01"})]
    assert g.decide(T("2026-11-30T23:43"), rows, [], ["벼리_분석"], set()) == []


def test_two_fails_stop():
    rows = [row("2026-11-30 21:12:00", "매일", "KR", "실패"), row("2026-11-30 22:00:00", "매일", "KR", "실패")]
    assert g.decide(T("2026-11-30T22:41"), rows, [], ["x"], set()) == []


def test_us_and_send():
    todo = g.decide(T("2026-12-01T08:43"), [], ["벼리_분석", "가람_보고서"], [], set())
    assert ("daily.yml", {"market": "US", "limit": "0"}) in todo
    assert ("report.yml", {"mode": "merge", "date": "2026-12-01"}) in todo
    assert ("report.yml", {"mode": "send", "date": "2026-12-01"}) in todo
    rows = [row("2026-12-01 06:40:00", "매일", "US", "정상")]
    assert g.decide(T("2026-12-01T08:43"), rows, ["벼리_분석", "합본", "발송완료.txt"], [], set()) == []


def test_active_and_sunday():
    assert g.decide(T("2026-12-01T08:43"), [row("2026-12-01 06:40:00", "매일", "US", "정상")], ["벼리_분석"], [], {"report.yml"}) == []
    # 일요일 밤: 월요일 준비(국내 수집 조건 없음)
    assert g.decide(T("2026-12-06T23:43"), [], [], [], set()) == [("report.yml", {"mode": "prep", "date": "2026-12-07"})]
    # 토요일 밤: 일요일 보고서 없음
    assert g.decide(T("2026-12-05T23:43"), [], [], [], set()) == []
    # 토요일 아침 미국 수집(뉴욕 금요일)
    assert ("daily.yml", {"market": "US", "limit": "0"}) in g.decide(T("2026-12-05T07:47"), [], ["벼리_분석"], [], set())


def test_no_resend_after_logged_send():
    rows = [row("2026-12-01 06:40:00", "매일", "US", "정상"), row("2026-12-01 08:41:28", "보고서발송", "", "실패")]
    assert g.decide(T("2026-12-01T09:27"), rows, ["벼리_분석", "합본"], [], set()) == []


def test_us_window_opens_0630():
    """12-01: 미국 수집 구조는 06:30부터(전엔 06:45라 06:58 에야 시작 → 요약이 07:37 에 나옴)"""
    assert ("daily.yml", {"market": "US", "limit": "0"}) in g.decide(T("2026-12-02T06:33"), [], ["벼리_분석"], [], set())
    assert ("daily.yml", {"market": "US", "limit": "0"}) not in g.decide(T("2026-12-02T06:25"), [], ["벼리_분석"], [], set())
    # 06:20 예약이 이미 돌고 있으면 겹쳐 걸지 않음
    assert g.decide(T("2026-12-02T06:33"), [], ["벼리_분석"], [], {"daily.yml"}) == []


def test_intraday_kr_row_not_done():
    """12-01: 장중 10:12 에 남은 국내 '정상' 기록은 밤 수집을 끝난 것으로 보지 않는다"""
    rows = [row("2026-12-01 10:12:33", "매일", "KR", "정상")]
    assert ("daily.yml", {"market": "KR", "limit": "0"}) in g.decide(T("2026-12-01T21:47"), rows, ["벼리_분석"], [], set())
    rows2 = rows + [row("2026-12-01 21:31:00", "매일", "KR", "정상")]
    assert ("daily.yml", {"market": "KR", "limit": "0"}) not in g.decide(T("2026-12-01T21:47"), rows2, ["벼리_분석"], [], set())


def test_summary_docs_are_not_prep():
    """12-02: daily 가 요약 문서를 날짜 폴더에 먼저 넣어도 준비는 안 된 것으로 본다"""
    rows = [row("2026-12-01 21:12:00", "매일", "KR", "정상")]
    assert g.decide(T("2026-12-01T23:43"), rows, ["벼리_분석"], ["요약_국내"], set()) == [("report.yml", {"mode": "prep", "date": "2026-12-02"})]
    us = [row("2026-12-02 06:40:00", "매일", "US", "정상")]
    assert [x for x in g.decide(T("2026-12-02T06:53"), us, ["요약_국내", "요약_미국"], [], set()) if x[0] != "minutes.yml"] == [("report.yml", {"mode": "prep", "date": "2026-12-02"})]


def test_merge_rescue_times():
    us = [row("2026-12-02 06:40:00", "매일", "US", "정상"), row("2026-12-05 06:40:00", "매일", "US", "정상")]
    assert ("report.yml", {"mode": "merge", "date": "2026-12-02"}) in g.decide(T("2026-12-02T07:50"), us, ["벼리_분석"], [], set())
    assert [x for x in g.decide(T("2026-12-02T07:44"), us, ["벼리_분석"], [], set()) if x[0] != "minutes.yml"] == []
    assert ("report.yml", {"mode": "merge", "date": "2026-12-05"}) in g.decide(T("2026-12-05T08:15"), us, ["벼리_분석"], [], set())


def test_send_rescue_without_prep_docs():
    """12-06: 수치만 체제(날짜 폴더 비어 있음)에서도 토요일 아침 발송을 챙긴다"""
    us = [row("2026-12-05 06:40:00", "매일", "US", "정상")]
    todo = g.decide(T("2026-12-05T09:30"), us, [], [], set())
    assert ("report.yml", {"mode": "send", "date": "2026-12-05"}) in todo
    # 시각 전이면 안 건다(토 08:59+15)
    assert all(w != "report.yml" for w, _ in g.decide(T("2026-12-05T09:00"), us, [], [], set()))
    # 이미 보냈으면(정상 줄) 안 건다
    sent = us + [{"시각": "2026-12-05 08:59:50", "작업": "주간보고서", "시장": "", "결과": "정상", "내용": ""}]
    assert all(w != "report.yml" for w, _ in g.decide(T("2026-12-05T09:30"), sent, [], [], set()))
    # 미국 수집이 안 끝났으면 보내지 않음(수집이 먼저 걸림)
    todo = g.decide(T("2026-12-05T09:30"), [], [], [], set())
    assert all(w != "report.yml" for w, _ in todo) and ("daily.yml", {"market": "US", "limit": "0"}) in todo
    # 휴장 건너뜀·이미 보냄 줄이 있으면 되풀이하지 않음, 07시 전 건너뜀은 시도로 안 침
    skip = us + [{"시각": "2026-12-05 09:05:00", "작업": "보고서발송", "시장": "", "결과": "건너뜀", "내용": "휴장"}]
    assert all(w != "report.yml" for w, _ in g.decide(T("2026-12-05T09:30"), skip, [], [], set()))
    early = us + [{"시각": "2026-12-05 03:18:00", "작업": "보고서발송", "시장": "", "결과": "건너뜀", "내용": "07시 전 예약 실행"}]
    assert ("report.yml", {"mode": "send", "date": "2026-12-05"}) in g.decide(T("2026-12-05T09:30"), early, [], [], set())
    # 실패가 두 번이면 멈춤
    fails = us + [{"시각": f"2026-12-05 09:{m}:00", "작업": "보고서발송", "시장": "", "결과": "실패", "내용": ""} for m in ("16", "31")]
    assert all(w != "report.yml" for w, _ in g.decide(T("2026-12-05T09:45"), fails, [], [], set()))
    # 일요일·정오 이후는 안 건다
    assert g.decide(T("2026-12-06T09:30"), [], [], [], set()) == []
    assert all(w != "report.yml" for w, _ in g.decide(T("2026-12-05T12:30"), us, [], [], set()))


def test_send_rescue_monday_no_us_needed():
    """월요일은 미국 수집이 없어도(뉴욕 일요일 휴장) 평일 발송 시각 뒤 챙긴다"""
    assert ("report.yml", {"mode": "send", "date": "2026-12-07"}) in g.decide(T("2026-12-07T08:45"), [], [], [], set())


def test_kr_minutes_rescue():
    daily = row("2026-12-07 21:47:41", "매일", "KR", "정상")
    # 국내 매일 끝, 분봉 기록 없음 → 다시 건다
    assert ("minutes-kr.yml", {}) in g.decide(T("2026-12-07T22:07"), [daily], [], [], set())
    # 매일이 아직 안 끝났거나 돌고 있으면 안 건다
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-07T22:07"), [], [], [], set())
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-07T22:07"), [daily], [], [], {"daily.yml"})
    # 이미 돌고 있음 / 이미 끝남 / 두 번 실패 / 시각 지남 / 주말
    assert g.decide(T("2026-12-07T22:07"), [daily], [], ["x"], {"minutes-kr.yml"}) == []
    ok = row("2026-12-07 21:35:00", "분봉", "KR", "정상")
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-07T22:07"), [daily, ok], [], [], set())
    f2 = [row("2026-12-07 21:35:00", "분봉", "KR", "실패"), row("2026-12-07 21:50:00", "분봉", "KR", "실패")]
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-07T22:07"), [daily] + f2, [], [], set())
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-07T22:41"), [daily], [], [], set())
    assert ("minutes-kr.yml", {}) not in g.decide(T("2026-12-05T22:07"), [row("2026-12-05 21:47:41", "매일", "KR", "정상")], [], [], set())


def test_us_minutes_rescue():
    daily = row("2026-12-08 06:38:53", "매일", "US", "정상")
    # 미국 매일이 끝났고 분봉 기록이 없으면 07:49 에 건다(짧게)
    assert ("minutes.yml", {"budget": "10"}) in g.decide(T("2026-12-08T07:49"), [daily], [], [], set())
    # 미국 매일이 아직이거나 돌고 있으면 안 건다
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-08T07:49"), [], [], [], set())
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-08T07:49"), [daily], [], [], {"daily.yml"})
    # 이미 끝남 / 두 번 실패 / 구간 지남 / 일요일(한국)
    ok = row("2026-12-08 06:45:00", "분봉", "US", "정상")
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-08T07:49"), [daily, ok], [], [], set())
    f2 = [row("2026-12-08 06:45:00", "분봉", "US", "실패"), row("2026-12-08 07:10:00", "분봉", "US", "실패")]
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-08T07:49"), [daily] + f2, [], [], set())
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-08T08:20"), [daily], [], [], set())
    assert ("minutes.yml", {"budget": "10"}) not in g.decide(T("2026-12-07T07:49"), [row("2026-12-07 06:38:53", "매일", "US", "정상")], [], [], set())
