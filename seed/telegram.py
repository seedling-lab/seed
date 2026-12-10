"""공식 증권사 텔레그램 채널 수집 — 공개 채널의 웹 미리보기(t.me/s/채널)를 원문 그대로 보관한다(로그인·계정 없음).

드라이브 리서치자료/증권사_텔레그램/{채널}/{날짜}/ (seed 자료 폴더와 따로, 내 드라이브 맨 위 리서치자료 안. 날짜 = 글이 올라온 한국시간 날짜)
  {날짜}_글.txt         그날 올라온 글 원문 — 글 번호·올라온 시각(한국시간)·본문·링크·전달 출처, 번호 순
  {글번호}_{n}.jpg      글에 붙은 그림(웹 미리보기가 주는 크기)
  {글번호}_{이름}.pdf   글의 링크가 PDF 파일이면 그 파일(파일 앞 내용 '%PDF-' 로 판단)
진행 기록: 리서치자료/증권사_텔레그램/_진행/telegram_v1.json — 채널별 마지막 글 번호, 삭제 확인한 번호, 못 받은 번호.

처음 한 번은 최신 글에서 20개씩 first_pages 쪽을 거슬러 받고, 그다음부터는 마지막으로 받은 번호까지 거슬러 이어 받는다.
번호가 빠진 곳은 그 글을 하나씩 열어 본다 — 글이 없으면 '삭제됨', 있으면 받고, 못 열면 '못 받음'(다음 실행에 다시).
글 번호로 중복을 거른다(받은 글은 고쳐 쓰지 않음). 로그에는 건수만 찍는다(본문·파일 이름 없음).

실행: python3 -m seed.telegram collect [--out tg_out] [--channel 이름] [--pages N] [--dest seed:리서치자료/증권사_텔레그램]
"""
import argparse
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

KST = timezone(timedelta(hours=9))
BASE = "https://t.me"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
CONF = os.path.join(os.path.dirname(__file__), "data", "telegram_channels.json")
PROG = "_진행/telegram_v1.json"
MAX_PAGES = 10          # 평소 한 번에 거슬러 갈 최대 쪽(20개씩)
MAX_GAP_CHECK = 200     # 한 번에 열어 볼 빠진 번호 수
MAX_LINKS = 10          # 글 하나에서 파일인지 확인할 링크 수
MAX_FILE = 100 * 1024 * 1024
PAUSE = 1.0             # 요청 사이 쉬는 시간(초)
BUDGET = 25 * 60        # 한 번에 글을 처리할 최대 시간(초) — 넘으면 남은 글은 다음 실행이 이어 받음
FAIL_MAIL_AT = 3        # 연속 실패가 이 횟수가 되면 한 번 실패로 알림(그 뒤 24번마다)
HDR = re.compile(r"^=== (\d+) \| ", re.M)


# ───────────────────────── 네트워크 ─────────────────────────

def is_public(url):
    """http(s) 이고 주소가 사설·내부 주소가 아닐 때만 True."""
    try:
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast or ip.is_unspecified):
                return False
        return True
    except Exception:
        return False


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public(newurl):
            raise urllib.error.URLError("내부 주소로 가는 이동은 따르지 않음")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(SafeRedirect)


def open_url(url, timeout=30, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
            return _opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404, 410):
                raise
            last = e
        except Exception as e:  # 일시 오류
            last = e
        time.sleep(2 * (i + 1))
    raise last


def fetch_html(url):
    with open_url(url) as r:
        return r.read().decode("utf-8", errors="replace")


# ───────────────────────── 글 읽기 ─────────────────────────

def _node_text(node, links):
    """본문을 줄바꿈 그대로 글자로. a 태그의 주소는 links 에 모은다."""
    out = []
    for c in node.children:
        if isinstance(c, str):
            out.append(str(c))
            continue
        if c.name == "br":
            out.append("\n")
            continue
        if c.name == "a":
            href = c.get("href", "")
            if href.startswith(("http://", "https://")) and href not in links:
                links.append(href)
        out.append(_node_text(c, links))
    return "".join(out)


def _parse_one(m, pid):
    links = []
    node = m.select_one("div.tgme_widget_message_text.js-message_text") or m.select_one(".tgme_widget_message_text")
    text = _node_text(node, links).strip() if node else ""
    prev = m.select_one("a.tgme_widget_message_link_preview")
    if prev and prev.get("href", "").startswith(("http://", "https://")) and prev["href"] not in links:
        links.append(prev["href"])
    tnode = m.select_one("a.tgme_widget_message_date time[datetime]")
    raw = tnode.get("datetime") if tnode else None
    when = None
    if raw:
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except ValueError:
            when = None
    photos = []
    for a in m.select("a.tgme_widget_message_photo_wrap"):
        mm = re.search(r"url\(['\"]?([^'\")]+)", a.get("style", ""))
        if mm:
            photos.append(mm.group(1))
    fwd = m.select_one(".tgme_widget_message_forwarded_from_name")
    docs = [d.get_text(strip=True) for d in m.select(".tgme_widget_message_document_title")]
    return {"id": pid, "text": text, "links": links, "raw_time": raw, "when": when, "photos": photos,
            "forward": fwd.get_text(strip=True) if fwd else "",
            "docs": docs, "video": bool(m.select_one("video, .tgme_widget_message_video_wrap"))}


def parse_messages(page_html):
    soup = BeautifulSoup(page_html, "html.parser")
    out = []
    for m in soup.select("div.tgme_widget_message[data-post]"):
        try:
            pid = int(m["data-post"].rsplit("/", 1)[1])
        except (ValueError, IndexError):
            continue
        out.append(_parse_one(m, pid))
    return out


def is_not_found(page_html):
    soup = BeautifulSoup(page_html, "html.parser")
    err = soup.select_one(".tgme_widget_message_error")
    return bool(err) or "Post not found" in page_html


def get_page(ch, before=None):
    url = f"{BASE}/s/{ch}" + (f"?before={before}" if before else "")
    return parse_messages(fetch_html(url))


def get_post(ch, pid):
    """글 하나를 열어 본다. (글, None) · (None, 'deleted') · (None, 'failed')"""
    try:
        html = fetch_html(f"{BASE}/{ch}/{pid}?embed=1&mode=tme")
    except urllib.error.HTTPError as e:
        return None, ("deleted" if e.code in (404, 410) else "failed")
    except Exception:
        return None, "failed"
    for p in parse_messages(html):
        if p["id"] == pid:
            return p, None
    return None, ("deleted" if is_not_found(html) else "failed")


# ───────────────────────── 파일 받기 ─────────────────────────

def clean_name(name, limit=120):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" ._")
    return name[:limit]


def ext_of(ctype, url):
    c = (ctype or "").split(";")[0].strip().lower()
    for k, v in (("jpeg", ".jpg"), ("jpg", ".jpg"), ("png", ".png"), ("webp", ".webp"), ("gif", ".gif")):
        if c.endswith(k):
            return v
    e = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    return e if e in (".jpg", ".jpeg", ".png", ".webp", ".gif") else ".jpg"


def save_photo(url, dest_base):
    """그림 한 장 받기 → 저장한 파일 이름(없으면 None). dest_base 는 확장자 없는 경로."""
    if not is_public(url):
        return None
    try:
        with open_url(url, timeout=60) as r:
            data = r.read(MAX_FILE + 1)
            if not data or len(data) > MAX_FILE:
                return None
            path = dest_base + ext_of(r.headers.get("Content-Type"), url)
    except Exception:
        return None
    with open(path, "wb") as f:
        f.write(data)
    return os.path.basename(path)


def _disp_name(headers, url):
    cd = headers.get("Content-Disposition", "") or ""
    mm = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", cd, re.I)
    if mm:
        return urllib.parse.unquote(mm.group(1))
    mm = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.I)
    if mm:
        raw = mm.group(1)
        try:  # 헤더가 UTF-8 을 latin-1 로 읽힌 경우
            return raw.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return urllib.parse.unquote(raw)
    return urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(url).path))


BAD_HOSTS = set()   # 이번 실행에서 열리지 않은 주소(호스트) — 같은 곳은 다시 시도하지 않음


def save_pdf_if_pdf(url, pid, idx, dest_dir):
    """링크가 PDF 파일이면 받아 저장하고 파일 이름을 돌려준다. 아니면 None(앞 5글자만 읽고 닫음)."""
    if not is_public(url):
        return None
    host = urllib.parse.urlparse(url).hostname
    if host in BAD_HOSTS:
        return None
    try:
        r = open_url(url, timeout=15, tries=1)
    except urllib.error.HTTPError:
        return None
    except Exception:
        BAD_HOSTS.add(host)
        return None
    try:
        head = r.read(5)
        if head != b"%PDF-":
            return None
        rest = r.read(MAX_FILE + 1)
        if len(head) + len(rest) > MAX_FILE:
            return None
        name = clean_name(_disp_name(r.headers, r.geturl()))
        if not name.lower().endswith(".pdf"):
            name = (name + ".pdf") if name else f"{idx}.pdf"
        name = f"{pid}_{name}"
        with open(os.path.join(dest_dir, name), "wb") as f:
            f.write(head + rest)
        return name
    except Exception:
        return None
    finally:
        r.close()


# ───────────────────────── 글 문서 ─────────────────────────

def render(ch, p, kst, files, notes):
    when = kst.strftime("%Y-%m-%d %H:%M") + "(KST)" if kst else "올라온 시각 확인 못 함"
    lines = [f"=== {p['id']} | {when} | {BASE}/{ch}/{p['id']}"]
    if p["forward"]:
        lines.append(f"전달: {p['forward']}")
    if p["text"]:
        lines.append(p["text"])
    if p["links"]:
        lines.append("")
        lines.append("링크:")
        lines += [f" - {u}" for u in p["links"]]
    if files or notes:
        lines.append("")
        lines.append("첨부:")
        lines += [f" - {f}" for f in files]
        lines += [f" - {n}" for n in notes]
    return "\n".join(lines).rstrip() + "\n"


def split_blocks(txt):
    """글 문서를 {글번호: 글 덩어리}로."""
    marks = [(m.start(), int(m.group(1))) for m in HDR.finditer(txt)]
    out = {}
    for i, (s, pid) in enumerate(marks):
        e = marks[i + 1][0] if i + 1 < len(marks) else len(txt)
        out[pid] = txt[s:e].rstrip("\n") + "\n"
    return out


def merge_day(old_txt, new_blocks):
    blocks = split_blocks(old_txt or "")
    blocks.update(new_blocks)
    return "\n".join(blocks[k] for k in sorted(blocks))


# ───────────────────────── 드라이브(rclone) ─────────────────────────

class DriveReadError(RuntimeError):
    """드라이브에서 읽지 못함(파일이 없는 것과 다름). 이 상태로 덮어쓰면 기존 자료를 잃으므로 그 채널·실행을 멈춘다."""


MISSING_CODES = (3, 4)   # rclone 종료 코드: 3 = 폴더 없음, 4 = 파일 없음


def rclone_cat(remote, tries=3):
    """드라이브 파일 내용. 파일이 없으면 None(처음이라 정상). 읽기 실패(접속·권한·한도)는 DriveReadError.
    '없음'과 '못 읽음'을 섞으면 못 읽은 날 기존 날짜 문서·진행 기록을 새 내용으로 덮어쓰게 된다."""
    last = ""
    for i in range(tries):
        try:
            r = subprocess.run(["rclone", "cat", remote], capture_output=True)
        except FileNotFoundError:
            raise DriveReadError("rclone 을 찾지 못함")
        if r.returncode == 0:
            return r.stdout.decode("utf-8")
        err = r.stderr.decode("utf-8", errors="replace").lower()
        if r.returncode in MISSING_CODES or "not found" in err:
            return None
        last = f"종료 코드 {r.returncode}"
        if i + 1 < tries:
            time.sleep(3 * (i + 1))
    raise DriveReadError(f"드라이브 읽기 실패({last})")


def save_progress(out, states):
    """진행 기록을 로컬에 쓴다(통째로 바꿔치기 — 쓰다 끊겨도 반쪽 파일이 남지 않음).
    드라이브 올리기는 워크플로(tools/tg_upload.sh)가 본문·첨부가 다 올라간 뒤에만 한다."""
    p = os.path.join(out, PROG)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(states, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)


# ───────────────────────── 수집 ─────────────────────────

def collect_channel(cfg, state, out, dest, pages_override=None):
    ch, label = cfg["name"], cfg["label"]
    first = "last_id" not in state or bool(pages_override)   # 쪽 수를 직접 주면 처음처럼 그만큼 거슬러 받음(이미 받은 글은 덮어써 중복 없음)
    last_id = state.get("last_id", 0)
    deleted = set(state.get("deleted", []))
    pending = {int(k): v for k, v in state.get("pending", {}).items()}
    max_pages = (pages_override or cfg.get("first_pages", 3)) if first else MAX_PAGES
    # first_days: 처음 받을 때 글 쪽 수 대신 '최근 N일'까지만 거슬러 받는다(12-10 사용자 지시: 리서치 30일·시황 7일, 대량 소급 금지).
    cutoff = None
    if first and not pages_override and cfg.get("first_days"):
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(cfg["first_days"]))
        max_pages = int(cfg.get("first_pages_max", 30))

    got, pages = {}, 0
    msgs = get_page(ch)
    if not msgs:
        raise RuntimeError("글을 하나도 읽지 못함(공개 미리보기가 닫혔거나 화면 구조가 바뀜)")
    stat = {"글": 0, "그림": 0, "PDF": 0, "삭제": 0, "못받음": 0, "시각없음": 0, "쪽": 0, "끝까지못감": 0,
            "앱전용첨부": 0, "동영상": 0, "그림실패": 0}   # 앞의 셋: 웹 미리보기로는 못 받는 것(의도된 한계)과 받다 실패한 것을 구분해 센다
    while True:
        pages += 1
        for p in msgs:
            got[p["id"]] = p
        min_id = min(p["id"] for p in msgs)
        if cutoff and any(p["when"] and p["when"] < cutoff for p in msgs):
            break
        if pages >= max_pages:
            if not first and min_id > last_id + 1:
                stat["끝까지못감"] = 1
            break
        if not first and min_id <= last_id + 1:
            break
        time.sleep(PAUSE)
        msgs = get_page(ch, before=min_id)
        if not msgs:
            break
    stat["쪽"] = pages

    top = max(got)
    low = min(got) if first else last_id + 1
    want = set(i for i in got if first or i > last_id)
    if cutoff:   # 기한 밖(더 오래된) 글은 처리하지 않음
        want = {i for i in want if not got[i]["when"] or got[i]["when"] >= cutoff}
        low = min(want) if want else low
    # 빠진 번호: 이번 범위 안에서 못 본 번호 + 지난번에 못 받은 번호
    gaps = [i for i in range(low, top + 1) if i not in got and i not in deleted and (first or i > last_id)]
    gaps += [i for i in pending if i not in got and i not in gaps and i not in deleted]
    new_pending = {}
    for pid in sorted(gaps)[:MAX_GAP_CHECK]:
        time.sleep(PAUSE)
        p, why = get_post(ch, pid)
        if p:
            got[pid] = p
            want.add(pid)
        elif why == "deleted":
            deleted.add(pid)
            stat["삭제"] += 1
        else:
            n = pending.get(pid, 0) + 1
            if n < 5:
                new_pending[pid] = n
            stat["못받음"] += 1
    for pid in sorted(gaps)[MAX_GAP_CHECK:]:
        new_pending[pid] = pending.get(pid, 0)

    by_day, done_max, t0 = {}, last_id, time.time()
    print(f"[{ch}] 글 목록 읽음: 쪽 {pages}, 처리할 글 {len(want)}, 빠진 번호 확인 {len(gaps)}", flush=True)
    for pid in sorted(want):
        if time.time() - t0 > BUDGET:
            stat["시간초과남김"] = len([i for i in want if i > done_max])
            break
        p = got[pid]
        if p["when"] is None:
            q, _ = get_post(ch, pid)
            if q and q["when"]:
                p["when"], p["raw_time"] = q["when"], q["raw_time"]
        kst = p["when"].astimezone(KST) if p["when"] else None
        if kst is None:
            stat["시각없음"] += 1
        day = (kst or datetime.now(KST)).strftime("%Y-%m-%d")
        ddir = os.path.join(out, label, day)
        os.makedirs(ddir, exist_ok=True)
        files, notes = [], []
        for n, u in enumerate(p["photos"], 1):
            time.sleep(0.3)
            f = save_photo(u, os.path.join(ddir, f"{pid}_{n}"))
            if f:
                files.append(f"그림: {f}")
                stat["그림"] += 1
            else:
                notes.append(f"그림 {n}: 받지 못함")
                stat["그림실패"] += 1
        k = 0
        for u in p["links"][:MAX_LINKS]:
            if urllib.parse.urlparse(u).hostname in ("t.me", "telegram.me", "telegram.org"):
                continue
            k += 1
            f = save_pdf_if_pdf(u, pid, k, ddir)
            if f:
                files.append(f"PDF: {f}")
                stat["PDF"] += 1
        for d in p["docs"]:
            notes.append(f"파일 '{d}': 웹 미리보기로는 받을 수 없음(앱에서만)")
            stat["앱전용첨부"] += 1
        if p["video"]:
            notes.append("동영상: 받지 않음")
            stat["동영상"] += 1
        by_day.setdefault(day, {})[pid] = render(ch, p, kst, files, notes)
        stat["글"] += 1
        done_max = pid
        if stat["글"] % 10 == 0:
            print(f"[{ch}] 처리 {stat['글']}/{len(want)} 그림 {stat['그림']} PDF {stat['PDF']} ({int(time.time() - t0)}초)", flush=True)

    for day, blocks in by_day.items():
        rel = f"{label}/{day}/{day}_글.txt"
        old = rclone_cat(f"{dest}/{rel}")
        path = os.path.join(out, rel)
        with open(path, "w", encoding="utf-8") as f:
            f.write(merge_day(old, blocks))

    state["last_id"] = max(last_id, done_max if "시간초과남김" in stat else top)
    state["deleted"] = sorted(i for i in deleted if i > state["last_id"] - 5000)
    state["pending"] = {str(k): v for k, v in sorted(new_pending.items())}
    state["fail"] = 0
    # 구조 확인용(건수만): 가장 새 글의 시각 속성 원문
    newest = got[top]
    stat["새글시각원문"] = newest["raw_time"] or "없음"
    stat["새글한국시각"] = newest["when"].astimezone(KST).strftime("%m-%d %H:%M") if newest["when"] else "없음"
    stat["본문있는글"] = sum(1 for i in want if got[i]["text"])
    stat["그림글"] = sum(1 for i in want if got[i]["photos"])
    stat["링크글"] = sum(1 for i in want if got[i]["links"])
    return stat


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["collect"])
    ap.add_argument("--out", default="tg_out")
    ap.add_argument("--dest", default="seed:리서치자료/증권사_텔레그램")
    ap.add_argument("--channel", default="")
    ap.add_argument("--pages", type=int, default=0)
    a = ap.parse_args(argv)

    chans = json.load(open(CONF, encoding="utf-8"))["channels"]
    if a.channel:
        chans = [c for c in chans if c["name"] == a.channel]
    os.makedirs(a.out, exist_ok=True)
    try:
        raw = rclone_cat(f"{a.dest}/{PROG}")
        states = json.loads(raw) if raw else {}
    except (DriveReadError, ValueError) as e:
        # 진행 기록을 못 읽은 채로 시작하면 모든 채널이 처음처럼 되고, 기록도 빈 것으로 덮어쓴다 → 아무것도 하지 않고 실패로 끝냄
        print(f"진행 기록을 읽지 못해 중단: {type(e).__name__}: {str(e)[:120]}", flush=True)
        return 2
    bad, hard = [], []
    for c in chans:
        st = states.setdefault(c["name"], {})
        try:
            stat = collect_channel(c, st, a.out, a.dest, a.pages or None)
            print(f"[{c['name']}] " + " ".join(f"{k}={v}" for k, v in stat.items()), flush=True)
        except Exception as e:
            st["fail"] = st.get("fail", 0) + 1
            print(f"[{c['name']}] 실패 {st['fail']}번째: {type(e).__name__}: {str(e)[:120]}", flush=True)
            if isinstance(e, DriveReadError):
                hard.append(c["name"])    # 드라이브 쪽 문제는 3번을 기다리지 않고 바로 실패로 알림
            if st["fail"] == FAIL_MAIL_AT or (st["fail"] > FAIL_MAIL_AT and st["fail"] % 24 == 0):
                bad.append(c["name"])
        save_progress(a.out, states)      # 채널마다 바로 저장(시간 제한으로 끊겨도 끝낸 채널은 남음)
    save_progress(a.out, states)
    if hard:
        print("드라이브 읽기 실패 채널 수: " + str(len(hard)))
        return 1
    if bad:
        print("연속 실패 알림: " + ", ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
