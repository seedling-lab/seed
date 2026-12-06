"""종목별 역사 수집 — 과거분을 처음부터 받아 종목마다 한 파일(한글 CSV)로 드라이브에 쌓는다.

흐름(스트림)은 넷이고 동시에 돈다. 메리츠 한도는 API마다 따로라 서로 느려지지 않는다.
  kr_bars  국내 일봉   02_일봉/KR/{코드}_{이름}.csv      구분: KRX·수정 / KRX·원주가 / 통합·정규장 / NXT
  us_bars  미국 일봉   02_일봉/US/{심볼}.csv             구분: 수정 / 원주가   (메리츠는 2016년부터 줌)
  kr_flow  투자자·프로그램  03_투자자·프로그램/KR/{코드}_{이름}.csv  구분: 투자자 / 투자자상세 / 프로그램
  kr_fin   재무        04_재무/KR/{코드}_{이름}.csv      구분: {표}·{연간|분기}

이어받기: 끝낸 종목 코드를 드라이브 00_안내/진행/{스트림}.txt 에 적어 두고 다음 실행에서 건너뛴다.
시간 예산(--budget-min)이 지나면 새 종목을 시작하지 않고 정리한 뒤 끝낸다.
만든 파일은 몇 분마다 rclone 으로 드라이브에 옮긴다(작업 폴더에서는 지운다).

실행: python3 -m seed.history [--streams kr_bars,us_bars,kr_flow,kr_fin] [--budget-min 300] [--limit N] [--dest seed:seed자료]
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .meritz import Meritz, MeritzError, TransportError
from .snapshot import targets
from .table import Table

KST = timezone(timedelta(hours=9))
THIS_YEAR = datetime.now(KST).year
FIN = ["summary", "growth", "profitability", "valuation", "balance-sheet", "income-statement", "cash-flow", "stability"]
FIN_KO = {"summary": "요약", "growth": "성장성", "profitability": "수익성", "valuation": "가치", "balance-sheet": "재무상태표",
          "income-statement": "손익계산서", "cash-flow": "현금흐름", "stability": "안정성"}
DIRS = {"kr_bars": "02_일봉/KR", "us_bars": "02_일봉/US", "kr_flow": "03_투자자·프로그램/KR", "kr_fin": "04_재무/KR",
        "idx": "02_일봉/지수"}


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]+', "_", str(s or "").strip())
    return s[:40] or "_"


def rows_of(d):
    x = d.get("data")
    return [x] if isinstance(x, dict) else (x or [])


def unfetchable(stream, e):
    """12-02: 재무의 특수 코드(F7190000x 등)는 메리츠가 요청 형식부터 거절(IGW50004) — 다시 해도 같다.
    끝낸 것으로 쳐서 '남은 것 0' 이 되어 과거분 예약이 스스로 꺼지게 한다. 일봉·수급 등 다른 곳의 같은 오류는 일시 오류일 수 있어 다시 한다."""
    return stream == "kr_fin" and getattr(e, "code", "") == "IGW50004"


class Ctx:
    def __init__(self, client, out, log, deadline):
        self.c, self.out, self.log, self.deadline = client, out, log, deadline
        self.errors = {}
        self.skipped = 0  # 받을 수 없는 코드로 보고 건너뛴 종목 수(재무 IGW50004)
        self.lock = threading.Lock()

    def err(self, code):
        with self.lock:
            self.errors[code] = self.errors.get(code, 0) + 1

    def note(self, where, e):
        """오류 종류마다 처음 몇 번만 어디서 났는지 남긴다(값은 안 찍음)."""
        k = (where.split()[0], getattr(e, "code", ""))
        with self.lock:
            self._notes = getattr(self, "_notes", {})
            self._notes[k] = self._notes.get(k, 0) + 1
            first = self._notes[k] <= 3
        if first:
            self.log(f"  참고: {where} → {getattr(e, 'code', '')} {getattr(e, 'msg', '')[:60]}")

    def get(self, path, params, pages=5, stop=None):
        try:
            if pages > 1:
                return self.c.get_pages(path, params, max_pages=pages, stop=stop)
            return rows_of(self.c.request("GET", path, params))
        except (MeritzError, TransportError) as e:
            self.err(getattr(e, "code", type(e).__name__))
            raise

    def years_back(self, path, base, first, label, table, stop_empty=True):
        """올해부터 한 해씩 과거로. 자료가 나온 뒤 빈 해를 만나면 멈춘다."""
        seen = False
        for y in range(THIS_YEAR, first - 1, -1):
            lo, hi = f"{y}0101", f"{y}1231"

            def d(r):
                return str(r.get("date") or "").strip()

            def past(page):  # 그 해 1월까지 왔거나 과거로 넘어가면 다음 쪽은 안 받는다(보통 한 해가 한 쪽에 다 옴)
                ds = [d(r) for r in page if d(r).isdigit() and d(r) != "00000000"]
                return not ds or min(ds) <= f"{y}0131"
            rows = self.get(path, dict(base, **{"from": lo, "to": hi}), stop=past)
            rows = [r for r in rows if lo <= d(r) <= hi]  # 그 해 것만
            for r in rows:
                table.add([("구분", label)], r)
            if rows:
                seen = True
            elif seen and stop_empty:
                break
            elif not seen and y < THIS_YEAR - 1:
                break  # 올해·작년 모두 없으면 자료 없는 종목
        return seen

    def save(self, stream, fname, table):
        tmp = os.path.join(self.out, ".tmp", stream, fname)
        table.save(tmp)
        dst = os.path.join(self.out, "up", DIRS[stream], fname)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(tmp, dst)  # 다 쓴 파일만 올림 폴더로


def kr_bars(x, it):
    code, name = it[0], it[1]
    t = Table("/market/v1/candles/days")
    p = "/market/v1/candles/days"
    x.years_back(p, {"mrkt_div_code": "J", "iscd": code, "mod_stpr_cls_code": "0"}, 1975, "KRX·수정", t)
    x.years_back(p, {"mrkt_div_code": "J", "iscd": code, "mod_stpr_cls_code": "1"}, 1975, "KRX·원주가", t)
    # 통합·NXT 는 NXT 에 없는 종목이면 오류가 날 수 있어 없는 것으로 친다
    for base, label in (({"mrkt_div_code": "TJ", "iscd": code, "exch_use_yn": "Y"}, "통합·정규장"),
                        ({"mrkt_div_code": "NJ", "iscd": code}, "NXT")):
        try:
            x.years_back(p, base, 2025, label, t)
        except MeritzError as e:
            x.note(f"kr_bars {label} {code}", e)
    return f"{code}_{safe_name(name)}.csv", t


def us_bars(x, it):
    sym, exch = it[0], it[3]
    t = Table("/market/v1/overseas/candles/days")
    p = "/market/v1/overseas/candles/days"
    for mod, label in (("0", "수정"), ("1", "원주가")):
        x.years_back(p, {"mrkt_div_code": "OV", "mrkt_cls_code": exch, "iscd": sym, "dely_rltm_cls_code": "0",
                         "mod_stpr_cls_code": mod}, 2016, label, t)
    return f"{safe_name(sym)}.csv", t


def kr_flow(x, it):
    code, name = it[0], it[1]
    a = Table("/market/v1/investors")
    x.years_back("/market/v1/investors", {"mrkt_div_code": "J", "iscd": code}, 1995, "투자자", a)
    b = Table("/market/v1/investors/detail")
    x.years_back("/market/v1/investors/detail", {"mrkt_div_code": "J", "iscd": code}, 2005, "투자자상세", b)
    c = Table("/market/v1/program-trading/days")
    x.years_back("/market/v1/program-trading/days", {"mrkt_div_code": "J", "iscd": code}, 1995, "프로그램", c)
    return f"{code}_{safe_name(name)}.csv", [a, b, c]


def kr_fin(x, it):
    code, name = it[0], it[1]
    tabs = []
    for f in FIN:
        t = Table(f"/market/v1/financials/{f}")
        for j, jn in (("1", "연간"), ("2", "분기")):
            for r in x.get(f"/market/v1/financials/{f}", {"shrn_iscd": "A" + code, "job_cls_code": j}, pages=1):
                t.add([("구분", f"{FIN_KO[f]}·{jn}")], r)
        tabs.append(t)
    return f"{code}_{safe_name(name)}.csv", tabs


def idx_bars(x, it):
    """지수 일봉. 국내는 연속조회로 끝까지(코스피 1980~), 해외는 한 해씩(2005~)."""
    code, kind = it[0], it[3]
    if kind == "KR":
        t = Table("/market/v1/index/candles/days")
        rows = x.get("/market/v1/index/candles/days", {"iscd": code, "period_cls_code": "D"}, pages=400)
        seen = set()
        for r in rows:
            d = str(r.get("date") or "").strip()
            if d and d != "00000000" and d not in seen:
                seen.add(d)
                t.add([("지수코드", code)], r)
    else:
        t = Table("/market/v1/overseas/index/candles/days")
        tmp = Table("/market/v1/overseas/index/candles/days")
        x.years_back("/market/v1/overseas/index/candles/days", {"iscd": code, "period_cls_code": "D"}, 1990, code, tmp)
        for base, r in tmp.rows:
            t.add([("지수코드", code)], r)
    return f"{safe_name(code.replace('@', '_'))}.csv", t


def idx_targets():
    from .daily import KR_INDEX, US_INDEX
    return [(c, "", "", "KR") for c in KR_INDEX] + [(c, "", "", "US") for c in US_INDEX]


STREAMS = {"kr_bars": ("KR", kr_bars), "us_bars": ("US", us_bars), "kr_flow": ("KR", kr_flow), "kr_fin": ("KR", kr_fin),
           "idx": ("IDX", idx_bars)}


class Multi:
    """열이 다른 표 여러 개를 한 CSV 로(열은 합집합, 빈칸 허용)."""

    def __init__(self, tabs):
        self.tabs = [t for t in tabs if len(t)]

    def __len__(self):
        return sum(len(t) for t in self.tabs)

    def save(self, path):
        import csv
        import io
        heads, recs = [], []
        for t in self.tabs:
            text = t.to_bytes().decode("utf-8-sig")
            r = list(csv.reader(io.StringIO(text)))
            h = r[0]
            for name in h:
                if name not in heads:
                    heads.append(name)
            recs += [dict(zip(h, row)) for row in r[1:]]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(heads)
        for rec in recs:
            w.writerow([rec.get(h, "") for h in heads])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(("﻿" + buf.getvalue()).encode("utf-8"))


class Progress:
    """드라이브 00_안내/진행/{스트림}.txt — 끝낸 종목 코드 목록."""

    def __init__(self, dest, out, stream, log):
        self.remote = f"{dest}/00_안내/진행/{stream}_v2.txt"
        self.local = os.path.join(out, "up", "00_안내", "진행", f"{stream}_v2.txt")
        self.done, self.lock = set(), threading.Lock()
        if dest:
            r = subprocess.run(["rclone", "cat", self.remote], capture_output=True, text=True)
            if r.returncode == 0:
                self.done = {ln.strip() for ln in r.stdout.splitlines() if ln.strip()}
        log(f"{stream}: 이미 끝낸 종목 {len(self.done)}")

    def add(self, code):
        with self.lock:
            self.done.add(code)

    def write(self):
        with self.lock:
            os.makedirs(os.path.dirname(self.local), exist_ok=True)
            with open(self.local + ".part", "w") as f:
                f.write("\n".join(sorted(self.done)) + "\n")
            os.replace(self.local + ".part", self.local)


class Uploader(threading.Thread):
    def __init__(self, out, dest, progs, log, every=300):
        super().__init__(daemon=True)
        self.out, self.dest, self.progs, self.log, self.every = out, dest, progs, log, every
        self.stop_ev = threading.Event()
        self.moved = 0

    def flush(self):
        for p in self.progs:
            p.write()
        up = os.path.join(self.out, "up")
        if not self.dest:
            return
        n = sum(len(fs) for _, _, fs in os.walk(up))
        r = subprocess.run(["rclone", "move", up, self.dest, "--transfers", "8", "--checkers", "8",
                            "--drive-pacer-min-sleep", "10ms", "--retries", "5"], capture_output=True, text=True)
        if r.returncode != 0:
            self.log(f"  올리기 오류: {r.stderr.strip().splitlines()[-1:] if r.stderr else r.returncode}")
        else:
            self.moved += n

    def run(self):
        while not self.stop_ev.wait(self.every):
            self.flush()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--streams", default="kr_bars,us_bars,kr_flow,kr_fin")
    ap.add_argument("--budget-min", type=float, default=300)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--codes", default="", help="시험용: 이 코드만(쉼표로)")
    ap.add_argument("--threads", type=int, default=10, help="스트림마다 동시 종목 수")
    ap.add_argument("--out", default="hist_out")
    ap.add_argument("--dest", default="seed:seed자료", help="rclone 목적지. 빈 값이면 올리지 않음")
    a = ap.parse_args(argv)
    key, secret = os.environ.get("MERITZ_APP_KEY", ""), os.environ.get("MERITZ_APP_SECRET", "")
    if not key or not secret:
        raise SystemExit("MERITZ_APP_KEY / MERITZ_APP_SECRET 가 없습니다")
    log = lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True)  # noqa: E731
    c = Meritz(key, secret, os.environ.get("MERITZ_MAC") or "D6501F6181DD", min_interval=0.105)
    c.token()
    t0 = time.time()
    x = Ctx(c, a.out, log, t0 + a.budget_min * 60)
    shutil.rmtree(os.path.join(a.out, ".tmp"), ignore_errors=True)

    names = [s for s in a.streams.split(",") if s]
    if not names:
        log("받을 스트림 없음")
        return 0
    lists = {}
    for s in names:
        m = STREAMS[s][0]
        if m not in lists:
            lists[m] = idx_targets() if m == "IDX" else targets(m)
    progs = {s: Progress(a.dest, a.out, s, log) for s in names}
    up = Uploader(a.out, a.dest, list(progs.values()), log)
    up.start()
    stats = {s: [0, 0] for s in names}  # [종목, 행]

    def run_stream(s):
        m, fn = STREAMS[s]
        todo = [it for it in lists[m] if it[0] not in progs[s].done]
        if a.codes:
            todo = [it for it in todo if it[0] in a.codes.split(",")]
        if a.limit:
            todo = todo[: a.limit]
        log(f"{s}: 남은 종목 {len(todo)}")

        def one(it):
            if time.time() > x.deadline:
                return
            try:
                fname, t = fn(x, it)
            except (MeritzError, TransportError) as e:
                x.note(f"{s} {it[0]}", e)
                if unfetchable(s, e):
                    progs[s].add(it[0])
                    with x.lock:
                        x.skipped += 1
                    return
                return  # 다음 실행에서 다시
            except Exception as e:  # 12-01: 예상 못 한 오류 한 종목 때문에 전체가 멈추지 않게
                x.note(f"{s} {it[0]} {type(e).__name__}", e)
                return
            tab = Multi(t) if isinstance(t, list) else t
            if len(tab):
                x.save(s, fname, tab)
            progs[s].add(it[0])
            with x.lock:
                stats[s][0] += 1
                stats[s][1] += len(tab)
                if stats[s][0] % 200 == 0:
                    log(f"{s}: {stats[s][0]}종목 · {stats[s][1]}행 · 호출 {c.calls}")

        with ThreadPoolExecutor(max_workers=a.threads) as ex:
            list(ex.map(one, todo))
        left = len([it for it in lists[m] if it[0] not in progs[s].done])
        log(f"{s}: 이번 {stats[s][0]}종목 · {stats[s][1]}행 · 남은 {left}")
        return left

    with ThreadPoolExecutor(max_workers=len(names)) as ex:
        lefts = dict(zip(names, ex.map(run_stream, names)))
    up.stop_ev.set()
    up.join(timeout=5)
    up.flush()
    log(f"끝: {time.time() - t0:.0f}초 · 호출 {c.calls} · 한도걸림 {c.rate_limited} · 오류 {x.errors or '없음'} · 남은 {lefts}")
    log("API별 호출: " + ", ".join(f"{k.split('/v1/')[-1]} {v}" for k, v in sorted(c.by_path.items(), key=lambda kv: -kv[1])))
    with open("HIST_LEFT", "w") as f:
        f.write(str(sum(lefts.values())))
    import json
    left = sum(lefts.values())
    bad = {k: v for k, v in x.errors.items() if k not in ("IGW50002", "EGW00200")}
    if x.skipped:
        log(f"받을 수 없는 코드 건너뜀(재무 IGW50004): {x.skipped}종목")
        if "IGW50004" in bad:  # 건너뛴 만큼은 예상한 오류라 경고로 세지 않는다
            bad["IGW50004"] -= x.skipped
            if bad["IGW50004"] <= 0:
                del bad["IGW50004"]
    with open("SUMMARY.json", "w", encoding="utf-8") as f:
        json.dump({"시각": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "작업": "과거분", "시장": "", "거래일": "",
                   "결과": "완료" if left == 0 else "진행중", "걸린초": round(time.time() - t0), "호출": c.calls,
                   "내용": "이번 " + " · ".join(f"{k} {v[0]}종목" for k, v in stats.items())
                   + " / 남은 " + " · ".join(f"{k} {v}" for k, v in lefts.items())
                   + (f" / 오류 {bad}" if bad else "")}, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
