"""영구 체크포인트(비공개 드라이브, rclone). 순서: 임시 출력 → 내용 검사 → 원격 저장 → 크기·해시 재확인 → 완료 manifest 를 마지막에 기록.
오류를 성공으로 바꾸는 `|| true` 는 쓰지 않는다. 일시 통신 오류만 지수 백오프로 제한 재시도한다.
"""
import hashlib
import json
import os
import subprocess
import time

REMOTE_ROOT = os.environ.get("LENS_REMOTE", "seed:리서치자료/LENS_FR/ckpt")
SEC = os.environ.get("LENS_COMMIT", "local")


def sh(cmd, tries=4, base=4):
    last = ""
    for a in range(tries):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        last = f"rc={r.returncode} {r.stderr.strip()[-300:]}"
        if r.returncode in (3, 4):          # 경로·파일 없음은 재시도해도 같다
            raise FileNotFoundError(last)
        time.sleep(base * 2 ** a)
    raise RuntimeError(f"{' '.join(cmd[:3])} 실패: {last}")


def sha256_file(p, blk=1 << 22):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(blk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def md5_file(p, blk=1 << 22):
    h = hashlib.md5()
    with open(p, "rb") as f:
        while True:
            b = f.read(blk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def rpath(unit, rel=""):
    return f"{REMOTE_ROOT}/{unit}" + (f"/{rel}" if rel else "")


def remote_manifest(unit):
    try:
        out = sh(["rclone", "cat", rpath(unit, "manifest.json")], tries=3)
    except FileNotFoundError:
        return None
    m = json.loads(out)
    return m if m.get("status") == "complete" else None


def list_files(d):
    out = []
    for r, _, fs in os.walk(d):
        for f in fs:
            out.append(os.path.relpath(os.path.join(r, f), d))
    return sorted(out)


def publish(unit, local_dir, meta):
    """local_dir 전체를 원격 unit 로 올리고, 검증이 끝난 뒤에만 manifest(complete)를 쓴다."""
    files = list_files(local_dir)
    if not files:
        raise RuntimeError(f"{unit}: 올릴 파일 없음")
    info = {f: {"size": os.path.getsize(os.path.join(local_dir, f)), "sha256": sha256_file(os.path.join(local_dir, f))} for f in files}
    try:                       # 완료되지 않은 이전 시도의 찌꺼기만 비운다(complete manifest 가 있으면 여기까지 오지 않는다)
        sh(["rclone", "purge", rpath(unit)], tries=2)
    except (FileNotFoundError, RuntimeError):
        pass
    sh(["rclone", "copy", local_dir, rpath(unit), "--retries", "5", "--low-level-retries", "20", "--transfers", "8"], tries=3)
    lj = json.loads(sh(["rclone", "lsjson", "-R", "--hash", "--files-only", rpath(unit)]))
    rem = {x["Path"]: x for x in lj}
    for f, v in info.items():
        x = rem.get(f)
        if x is None or x["Size"] != v["size"]:
            raise RuntimeError(f"{unit}: 원격 크기 불일치 {f}")
        h = (x.get("Hashes") or {}).get("md5") or (x.get("Hashes") or {}).get("MD5")
        if h and h != md5_file(os.path.join(local_dir, f)):
            raise RuntimeError(f"{unit}: 원격 해시 불일치 {f}")
    man = dict(meta)
    man.update({"unit": unit, "status": "complete", "files": info, "commit": SEC, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + "Z"})
    tmp = os.path.join("/tmp", f"manifest_{unit}.json")
    json.dump(man, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    sh(["rclone", "copyto", tmp, rpath(unit, "manifest.json")], tries=3)
    back = sh(["rclone", "cat", rpath(unit, "manifest.json")])
    if hashlib.sha256(back.encode()).hexdigest() != hashlib.sha256(open(tmp, "rb").read()).hexdigest():
        raise RuntimeError(f"{unit}: manifest 재읽기 불일치")
    return man


def restore(unit, local_dir):
    """원격 완료 단위를 내려받아 크기·SHA256 을 검증한다."""
    man = remote_manifest(unit)
    if man is None:
        raise FileNotFoundError(f"{unit}: 완료 manifest 없음")
    os.makedirs(local_dir, exist_ok=True)
    need = [f for f, v in man["files"].items() if not (os.path.exists(os.path.join(local_dir, f)) and os.path.getsize(os.path.join(local_dir, f)) == v["size"] and sha256_file(os.path.join(local_dir, f)) == v["sha256"])]
    if need:
        lst = os.path.join("/tmp", f"need_{unit}.txt")
        open(lst, "w", encoding="utf-8").write("\n".join(need) + "\n")
        sh(["rclone", "copy", rpath(unit), local_dir, "--files-from", lst, "--retries", "5", "--transfers", "8"], tries=3)
    for f, v in man["files"].items():
        p = os.path.join(local_dir, f)
        if not os.path.exists(p) or os.path.getsize(p) != v["size"] or sha256_file(p) != v["sha256"]:
            raise RuntimeError(f"{unit}: 복원 검증 실패 {f}")
    return man, len(need)
