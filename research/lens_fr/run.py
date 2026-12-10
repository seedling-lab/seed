"""구동기: 단위를 순서대로, 각각 별도 프로세스·메모리 감시·영구 저장하며 진행한다. 완료된 단위는 다시 계산하지 않는다.
사용: python -m research.lens_fr.run [--only 단위,단위] [--kill-after 단위]
환경: LENS_REMOTE(체크포인트 원격 경로) LENS_LIMIT(소표본 종목수) LENS_ONLY_IDS LENS_WORK LENS_RAW
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.getcwd())
from research.lens_fr import ckpt, monitor  # noqa: E402

WORK = os.environ.get("LENS_WORK", "work")
RAW = os.environ.get("LENS_RAW", "d")
LIMIT = int(os.environ.get("LENS_LIMIT", "0"))
SRC = "seed:seed자료"
EVENTS = []

UNITS = [("prep", []), ("ind_price", ["prep"]), ("ind_flow", ["prep"]), ("ind_fin", ["prep"]), ("exist", ["prep"]),
         ("screen", ["ind_price", "ind_flow", "ind_fin"]), ("final", ["screen"]), ("bands", ["final"]), ("outputs", ["final", "bands", "screen"])]
OPTIONAL = {"exist"}          # 실패해도 나머지는 계속(해당 영역은 보류로 기록)
LOG = os.path.join(WORK, "run_events.log")


def ev(msg):
    s = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(s, flush=True)
    os.makedirs(WORK, exist_ok=True)
    open(LOG, "a", encoding="utf-8").write(s + "\n")
    EVENTS.append(s)


# ───────── 원천 자료(고정 목록·크기 검증) ─────────
def fetch(path, local, files_from=None, include=None):
    """원천을 필요한 만큼만 받고, 목록의 크기와 대조한다. 실패는 그대로 오류."""
    os.makedirs(local, exist_ok=True)
    lj = json.loads(ckpt.sh(["rclone", "lsjson", "-R", "--files-only", f"{SRC}/{path}"] + (["--include", include] if include else [])))
    want = {x["Path"]: x["Size"] for x in lj}
    if files_from is not None:
        want = {k: v for k, v in want.items() if k in files_from}
    need = [k for k, v in want.items() if not (os.path.exists(os.path.join(local, k)) and os.path.getsize(os.path.join(local, k)) == v)]
    if need:
        lst = "/tmp/fetch_list.txt"
        open(lst, "w", encoding="utf-8").write("\n".join(need) + "\n")
        ckpt.sh(["rclone", "copy", f"{SRC}/{path}", local, "--files-from", lst, "--transfers", "16", "--checkers", "16", "--retries", "5", "--low-level-retries", "20"], tries=3, base=10)
    bad = [k for k, v in want.items() if not (os.path.exists(os.path.join(local, k)) and os.path.getsize(os.path.join(local, k)) == v)]
    if bad:
        raise RuntimeError(f"원천 내려받기 검증 실패 {path}: {len(bad)}개 (예: {bad[:2]})")
    h = hashlib.sha256(json.dumps(sorted(want.items()), ensure_ascii=False).encode()).hexdigest()
    ev(f"원천 {path}: {len(want)}개 (새로 받음 {len(need)}) 목록해시 {h[:12]}")
    return {"files": len(want), "bytes": sum(want.values()), "listing_sha256": h, "downloaded": len(need)}


def fetch_for(unit):
    inp = {}
    if unit == "prep":
        names = None
        for d in ("02_일봉/KR", "03_투자자·프로그램/KR", "04_재무/KR"):
            ff = None
            if LIMIT:
                lf = json.loads(ckpt.sh(["rclone", "lsjson", "--files-only", f"{SRC}/{d}"]))
                ff = set(x["Path"] for x in sorted(lf, key=lambda x: x["Path"])[:LIMIT])
            inp[d] = fetch(d, f"{RAW}/{d}", ff)
        inp["07_공시/KR"] = fetch("07_공시/KR", f"{RAW}/07_공시/KR")
        inp["15_KRX"] = fetch("15_KRX", f"{RAW}/15_KRX")
        inp["종목정보"] = fetch("12_퀀트", f"{RAW}/12_퀀트", include="종목정보_KR.csv")
        inp["idx"] = fetch_idx()
    elif unit == "exist":
        inp["panel"] = fetch("12_퀀트", f"{RAW}/12_퀀트", include="{패널_KR.parquet,종목정보_KR.csv}")
        inp["old"] = fetch("12_퀀트/표본외검증_KR", f"{RAW}/12_퀀트/표본외검증_KR")
        ff = None
        if LIMIT:
            lf = json.loads(ckpt.sh(["rclone", "lsjson", "--files-only", f"{SRC}/04_재무/KR"]))
            ff = set(x["Path"] for x in sorted(lf, key=lambda x: x["Path"])[:LIMIT])
        inp["04_재무/KR"] = fetch("04_재무/KR", f"{RAW}/04_재무/KR", ff)
        inp["idx"] = fetch_idx()
    return inp


def fetch_idx():
    for y in ("2026", "2025"):
        try:
            lf = json.loads(ckpt.sh(["rclone", "lsjson", "--files-only", f"{SRC}/05_시장/지수/{y}", "--include", "*_국내지수.csv"]))
        except FileNotFoundError:
            continue
        if lf:
            f = sorted(x["Path"] for x in lf)[-1]
            os.makedirs(f"{RAW}/idx", exist_ok=True)
            ckpt.sh(["rclone", "copyto", f"{SRC}/05_시장/지수/{y}/{f}", f"{RAW}/idx/idx.csv"])
            return {"file": f, "size": os.path.getsize(f"{RAW}/idx/idx.csv")}
    raise RuntimeError("업종지수 파일을 찾지 못함")


# ───────── 단위별 로컬 배치(저장 단위 ↔ work 폴더) ─────────
def stage_dir(unit):
    return f"{WORK}/stage_{unit}"


def link_stage(unit):
    """ind_* 단계 산출물을 work/rows·work/meta 로 연결."""
    for sub in ("rows", "meta"):
        s = f"{stage_dir(unit)}/{sub}"
        if os.path.isdir(s):
            os.makedirs(f"{WORK}/{sub}", exist_ok=True)
            for f in os.listdir(s):
                dst = f"{WORK}/{sub}/{f}"
                if not os.path.exists(dst):
                    os.link(f"{s}/{f}", dst)


def local_ready(unit):
    return {"prep": os.path.exists(f"{WORK}/prep/prep_info.json"),
            "exist": os.path.exists(f"{WORK}/out/exist/exist_rows.pkl"),
            "screen": os.path.exists(f"{WORK}/out/screen/단일지표_선별.csv"),
            "final": os.path.exists(f"{WORK}/out/final/models.json"),
            "bands": os.path.exists(f"{WORK}/out/bands/가격대_상세.csv"),
            "outputs": os.path.isdir(f"{WORK}/out/outputs") and bool(os.listdir(f"{WORK}/out/outputs"))}.get(unit, os.path.isdir(stage_dir(unit)))


def ensure_local(unit):
    """이미 완료된 단위의 산출물을 이 러너에 복원(없을 때만)."""
    if local_ready(unit) and unit.startswith("ind_"):
        link_stage(unit)
        return None
    if local_ready(unit):
        return None
    if unit == "prep":
        d = f"{WORK}/prep"
    elif unit.startswith("ind_"):
        d = stage_dir(unit)
    else:
        d = f"{WORK}/out/{unit}"
    man, n = ckpt.restore(unit, d)
    if unit.startswith("ind_"):
        link_stage(unit)
    ev(f"복원 {unit}: 새로 받은 파일 {n}개")
    return man


def package(unit):
    """저장할 폴더를 정한다."""
    if unit == "prep":
        return f"{WORK}/prep"
    if unit.startswith("ind_"):
        dom = unit[4:]
        st = stage_dir(unit)
        shutil.rmtree(st, ignore_errors=True)
        os.makedirs(f"{st}/rows", exist_ok=True)
        os.makedirs(f"{st}/meta", exist_ok=True)
        n = 0
        for f in os.listdir(f"{WORK}/meta"):
            m = json.load(open(f"{WORK}/meta/{f}", encoding="utf-8"))
            if m.get("domain") == dom:
                iid = f[:-5]
                os.link(f"{WORK}/rows/{iid}.npz", f"{st}/rows/{iid}.npz")
                os.link(f"{WORK}/meta/{f}", f"{st}/meta/{f}")
                n += 1
        return st
    return f"{WORK}/out/{unit}"


def run_unit(unit, deps):
    man = ckpt.remote_manifest(unit)
    if man is not None:
        ev(f"SKIP {unit}: 완료 manifest 있음({man.get('saved_at')}, 커밋 {str(man.get('commit'))[:8]}) — 다시 계산하지 않음")
        return "skipped"
    for d in deps:
        if ckpt.remote_manifest(d) is None:
            if d in OPTIONAL:
                continue
            ev(f"BLOCKED {unit}: 선행 {d} 미완료")
            return "blocked"
    for d in deps:
        if ckpt.remote_manifest(d) is not None:
            ensure_local(d)
    if unit == "final" and ckpt.remote_manifest("exist") is not None:
        ensure_local("exist")
    if unit in ("bands", "outputs", "final"):
        for d in ("exist",):
            if ckpt.remote_manifest(d) is not None:
                ensure_local(d)
    inp = fetch_for(unit)
    env = dict(os.environ, LENS_WORK=WORK, LENS_RAW=RAW, PYTHONUNBUFFERED="1")
    res = None
    for attempt in (1, 2):
        ev(f"RUN {unit} (시도 {attempt}) 한도 {monitor.report()['cgroup_mem_limit_gb']}GB")
        res = monitor.run_child([sys.executable, "-u", "-m", "research.lens_fr.unit_main", unit], env=env)
        try:
            rr = json.load(open(f"{WORK}/result_{unit}.json", encoding="utf-8")) if res["rc"] == 0 else {}
        except OSError:
            rr = {}
        res["peak_rss_gb"] = max(res["peak_rss_gb"], rr.get("peak_self_gb", 0))
        ev(f"END {unit}: rc={res['rc']} peak_rss={res['peak_rss_gb']}GB cgroup_peak={res['cgroup_peak_gb']}GB {res['seconds']}초 killed={res['killed_for_memory']}")
        if res["rc"] == 0:
            break
        if res["killed_for_memory"]:
            ev(f"FAIL {unit}: 메모리 한도 접근으로 중단(재시도해도 같은 조건이라 반복하지 않음)")
            return "failed_memory"
        time.sleep(15)
    if res["rc"] != 0:
        return "failed"
    r = json.load(open(f"{WORK}/result_{unit}.json", encoding="utf-8"))
    pk = package(unit)
    if unit == "exist":
        pass
    try:
        os.remove(f"{WORK}/result_{unit}.json")
    except OSError:
        pass
    meta = {"inputs": inp, "result": r, "resource": res, "deps": {d: (ckpt.remote_manifest(d) or {}).get("saved_at") for d in deps}}
    man = ckpt.publish(unit, pk, meta)
    ev(f"SAVED {unit}: 파일 {len(man['files'])}개, 원격 검증 완료")
    return "done"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--kill-after", default="")
    a = ap.parse_args()
    only = set(x for x in a.only.split(",") if x)
    ev(f"시작: 원격={ckpt.REMOTE_ROOT} 소표본={LIMIT} 자원={monitor.report(WORK if os.path.isdir(WORK) else '.')}")
    status = {}
    for unit, deps in UNITS:
        if only and unit not in only:
            continue
        try:
            status[unit] = run_unit(unit, deps)
        except Exception as e:  # noqa: BLE001
            ev(f"ERROR {unit}: {type(e).__name__}: {str(e)[:300]}")
            status[unit] = "error"
        if a.kill_after == unit and status[unit] == "done":
            ev(f"의도 종료(시험): {unit} 저장 직후")
            os._exit(99)
    ev(f"요약: {status}")
    json.dump(status, open(f"{WORK}/run_status.json", "w"), ensure_ascii=False)
    bad = [u for u, s in status.items() if s in ("failed", "failed_memory", "error") and u not in OPTIONAL]
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
