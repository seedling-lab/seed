"""미국 1분봉 모으기 (12-06). 종목 목록은 seed/data/minute_symbols.txt.

분봉 API 에는 날짜 칸이 없고 '가장 최근부터 쪽을 넘겨 과거로' 간다(열쇠 tr_cont_key 로 이어 받음).
 · 처음 받는 종목: 받을 수 있는 가장 먼 날까지 간다(약 2026-02 말까지, 하루 약 1,300줄).
   시간 제한에 닿으면 열쇠를 기록해 두고 다음 실행이 이어 받는다.
 · 이미 받은 종목: 가장 최근부터 '이전에 받은 마지막 날'을 지날 때까지만 받는다(빠진 날은 저절로 메워짐).
저장: 13_분봉/US/{심볼}/{심볼}_{연-월}_1분봉.csv (한글 열, 같은 날짜·시각은 새 값으로 바꿈)
진행: 13_분봉/_진행/분봉_v1.json  — 종목별 newest(최신 날), oldest(가장 먼 날), full(끝까지 받음), key(이어받기 열쇠)
로그에는 날짜·줄 수만 찍는다(시세 값은 찍지 않음).

실행: python3 -m seed.minutes [--symbols SOXL,NVDA] [--out out] [--state state.json] [--budget 280] [--max-pages N]
"""
import argparse
import csv
import io
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

from .meritz import Meritz, MeritzError, TransportError
from .table import Table, merge_save, titles

KST = timezone(timedelta(hours=9))
PATH = "/market/v1/overseas/candles/minutes"
HERE = os.path.dirname(__file__)
REMOTE = "seed:seed자료/13_분봉"
FLUSH_ROWS = 20000
RETRY_WAIT = 30


def read_symbols(path=None):
    path = path or os.path.join(HERE, "data", "minute_symbols.txt")
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.split("#")[0].strip().upper()
            if s and s not in out:
                out.append(s)
    return out


def day_of(r):
    return str(r.get("korea_date") or r.get("date") or "").strip()


def month_of(day):
    return f"{day[:4]}-{day[4:6]}"


def pull_rclone(rel, dest):
    """드라이브에 있는 월 파일을 내려받는다(없으면 그냥 지나감). MIN_PULL=1 일 때만."""
    if os.environ.get("MIN_PULL") != "1" or os.path.exists(dest):
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    subprocess.run(["rclone", "copyto", f"{REMOTE}/{rel}", dest], capture_output=True)


class Sink:
    """받은 줄을 모아 두었다가 월 파일로 합쳐 쓴다."""

    def __init__(self, sym, out, pull=pull_rclone):
        self.sym, self.out, self.pull = sym, out, pull
        self.buf, self.n, self.lo, self.hi = [], 0, "", ""

    def add(self, page):
        for r in page:
            d = day_of(r)
            if not d:
                continue
            self.buf.append(r)
            self.lo = d if not self.lo or d < self.lo else self.lo
            self.hi = d if d > self.hi else self.hi
        if len(self.buf) >= FLUSH_ROWS:
            self.flush()

    def flush(self):
        by = {}
        for r in self.buf:
            by.setdefault(month_of(day_of(r)), []).append(r)
        key_cols = tuple(titles(PATH, ["korea_date", "korea_hour"]))
        for mon, rows in by.items():
            t = Table(PATH)
            for r in rows:
                t.add([("심볼", self.sym)], r)
            rd = list(csv.reader(io.StringIO(t.to_bytes().decode("utf-8-sig"))))
            rel = f"US/{self.sym}/{self.sym}_{mon}_1분봉.csv"
            dest = os.path.join(self.out, "13_분봉", rel)
            self.pull(rel, dest)
            merge_save(dest, rd[0], rd[1:], key_cols)
        self.n += len(self.buf)
        self.buf = []


def walk(client, base, key, sink, stop, deadline, max_pages, st=None):
    """key 부터 과거로 쪽을 넘긴다. 돌려줌: (이유 end|stop|budget, 다음 열쇠, 쪽수)"""
    p = dict(base, tr_cont="1", tr_cont_key=key) if key else dict(base)
    pages = 0
    while True:
        for tries in range(6):  # 연결이 잠깐 끊기면 30초씩 쉬며 같은 쪽을 다시(12-07 AMZN 사고)
            try:
                d = client.request("GET", PATH, p)
                break
            except TransportError:
                if tries == 5:
                    raise
                time.sleep(RETRY_WAIT)
        page = d.get("data") or []
        pages += 1
        sink.add(page)
        nk = d.get("tr_cont_key", "")
        if st is not None and nk and str(d.get("tr_cont", "0")) == "1":
            st["key"] = nk
        if str(d.get("tr_cont", "0")) != "1" or not nk:
            return "end", "", pages
        if stop and page and stop(page):
            return "stop", nk, pages
        if time.time() > deadline or (max_pages and pages >= max_pages):
            return "budget", nk, pages
        p = dict(base, tr_cont="1", tr_cont_key=nk)


def run_symbol(client, sym, exch, st, out, deadline, max_pages=0, pull=pull_rclone):
    """한 종목. st 는 그 종목의 진행 기록(바뀐다). 돌려줌: 로그 한 줄."""
    base = {"mrkt_div_code": "OV", "mrkt_cls_code": exch, "iscd": sym, "dely_rltm_cls_code": "0", "hour_cls_code": "60"}
    sink = Sink(sym, out, pull)
    pages, how = 0, []
    try:
        if st.get("newest"):  # 1) 최근 → 이전에 받은 마지막 날을 지날 때까지
            prev = st["newest"]
            why, _, n = walk(client, base, "", sink, lambda pg: min(day_of(r) for r in pg if day_of(r)) < prev,
                             deadline, max_pages)
            pages += n
            how.append("최근 이어받기" if why != "budget" else "최근 이어받기 중단")
            if why == "end":
                st["full"], st["key"] = True, ""
            if sink.hi and why != "budget":
                st["newest"] = max(prev, sink.hi)
        if not st.get("full") and time.time() < deadline:  # 2) 먼 과거로
            why, nk, n = walk(client, base, st.get("key", ""), sink, None, deadline, max_pages, st)
            pages += n
            st["full"], st["key"] = (why == "end"), nk
            how.append("끝까지 받음" if why == "end" else "이어받기 열쇠 저장")
            if not st.get("newest") and sink.hi:
                st["newest"] = sink.hi
    finally:
        sink.flush()
        if sink.hi and not st.get("newest"):
            st["newest"] = sink.hi
    st["last_rows"] = sink.n
    if sink.lo:
        st["oldest"] = min(st.get("oldest") or sink.lo, sink.lo)
    return (f"{sym}({exch}): 줄 {sink.n} · 쪽 {pages} · 이번 {sink.lo or '-'}~{sink.hi or '-'} · "
            f"가장 먼 날 {st.get('oldest', '-')} · 최신 {st.get('newest', '-')} · {' / '.join(how) or '할 일 없음'}")


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="")
    ap.add_argument("--out", default="out")
    ap.add_argument("--state", default="minutes_state.json")
    ap.add_argument("--budget", type=float, default=280, help="분 — 넘으면 열쇠를 저장하고 멈춤")
    ap.add_argument("--max-pages", type=int, default=0, help="종목당 쪽 수 제한(시험용)")
    ap.add_argument("--threads", type=int, default=5)
    a = ap.parse_args(argv)
    syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()] or read_symbols()
    from .snapshot import targets
    exch = {}
    for i in range(3):
        try:
            exch = {c: e for c, _, _, e in targets("US")}
            break
        except OSError:
            if i == 2:
                raise
            time.sleep(20)
    c = Meritz(os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", ""),
               os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    state, lock = load_state(a.state), threading.Lock()
    deadline, bad, lines = time.time() + a.budget * 60, [], []

    def one(sym):
        if sym not in exch:
            bad.append(sym)
            lines.append(f"{sym}: 종목 목록에 없음")
            return
        st = dict(state.get(sym) or {})
        try:
            line = run_symbol(c, sym, exch[sym], st, a.out, deadline, a.max_pages)
        except (MeritzError, TransportError) as e:
            bad.append(sym)  # st 에는 받은 데까지의 열쇠가 남아 있어 다음 실행이 거기서 이어받는다
            line = f"{sym}: 오류 {getattr(e, 'code', type(e).__name__)} (받은 데까지는 저장)"
        with lock:
            state[sym] = st
            save_state(a.state, state)
            lines.append(line)
            print(line, flush=True)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, a.threads)) as ex:
        list(ex.map(one, syms))
    left = [s for s in syms if s in state and not state[s].get("full")]
    print(f"분봉 {len(syms)}종목 · 오류 {len(bad)} · 아직 끝까지 못 받은 종목 {len(left)} · {time.time() - t0:.0f}초")
    rows = sum((state.get(s) or {}).get("last_rows", 0) for s in syms if s in state)
    summary = {"시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "작업": "분봉", "시장": "US",
               "결과": "정상" if not bad else "오류(받은 데까지 저장·이어받기)", "걸린초": int(time.time() - t0),
               "호출": c.calls, "내용": f"{len(syms)}종목 · 줄 {rows} · 오류 {len(bad)}" + (f" · 이어받기 남음 {len(left)}" if left else "")}
    with open("SUMMARY.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False)
    with open("MIN_RESULT", "w", encoding="utf-8") as f:
        f.write(("오류 " + ",".join(bad) if bad else "정상") + (f" · 이어받기 남음 {','.join(left)}" if left else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
