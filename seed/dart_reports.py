"""사업·반기·분기보고서 원문 수집(최근 3개년) — 접수번호별 원문 XML 묶음(tar) 을 Zstd 19 로 무손실 압축해 드라이브에 둔다.

저장: seed자료/14_DART/원문/{종목코드}/{접수번호}.tar.zst  (DART 원문 ZIP 안 파일 구성·이름 그대로 tar 로 묶음)
색인: seed자료/14_DART/원문/색인.csv  (접수번호·종목코드·고유번호·보고서종류·사업연도·접수일·정정여부·원문링크·파일 수·크기·압축 크기·확인)
진행: seed자료/00_안내/진행/dartreports_v1.txt  ('doc\\t접수번호' 한 줄씩 → 이어받기, 같은 접수번호는 다시 받지 않음)
범위: 상장사(코스피·코스닥), 접수일 2023-12-01 이후 사업·반기·분기보고서(정정 포함). 원문에 있는 내용은 다른 API로 다시 받지 않는다.
로그에는 건수·크기·상태코드만 찍는다(회사명·값 없음)."""
import argparse, csv, hashlib, io, json, os, re, subprocess, sys, tarfile, time, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import zstandard

from seed.dart_data import (Api, DEST, KST, Quota, fetch_corpcodes, parse_period, read_csv_text, rclone_cat, recent_filings, ymd)

FROM_DE = "20231201"
ROOT = "14_DART/원문"
IDX = f"{ROOT}/색인.csv"
PROG = "00_안내/진행/dartreports_v1.txt"
LINK = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo="
KINDS = ("사업보고서", "반기보고서", "분기보고서")
IDX_COLS = ["접수번호", "종목코드", "고유번호", "보고서명", "보고서종류", "사업연도", "보고서코드", "접수일", "정정여부", "원문링크", "파일수", "원문크기", "압축크기", "무결성", "수집일"]


def kind_of(nm):
    n = re.sub(r"\s+", "", nm or "")
    for k in KINDS:
        if k in n:
            return k
    return ""


def correction(nm):
    m = re.match(r"\[(기재정정|첨부정정|첨부추가|자료정정|연장결정|발행조건확정|정정명령부과|정정제출요구)\]", re.sub(r"\s+", "", nm or ""))
    return m.group(1) if m else ""


def pack(zbytes, level=19):
    """DART 원문 ZIP → (tar.zst 바이트, 파일 수, 원문 바이트 합, 무결성 OK). 파일 이름·순서·내용 그대로."""
    z = zipfile.ZipFile(io.BytesIO(zbytes))
    bio = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=bio, mode="w") as t:
        for zi in z.infolist():
            data = z.read(zi)
            total += len(data)
            ti = tarfile.TarInfo(zi.filename)
            ti.size, ti.mtime = len(data), 0
            t.addfile(ti, io.BytesIO(data))
    raw = bio.getvalue()
    comp = zstandard.ZstdCompressor(level=level).compress(raw)
    ok = hashlib.sha256(zstandard.ZstdDecompressor().decompress(comp)).digest() == hashlib.sha256(raw).digest()
    return comp, len(z.infolist()), total, ok


def target_codes(cm):
    """코스피(Y)·코스닥(K) 상장사만. 기업개황(드라이브)에 법인구분이 있으면 그걸로 거른다."""
    txt = rclone_cat(f"{DEST}/14_DART/기업/개황.csv")
    cls = {}
    for r in read_csv_text(txt) if txt else []:
        cls[(r.get("종목코드") or "").strip()] = (r.get("법인구분") or "").strip()
    if not cls:
        return sorted(cm)
    return sorted(c for c in cm if cls.get(c) in ("Y", "K"))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["auto", "relist"], help="auto=미수집 회사+최근 공시 / relist=전 회사 목록 다시 확인(누락 점검)")
    ap.add_argument("--out", default="dart_reports_out")
    ap.add_argument("--max-calls", type=int, default=7500)
    ap.add_argument("--budget-min", type=float, default=100)
    ap.add_argument("--gap", type=float, default=0.2)
    ap.add_argument("--only", default="")
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--level", type=int, default=19)
    ap.add_argument("--local", action="store_true")
    a = ap.parse_args(argv)
    key = os.environ.get("DART_API_KEY", "").strip()
    if not key:
        print("DART_API_KEY 없음"); return 1
    log = lambda s: print(time.strftime("%H:%M:%S ") + s, flush=True)  # noqa: E731
    api = Api(key, gap=a.gap, max_calls=a.max_calls)
    today_d = datetime.now(KST).date()
    today = today_d.strftime("%Y-%m-%d")
    deadline = time.time() + a.budget_min * 60
    cm = fetch_corpcodes(api)
    codes = [c for c in target_codes(cm)]
    if a.only:
        codes = [c for c in codes if c in set(a.only.split(","))]
    log(f"대상 회사 {len(codes)}개")

    # 진행·색인 읽기
    ptxt = None if a.local else rclone_cat(f"{DEST}/{PROG}")
    done = {ln.strip() for ln in (ptxt or "").splitlines() if ln.strip()}
    itxt = None if a.local else rclone_cat(f"{DEST}/{IDX}")
    index = {r["접수번호"]: r for r in (read_csv_text(itxt) if itxt else [])}
    listed = {d[5:] for d in done if d.startswith("list\t")}  # 목록을 끝낸 회사

    # 최근 공시에서 새 정기보고서를 낸 회사는 목록을 다시 본다
    fresh = set()
    if a.mode == "auto" and not a.local:
        per, _, _ = recent_filings(DEST, today_d, a.days)
        fresh = {sc for sc, _, _ in per if sc in cm}
    if a.mode == "relist":
        queue = list(codes)
    else:
        queue = [c for c in codes if c in fresh] + [c for c in codes if c not in listed and c not in fresh]
    log(f"처리할 회사 {len(queue)}개 (최근 공시 {len(fresh & set(codes))}, 아직 목록 안 본 {len([c for c in codes if c not in listed])})")

    out_docs = os.path.join(a.out, ROOT)
    os.makedirs(out_docs, exist_ok=True)
    stat = {"회사": 0, "목록호출": 0, "새원문": 0, "이미있음": 0, "실패": 0, "무결성실패": 0, "압축전": 0, "압축후": 0, "정정": 0}
    kinds = {}
    pending_files = []

    def flush(tag=""):
        os.makedirs(os.path.join(a.out, os.path.dirname(PROG)), exist_ok=True)
        with open(os.path.join(a.out, PROG), "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(done)) + "\n")
        rows = [index[k] for k in sorted(index, key=lambda k: (index[k]["종목코드"], index[k]["접수일"], k))]
        with open(os.path.join(a.out, IDX), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=IDX_COLS, extrasaction="ignore")
            w.writeheader(); w.writerows(rows)
        if not a.local:
            r = subprocess.run(["rclone", "copy", a.out, DEST, "--transfers", "8", "--retries", "5"], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError("드라이브 올리기 실패")
            for p in pending_files:  # 올린 뒤 로컬에서 지움(디스크 절약)
                try:
                    os.remove(p)
                except OSError:
                    pass
        pending_files.clear()
        log(f"  저장·올림{tag} (호출 {api.calls}, 새 원문 {stat['새원문']})")

    BATCH = 12
    try:
        for i in range(0, len(queue), BATCH):
            if time.time() > deadline:
                log("  시간 예산에 닿아 멈춤 — 다음 실행에서 이어감"); break
            batch = queue[i:i + BATCH]
            if api.calls + len(batch) * 14 > api.max_calls:
                log("  호출 한도에 닿아 멈춤 — 다음 실행에서 이어감"); break
            reqs = [("list.json", dict(corp_code=cm[c]["고유번호"], bgn_de=FROM_DE, end_de=today_d.strftime("%Y%m%d"), pblntf_ty="A", page_count="100")) for c in batch]
            api.prefetch(reqs, workers=12)
            todo = []   # (code, rcept, nm, dt)
            for c, rq in zip(batch, reqs):
                try:
                    st, rows, _ = api.json(rq[0], **rq[1])
                except Quota:
                    raise
                except Exception:  # noqa: BLE001
                    stat["실패"] += 1; continue
                stat["목록호출"] += 1
                if st not in ("000", "013"):
                    stat["실패"] += 1; continue
                for r in rows:
                    nm = r.get("report_nm", "")
                    k = kind_of(nm)
                    if not k:
                        continue
                    rc = r.get("rcept_no", "")
                    if f"doc\t{rc}" in done:
                        stat["이미있음"] += 1; continue
                    todo.append((c, rc, nm, r.get("rcept_dt", "")))
                done.add(f"list\t{c}")
            # 원문 받기(동시) → 압축(스레드)
            dreqs = [("document.xml", dict(rcept_no=t[1])) for t in todo]
            api.prefetch(dreqs, workers=12)

            def work(t):
                c, rc, nm, dt = t
                try:
                    b = api.raw("document.xml", rcept_no=rc)
                except Quota:
                    return t, "QUOTA", None
                except Exception as e:  # noqa: BLE001
                    return t, "ERR:" + type(e).__name__, None
                if not b[:2] == b"PK":
                    try:
                        d = json.loads(b.decode("utf-8")); return t, "ST:" + str(d.get("status")), None
                    except Exception:  # noqa: BLE001
                        return t, "NOTZIP", None
                try:
                    return t, "OK", pack(b, a.level) + (len(b),)
                except Exception as e:  # noqa: BLE001
                    return t, "PACK:" + type(e).__name__, None
            # api.raw 은 캐시를 꺼내므로 순서대로 한 번씩만 호출
            results = []
            with ThreadPoolExecutor(max_workers=3) as ex:
                results = list(ex.map(work, todo))
            for t, st, res in results:
                c, rc, nm, dt = t
                if st == "QUOTA":
                    raise Quota("DART 하루 한도")
                if st != "OK":
                    stat["실패"] += 1; kinds["실패:" + st] = kinds.get("실패:" + st, 0) + 1
                    continue
                comp, nfiles, total, ok, zlen = res
                if not ok:
                    stat["무결성실패"] += 1; continue
                d = os.path.join(out_docs, c)
                os.makedirs(d, exist_ok=True)
                fp = os.path.join(d, f"{rc}.tar.zst")
                with open(fp, "wb") as f:
                    f.write(comp)
                pending_files.append(fp)
                py = parse_period(nm)
                index[rc] = {"접수번호": rc, "종목코드": c, "고유번호": cm[c]["고유번호"], "보고서명": nm, "보고서종류": kind_of(nm),
                             "사업연도": py[0][0] if py else "", "보고서코드": py[0][1] if py else "", "접수일": ymd(dt), "정정여부": correction(nm),
                             "원문링크": LINK + rc, "파일수": nfiles, "원문크기": total, "압축크기": len(comp), "무결성": "OK", "수집일": today}
                done.add(f"doc\t{rc}")
                stat["새원문"] += 1; stat["압축전"] += total; stat["압축후"] += len(comp)
                if correction(nm):
                    stat["정정"] += 1
                kinds[kind_of(nm)] = kinds.get(kind_of(nm), 0) + 1
            stat["회사"] += len(batch)
            if (i // BATCH) % 5 == 4:
                flush(" (중간)")
    except Quota as e:
        log(f"  멈춤: {e}")
    finally:
        flush(" (마지막)")
    left = len([c for c in codes if f"list\t{c}" not in done])
    stat["남은회사"] = left
    stat["상태코드"] = api.status
    stat["종류별(이번 실행)"] = kinds
    stat["실행호출"] = api.calls
    stat["압축전MiB"] = round(stat.pop("압축전") / 1048576, 1)
    stat["압축후MiB"] = round(stat.pop("압축후") / 1048576, 1)
    log("요약 " + json.dumps(stat, ensure_ascii=False))
    with open("DART_REPORTS_LEFT", "w") as f:
        f.write(str(left))
    return 0


if __name__ == "__main__":
    sys.exit(main())
