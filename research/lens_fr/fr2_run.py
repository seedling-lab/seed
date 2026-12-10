"""FR2 구동기: 03 체크포인트(읽기 전용)를 복원하고, 보완 단위(fr2_q → fr2_cmp → fr2_px)를 별도 프로세스·메모리 감시·영구 저장(ckpt_fr2)으로 실행한다.
03 체크포인트는 덮어쓰지 않는다. 완료된 FR2 단위는 다시 계산하지 않는다."""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from research.lens_fr import ckpt, monitor, run  # noqa: E402

OLD = "seed:리서치자료/LENS_FR/ckpt"
NEW = "seed:리서치자료/LENS_FR/ckpt_fr2"
NEED = ["prep", "ind_price", "ind_flow", "ind_fin", "exist", "screen", "final"]
UN = ["fr2_q", "fr2_cmp", "fr2_px"]
WORK = run.WORK


def main():
    only = set(x for x in os.environ.get("FR2_ONLY", "").split(",") if x)
    os.makedirs(WORK, exist_ok=True)
    run.ev(f"FR2 시작 자원={monitor.report()}")
    ckpt.REMOTE_ROOT = OLD
    ins = {}
    for u in NEED:
        man = ckpt.remote_manifest(u)
        if man is None:
            run.ev(f"BLOCKED: 03 단위 {u} 완료 manifest 없음")
            sys.exit(2)
        run.ensure_local(u)
        ins[u] = {"saved_at": man.get("saved_at"), "commit": str(man.get("commit"))[:12], "files": len(man.get("files", []))}
    ins["07_공시/KR"] = run.fetch("07_공시/KR", f"{run.RAW}/07_공시/KR")
    ins["15_KRX"] = run.fetch("15_KRX", f"{run.RAW}/15_KRX")
    ckpt.REMOTE_ROOT = NEW
    status = {}
    for u in UN:
        if only and u not in only:
            continue
        if ckpt.remote_manifest(u) is not None:
            run.ev(f"SKIP {u}: FR2 완료 manifest 있음")
            status[u] = "skipped"
            continue
        env = dict(os.environ, LENS_WORK=WORK, LENS_RAW=run.RAW, PYTHONUNBUFFERED="1")
        res = None
        for attempt in (1, 2):
            run.ev(f"RUN {u} (시도 {attempt})")
            res = monitor.run_child([sys.executable, "-u", "-m", "research.lens_fr.fr2", u], env=env)
            run.ev(f"END {u}: rc={res['rc']} peak_rss={res['peak_rss_gb']}GB {res['seconds']}초 killed={res['killed_for_memory']}")
            if res["rc"] == 0 or res["killed_for_memory"]:
                break
            time.sleep(10)
        if res["rc"] != 0:
            status[u] = "failed_memory" if res["killed_for_memory"] else "failed"
            continue
        r = json.load(open(f"{WORK}/result_{u}.json", encoding="utf-8"))
        man = ckpt.publish(u, f"{WORK}/out/{u}", {"inputs": ins, "result": r, "resource": res, "code_commit": os.environ.get("LENS_COMMIT", "")})
        run.ev(f"SAVED {u}: 파일 {len(man['files'])}개, 원격 검증 완료")
        status[u] = "done"
    run.ev(f"요약: {status}")
    sys.exit(0 if all(v in ("done", "skipped") for v in status.values()) else 1)


if __name__ == "__main__":
    main()
