#!/usr/bin/env bash
# 텔레그램 수집 결과를 드라이브에 올린다.
#  ① 본문·그림·PDF 를 먼저 올린다(진행 기록 제외). 하나라도 실패하면 여기서 실패로 끝낸다.
#  ② ①이 전부 성공했을 때만 진행 기록을 올린다. → 진행 기록이 실제 보관된 자료보다 앞서가지 않는다.
#     실패하면 진행 기록이 옛 번호 그대로라, 다음 실행이 같은 글을 다시 받아 채운다(글 번호로 중복을 거름).
# 로그에는 건수·종료 코드만 남긴다(파일 이름·본문 없음).
set -uo pipefail
OUT="${1:-tg_out}"
DEST="${2:-seed:리서치자료/증권사_텔레그램}"
PROG="_진행/telegram_v1.json"

[ -d "$OUT" ] || { echo "올릴 것 없음($OUT 없음)"; exit 0; }

LOG="$(mktemp)"
rclone move "$OUT" "$DEST" --exclude "$PROG" --exclude "$PROG.tmp" \
  --transfers 8 --retries 3 --low-level-retries 10 --stats-one-line >"$LOG" 2>&1
rc=$?
if [ $rc -ne 0 ]; then
  n=$(grep -c "ERROR" "$LOG" || true)
  echo "::error::드라이브 올리기 실패(rclone 종료 코드 $rc, 오류 ${n}줄) — 진행 기록은 올리지 않음, 다음 실행이 다시 받음"
  rm -f "$LOG"
  exit $rc
fi
tail -1 "$LOG" | sed -E 's/[^,0-9 A-Za-z%./:()-]//g'
rm -f "$LOG"

if [ -f "$OUT/$PROG" ]; then
  rclone copyto "$OUT/$PROG" "$DEST/$PROG" --retries 3 --low-level-retries 10 >/dev/null 2>&1
  rc=$?
  if [ $rc -ne 0 ]; then
    echo "::error::진행 기록 올리기 실패(rclone 종료 코드 $rc) — 자료는 올라갔으니 다음 실행이 겹쳐 받아도 중복은 없음"
    exit $rc
  fi
fi
echo "올리기 완료"
