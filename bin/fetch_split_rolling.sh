#!/usr/bin/env bash
# ==========================================================================
# fetch_split_rolling.sh — [내려받기 → split → 검증 → 원본 삭제] 롤링 드라이버
#
#   bin/fetch_split_rolling.sh <장면목록.csv> [YYYYMMDD ...]
#
# 왜 롤링인가
#   IW SLC 는 한 장에 4~8 GB 다. 100장이면 원본만 수백 GB, 여기에 split 산출과
#   중간산출이 더해진다. 전량을 먼저 받고 처리하면 디스크가 먼저 죽는다.
#   장면 단위로 [받고 → 자르고 → 원본 지우고] 를 돌면 순간 점유량이 수십 GB 로 눌린다.
#
# 안전장치
#   · split 산출(.dim + .data)이 실제로 생겼을 때만 원본을 지운다. 실패하면 보존하고 넘어간다.
#   · --keep 를 주면 삭제 자체를 하지 않는다.
#   · 남은 디스크가 MIN_FREE_GB 밑이면 중단한다.
#   · 한 장면이 실패해도 전체를 멈추지 않는다. 다시 돌리면 성공한 것은 건너뛴다.
#
# 입력 CSV
#   최소한 date 열이 있어야 한다 (python/scene_search.py 산출물이 그 형식이다).
#
# 내려받기
#   자격증명이 필요한 부분은 이 저장소에 넣지 않았다. DOWNLOAD_CMD 에 명령 틀을 주고,
#   {date} 와 {outdir} 자리표시자를 쓰면 장면마다 치환해 실행한다.
#     예)  DOWNLOAD_CMD='python3 my_downloader.py --csv scenes.csv --date {date} --out {outdir}'
#   원본이 이미 RAW_DIR 에 있으면 DOWNLOAD_CMD 없이도 동작한다(내려받기 건너뜀).
# ==========================================================================
set -uo pipefail

: "${WORK_ROOT:?WORK_ROOT 미설정 — source bin/load_env.sh 를 먼저 하라}"
: "${RAW_DIR:?RAW_DIR 미설정}"
: "${SUBSWATHS:?SUBSWATHS 미설정}"
ROOT="${INSAR_TOOLKIT_ROOT:?INSAR_TOOLKIT_ROOT 미설정}"

KEEP=0
if [ "${1:-}" = "--keep" ]; then KEEP=1; shift; fi

CSV="${1:?장면목록 CSV 가 필요하다}"; shift
[ -f "$CSV" ] || { echo "!! CSV 없음: $CSV" >&2; exit 2; }
DATES=("$@")

MIN_FREE_GB="${MIN_FREE_GB:-80}"
PY="${PYBIN:-python3}"

freegb() { df -BG --output=avail "$WORK_ROOT" 2>/dev/null | tail -1 | tr -dc '0-9'; }

# 날짜 인자가 없으면 CSV 전체를 대상으로
if [ ${#DATES[@]} -eq 0 ]; then
  mapfile -t DATES < <("$PY" - "$CSV" <<'PY'
import csv, sys
with open(sys.argv[1], encoding='utf-8-sig', newline='') as fh:
    for row in csv.DictReader(fh):
        d = (row.get('date') or '').strip()
        if d:
            print(d)
PY
)
fi
[ ${#DATES[@]} -gt 0 ] || { echo "!! 대상 날짜가 없다 (CSV 에 date 열이 있는지 확인)" >&2; exit 2; }

# 어떤 장면이 "다 됐다"고 볼지: 모든 subswath 의 split 산출이 있을 때
split_done() {
  local d="$1" sw out
  for sw in $SUBSWATHS; do
    out="$WORK_ROOT/split_$sw/slave_${d}.dim"
    [ "$d" = "$MASTER_DATE" ] && out="$WORK_ROOT/split_$sw/master_${d}.dim"
    [ -f "$out" ] && [ -d "${out%.dim}.data" ] || return 1
  done
  return 0
}

echo "############ FETCH+SPLIT 시작 $(date '+%F %T') ############"
echo "CSV=$CSV  대상 ${#DATES[@]}장  SUBSWATHS='$SUBSWATHS'  RAW_DIR=$RAW_DIR  keep=$KEEP"

n=0; ok=0; skip=0; fail=0
for d in "${DATES[@]}"; do
  n=$((n + 1))

  if split_done "$d"; then
    echo "[$d] split 이미 존재 → skip"; skip=$((skip + 1)); continue
  fi

  fg=$(freegb)
  if [ -n "$fg" ] && [ "$fg" -lt "$MIN_FREE_GB" ]; then
    echo "!! 남은 디스크 ${fg}G < ${MIN_FREE_GB}G → 중단" >&2; exit 3
  fi
  echo "==== [$d] ($n/${#DATES[@]})  free ${fg:-?}G  $(date '+%T') ===="

  # 1) 원본 확보
  zip=$(ls "$RAW_DIR"/*_"${d}"T*.zip 2>/dev/null | head -1)
  if [ -z "$zip" ]; then
    if [ -z "${DOWNLOAD_CMD:-}" ]; then
      echo "[$d] ✗ 원본이 없고 DOWNLOAD_CMD 도 없다 → skip"; fail=$((fail + 1)); continue
    fi
    cmd="${DOWNLOAD_CMD//\{date\}/$d}"; cmd="${cmd//\{outdir\}/$RAW_DIR}"
    if ! bash -c "$cmd"; then
      echo "[$d] ✗ 내려받기 실패 → 다음 실행 때 재시도"; fail=$((fail + 1)); continue
    fi
    zip=$(ls "$RAW_DIR"/*_"${d}"T*.zip 2>/dev/null | head -1)
    [ -n "$zip" ] || { echo "[$d] ✗ 내려받기 후에도 zip 이 없다"; fail=$((fail + 1)); continue; }
  fi

  # 2) subswath 별 split
  sfail=0
  for sw in $SUBSWATHS; do
    SUBSWATH="$sw" "$ROOT/bin/split_one.sh" "$zip" || sfail=1
  done

  # 3) 산출 확인 후에만 원본 삭제
  if [ "$sfail" = 0 ] && split_done "$d"; then
    if [ "$KEEP" = 0 ]; then rm -f "$zip"; echo "[$d] ✓ split 완료 → 원본 삭제"
    else echo "[$d] ✓ split 완료 (원본 보존)"; fi
    ok=$((ok + 1))
  else
    echo "[$d] ✗ split 실패 → 원본 보존"
    for sw in $SUBSWATHS; do
      tail -3 "$WORK_ROOT/logs/split_$sw/${d}.log" 2>/dev/null | sed "s/^/    [$sw] /"
    done
    fail=$((fail + 1))
  fi
done

echo "############ 완료 $(date '+%F %T')  성공 $ok / skip $skip / 실패 $fail (총 $n) ############"
[ "$fail" = 0 ]
