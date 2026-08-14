#!/usr/bin/env bash
# ==========================================================================
# split_one.sh — SLC 한 장을 subswath 하나로 split + 정밀궤도 부착
#
#   SUBSWATH=IW2 bin/split_one.sh /path/to/S1x_IW_SLC__....zip
#
# 산출: $WORK_ROOT/split_<SUBSWATH>/{master,slave}_<YYYYMMDD>.dim
#   마스터 날짜(MASTER_DATE)와 같은 장면만 master_ 접두를 쓴다. 뒤 단계가 이걸로 구분한다.
#
# 이미 산출이 있으면 건너뛴다 → 전체 재실행이 안전하다(resume).
# ==========================================================================
set -uo pipefail

: "${WORK_ROOT:?WORK_ROOT 미설정 — source bin/load_env.sh 를 먼저 하라}"
: "${SUBSWATH:?SUBSWATH 미설정 — 예: SUBSWATH=IW2 bin/split_one.sh <zip>}"
ROOT="${INSAR_TOOLKIT_ROOT:?INSAR_TOOLKIT_ROOT 미설정}"

ZIP="${1:?SLC zip 경로가 필요하다}"
[ -f "$ZIP" ] || { echo "!! 파일 없음: $ZIP" >&2; exit 2; }

# 파일명에서 촬영일 추출 (S1A_IW_SLC__1SDV_YYYYMMDDTHHMMSS_...)
d=$(basename "$ZIP" | grep -oE '_[0-9]{8}T' | head -1 | tr -d '_T')
[ -n "$d" ] || { echo "!! 파일명에서 날짜를 못 읽었다: $(basename "$ZIP")" >&2; exit 2; }

OUTDIR="$WORK_ROOT/split_$SUBSWATH"
LOGDIR="$WORK_ROOT/logs/split_$SUBSWATH"
mkdir -p "$OUTDIR" "$LOGDIR"

out="$OUTDIR/slave_${d}.dim"
[ "$d" = "$MASTER_DATE" ] && out="$OUTDIR/master_${d}.dim"

if [ -f "$out" ] && [ -d "${out%.dim}.data" ]; then
  echo "[$d/$SUBSWATH] 이미 있음 → skip"
  exit 0
fi

"$ROOT/bin/run_graph.sh" "$GRAPHS/01_split_orbit.xml" "$LOGDIR/${d}.log" \
  -Pinput="$ZIP" -Poutput="$out" \
  -Psubswath="$SUBSWATH" -Ppol="$POL" -PwktAoi="$WKT_AOI" || {
    echo "[$d/$SUBSWATH] ✗ split 실패 (로그: $LOGDIR/${d}.log)" >&2
    exit 1
  }

if [ -f "$out" ] && [ -d "${out%.dim}.data" ]; then
  echo "[$d/$SUBSWATH] ✓"
else
  echo "[$d/$SUBSWATH] ✗ 산출물이 없다" >&2
  exit 1
fi
