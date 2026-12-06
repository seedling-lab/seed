"""텔레그램 수집: 글 읽기·번호 빠짐 처리·날짜별 글 문서 합치기·PDF 판별(가짜 응답, 네트워크 없음)."""
import io
import json
import os
from datetime import datetime, timezone

from seed import telegram as tg

PAGE = """
<div class="tgme_widget_message_wrap js-widget_message_wrap">
 <div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="chan/101">
  <div class="tgme_widget_message_text js-message_text" dir="auto">첫 줄<br/>둘째 줄 <a href="https://example.org/a.pdf">보고서</a>
   <a href="?q=%23tag">#tag</a></div>
  <div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/chan/101">
   <time datetime="2026-10-25T14:18:30+00:00" class="time">23:18</time></a></div>
 </div>
</div>
<div class="tgme_widget_message_wrap js-widget_message_wrap">
 <div class="tgme_widget_message js-widget_message" data-post="chan/103">
  <a class="tgme_widget_message_photo_wrap" href="https://t.me/chan/103" style="width:800px;background-image:url('https://cdn.example.org/p1.jpg')"></a>
  <div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/chan/103">
   <time datetime="2026-10-26T01:00:00+00:00" class="time">10:00</time></a></div>
 </div>
</div>
"""


def test_parse_text_links_time_photo():
    msgs = {m["id"]: m for m in tg.parse_messages(PAGE)}
    assert sorted(msgs) == [101, 103]
    a = msgs[101]
    assert a["text"].startswith("첫 줄\n둘째 줄 보고서")
    assert a["links"] == ["https://example.org/a.pdf"]          # 해시태그 같은 상대 주소는 뺀다
    assert a["when"] == datetime(2026, 10, 25, 14, 18, 30, tzinfo=timezone.utc)
    assert a["when"].astimezone(tg.KST).strftime("%m-%d %H:%M") == "10-25 23:18"
    b = msgs[103]
    assert b["text"] == "" and b["photos"] == ["https://cdn.example.org/p1.jpg"]


def test_not_found_detection():
    assert tg.is_not_found('<div class="tgme_widget_message_error">Post not found</div>')
    assert not tg.is_not_found(PAGE)


def test_merge_day_is_idempotent_and_ordered():
    kst = datetime(2026, 10, 25, 23, 18, tzinfo=tg.KST)
    p1 = {"id": 5, "text": "다섯", "links": [], "forward": ""}
    p2 = {"id": 3, "text": "셋", "links": ["https://x.y/z"], "forward": "채널A"}
    b = {5: tg.render("c", p1, kst, [], []), 3: tg.render("c", p2, kst, ["PDF: 3_a.pdf"], [])}
    once = tg.merge_day(None, b)
    assert once.index("=== 3 |") < once.index("=== 5 |")
    twice = tg.merge_day(once, b)
    assert twice == once                                          # 같은 글을 다시 넣어도 그대로
    more = tg.merge_day(once, {4: tg.render("c", {"id": 4, "text": "넷", "links": [], "forward": ""}, None, [], [])})
    assert set(tg.split_blocks(more)) == {3, 4, 5}
    assert "올라온 시각 확인 못 함" in more and "전달: 채널A" in more and "PDF: 3_a.pdf" in more


def test_clean_name_and_ext():
    assert tg.clean_name('a/b:c*"d?.pdf') == "a_b_c_d_.pdf"
    assert tg.ext_of("image/png", "https://x/y") == ".png"
    assert tg.ext_of(None, "https://x/y.webp") == ".webp"
    assert tg.ext_of(None, "https://x/y") == ".jpg"


def test_is_public_blocks_internal():
    assert not tg.is_public("http://127.0.0.1/x")
    assert not tg.is_public("http://169.254.169.254/latest")
    assert not tg.is_public("file:///etc/passwd")


class FakeResp(io.BytesIO):
    def __init__(self, data, headers=None, url="https://h.example/f"):
        super().__init__(data)
        self.headers, self._url = headers or {}, url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_pdf_detected_by_magic_not_by_type(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, "is_public", lambda u: True)
    hdr = {"Content-Disposition": 'attachment; filename="r.pdf"'}
    monkeypatch.setattr(tg, "open_url", lambda url, **k: FakeResp(b"%PDF-1.7 body", hdr))
    name = tg.save_pdf_if_pdf("https://h.example/x", 7, 1, str(tmp_path))
    assert name == "7_r.pdf" and (tmp_path / name).read_bytes().startswith(b"%PDF-")
    monkeypatch.setattr(tg, "open_url", lambda url, **k: FakeResp(b"<html>news</html>"))
    assert tg.save_pdf_if_pdf("https://h.example/y", 8, 1, str(tmp_path)) is None


def post(i, when="2026-10-25T14:00:00+00:00", **kw):
    d = {"id": i, "text": f"글{i}", "links": [], "raw_time": when,
         "when": datetime.fromisoformat(when), "photos": [], "forward": "", "docs": [], "video": False}
    d.update(kw)
    return d


def run_channel(monkeypatch, tmp_path, pages, singles, state, first_pages=3):
    monkeypatch.setattr(tg.time, "sleep", lambda s: None)
    monkeypatch.setattr(tg, "rclone_cat", lambda r: None)
    monkeypatch.setattr(tg, "save_photo", lambda u, base: os.path.basename(base) + ".jpg")
    monkeypatch.setattr(tg, "save_pdf_if_pdf", lambda *a, **k: None)
    calls = []

    def get_page(ch, before=None):
        calls.append(before)
        return pages.get(before, [])
    monkeypatch.setattr(tg, "get_page", get_page)
    monkeypatch.setattr(tg, "get_post", lambda ch, pid: singles.get(pid, (None, "failed")))
    cfg = {"name": "c", "label": "라벨", "first_pages": first_pages}
    stat = tg.collect_channel(cfg, state, str(tmp_path), "seed:x")
    return stat, calls


def test_first_run_goes_back_first_pages_and_handles_gaps(tmp_path, monkeypatch):
    pages = {None: [post(i) for i in range(21, 41) if i != 30],
             21: [post(i) for i in range(1, 21)]}
    singles = {30: (None, "deleted")}
    state = {}
    stat, calls = run_channel(monkeypatch, tmp_path, pages, singles, state, first_pages=2)
    assert calls == [None, 21]                                     # 2쪽까지만
    assert state["last_id"] == 40 and state["deleted"] == [30] and stat["삭제"] == 1 and stat["글"] == 39
    txt = (tmp_path / "라벨" / "2026-10-25" / "2026-10-25_글.txt").read_text(encoding="utf-8")
    assert "=== 1 |" in txt and "=== 40 |" in txt and "=== 30 |" not in txt


def test_next_run_reads_only_until_last_id_and_retries_failed(tmp_path, monkeypatch):
    pages = {None: [post(i) for i in range(43, 63)], 43: [post(i) for i in range(41, 43)] + []}
    state = {"last_id": 40, "deleted": [], "pending": {}}
    singles = {}
    stat, calls = run_channel(monkeypatch, tmp_path, pages, singles, state)
    assert calls == [None, 43]                                     # 40 까지 닿으면 멈춤
    assert state["last_id"] == 62 and stat["글"] == 22 and stat["못받음"] == 0
    # 한 글을 못 열면 pending 에 남고 마지막 번호는 그대로 앞으로 감
    pages = {None: [post(i) for i in range(63, 83) if i != 70]}
    stat, _ = run_channel(monkeypatch, tmp_path, pages, {}, state)
    assert state["last_id"] == 82 and state["pending"] == {"70": 1} and stat["못받음"] == 1
    # 다음 실행에서 열리면 받고 pending 에서 빠짐
    pages = {None: [post(i) for i in range(83, 85)]}
    stat, _ = run_channel(monkeypatch, tmp_path, pages, {70: (post(70), None)}, state)
    assert state["pending"] == {} and stat["글"] == 3


def test_empty_page_is_failure(tmp_path, monkeypatch):
    import pytest
    with pytest.raises(RuntimeError):
        run_channel(monkeypatch, tmp_path, {None: []}, {}, {})


def test_main_fail_count_and_state_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tg, "rclone_cat", lambda r: None)
    monkeypatch.setattr(tg, "get_page", lambda ch, before=None: [])
    out = str(tmp_path / "o")
    assert tg.main(["collect", "--out", out]) == 0                 # 1·2번째 실패는 알림 없음
    # 이후 실행은 드라이브에 올라간 진행 기록을 읽어 이어 센다
    monkeypatch.setattr(tg, "rclone_cat",
                        lambda r: open(os.path.join(out, tg.PROG), encoding="utf-8").read() if r.endswith(tg.PROG) else None)
    assert tg.main(["collect", "--out", out]) == 0
    assert tg.main(["collect", "--out", out]) == 1                 # 3번째에서 한 번 알림
    assert json.load(open(os.path.join(out, tg.PROG), encoding="utf-8"))["meritz_research"]["fail"] == 3


# ───────────── 드라이브 올리기·읽기 실패 처리(가짜 rclone, 네트워크 없음) ─────────────

import stat
import subprocess

import pytest

FAKE_RCLONE = """#!/usr/bin/env bash
# 가짜 rclone: 받은 명령을 FAKE_LOG 에 적고, 명령별로 정한 종료 코드로 끝낸다.
echo "$1" >> "$FAKE_LOG"
case "$1" in
  move)   exit "${FAKE_MOVE_RC:-0}" ;;
  copyto) exit "${FAKE_COPY_RC:-0}" ;;
  cat)    [ -n "${FAKE_CAT_OUT:-}" ] && printf '%s' "$FAKE_CAT_OUT"; echo "${FAKE_CAT_ERR:-}" >&2; exit "${FAKE_CAT_RC:-0}" ;;
esac
exit 0
"""


@pytest.fixture
def fake_rclone(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    f = bindir / "rclone"
    f.write_text(FAKE_RCLONE)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "rclone.log"
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setattr(tg.time, "sleep", lambda s: None)
    return log


def calls(log):
    return log.read_text().split() if log.exists() else []


def test_rclone_cat_missing_vs_error(fake_rclone, monkeypatch):
    monkeypatch.setenv("FAKE_CAT_OUT", "내용")
    assert tg.rclone_cat("seed:x") == "내용"
    for rc in ("3", "4"):                                          # 폴더·파일 없음 = 처음이라 정상
        monkeypatch.setenv("FAKE_CAT_RC", rc)
        monkeypatch.setenv("FAKE_CAT_OUT", "")
        assert tg.rclone_cat("seed:x") is None
    monkeypatch.setenv("FAKE_CAT_RC", "1")                         # 다른 실패는 '없음'이 아님
    monkeypatch.setenv("FAKE_CAT_ERR", "rateLimitExceeded")
    with pytest.raises(tg.DriveReadError):
        tg.rclone_cat("seed:x")
    monkeypatch.setenv("FAKE_CAT_ERR", "object not found")         # 종료 코드가 달라도 글로 '없음'이면 없음
    assert tg.rclone_cat("seed:x") is None


def test_main_stops_without_touching_progress_when_unreadable(tmp_path, monkeypatch):
    def boom(r):
        raise tg.DriveReadError("x")
    monkeypatch.setattr(tg, "rclone_cat", boom)
    monkeypatch.setattr(tg, "get_page", lambda *a, **k: pytest.fail("진행 기록을 못 읽으면 수집을 시작하면 안 됨"))
    out = str(tmp_path / "o")
    assert tg.main(["collect", "--out", out]) == 2
    assert not os.path.exists(os.path.join(out, tg.PROG))          # 빈 기록으로 덮어쓸 일 없음
    monkeypatch.setattr(tg, "rclone_cat", lambda r: "{깨진 json")
    assert tg.main(["collect", "--out", out]) == 2


def test_day_file_read_failure_keeps_state_and_fails_run(tmp_path, monkeypatch):
    monkeypatch.setattr(tg.time, "sleep", lambda s: None)
    saved = json.dumps({"meritz_research": {"last_id": 40, "deleted": [], "pending": {}}})

    def cat(r):
        if r.endswith(tg.PROG):
            return saved
        raise tg.DriveReadError("날짜 문서를 못 읽음")              # 기존 날짜 문서를 못 읽은 상황
    monkeypatch.setattr(tg, "rclone_cat", cat)
    monkeypatch.setattr(tg, "save_photo", lambda *a, **k: None)
    monkeypatch.setattr(tg, "save_pdf_if_pdf", lambda *a, **k: None)
    monkeypatch.setattr(tg, "get_page", lambda ch, before=None: [post(i) for i in range(41, 45)] if before is None else [])
    monkeypatch.setattr(tg, "get_post", lambda ch, pid: (None, "failed"))
    out = str(tmp_path / "o")
    assert tg.main(["collect", "--out", out, "--channel", "meritz_research"]) == 1
    st = json.load(open(os.path.join(out, tg.PROG), encoding="utf-8"))["meritz_research"]
    assert st["last_id"] == 40                                     # 마지막 번호가 앞서가지 않음 → 다음 실행이 다시 받음
    assert not list((tmp_path / "o").rglob("*_글.txt"))            # 덮어쓸 새 문서도 만들지 않음


def test_progress_saved_after_every_channel(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(tg, "rclone_cat", lambda r: None)
    monkeypatch.setattr(tg, "get_page", lambda *a, **k: [])
    real = tg.save_progress
    monkeypatch.setattr(tg, "save_progress", lambda out, st: (seen.append(1), real(out, st)))
    tg.main(["collect", "--out", str(tmp_path / "o")])
    n = len(json.load(open(tg.CONF, encoding="utf-8"))["channels"])
    assert len(seen) == n + 1 and n >= 32                          # 채널마다 + 끝에 한 번, 채널 32개
    assert not os.path.exists(os.path.join(tmp_path, "o", tg.PROG + ".tmp"))


def run_upload(tmp_path, env):
    out = tmp_path / "tg_out"
    (out / "_진행").mkdir(parents=True, exist_ok=True)
    (out / "_진행" / "telegram_v1.json").write_text("{}")
    (out / "채널" / "2026-12-04").mkdir(parents=True, exist_ok=True)
    (out / "채널" / "2026-12-04" / "2026-12-04_글.txt").write_text("x")
    e = dict(os.environ, **env)
    return subprocess.run(["bash", os.path.join(os.path.dirname(tg.__file__), "..", "tools", "tg_upload.sh"),
                           str(out), "seed:dest"], capture_output=True, text=True, env=e)


def test_upload_success_moves_content_then_progress(tmp_path, fake_rclone):
    r = run_upload(tmp_path, {})
    assert r.returncode == 0 and calls(fake_rclone) == ["move", "copyto"]       # 본문 먼저, 진행 기록은 그다음


def test_upload_failure_is_not_hidden_and_progress_not_uploaded(tmp_path, fake_rclone):
    r = run_upload(tmp_path, {"FAKE_MOVE_RC": "6"})                              # 일부만 올라가고 실패한 상황
    assert r.returncode == 6 and calls(fake_rclone) == ["move"]                  # 실패로 끝나고 진행 기록은 안 올림
    assert "::error::" in r.stdout


def test_upload_progress_failure_fails_run(tmp_path, fake_rclone):
    r = run_upload(tmp_path, {"FAKE_COPY_RC": "1"})
    assert r.returncode == 1 and calls(fake_rclone) == ["move", "copyto"]
    assert "::error::" in r.stdout


def test_upload_nothing_to_do(tmp_path, fake_rclone):
    r = subprocess.run(["bash", os.path.join(os.path.dirname(tg.__file__), "..", "tools", "tg_upload.sh"),
                        str(tmp_path / "없음"), "seed:dest"], capture_output=True, text=True)
    assert r.returncode == 0 and calls(fake_rclone) == []


def test_unsupported_attachments_counted_separately_from_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(tg.time, "sleep", lambda s: None)
    monkeypatch.setattr(tg, "rclone_cat", lambda r: None)
    monkeypatch.setattr(tg, "save_photo", lambda u, base: None)                  # 그림은 받다 실패
    monkeypatch.setattr(tg, "save_pdf_if_pdf", lambda *a, **k: None)
    pages = {None: [post(1, docs=["a.pdf", "b.xlsx"], video=True), post(2, photos=["https://x/y.jpg"])]}
    monkeypatch.setattr(tg, "get_page", lambda ch, before=None: pages.get(before, []))
    monkeypatch.setattr(tg, "get_post", lambda ch, pid: (None, "failed"))
    stat = tg.collect_channel({"name": "c", "label": "라벨", "first_pages": 1}, {}, str(tmp_path), "seed:x")
    assert stat["앱전용첨부"] == 2 and stat["동영상"] == 1 and stat["그림실패"] == 1
