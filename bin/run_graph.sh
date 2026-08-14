#!/usr/bin/env bash
# ==========================================================================
# run_graph.sh — SNAP gpt 그래프 실행 래퍼
#
#   bin/run_graph.sh <그래프.xml> <로그파일> [-Pname=value ...]
#
# gpt 를 직접 부르는 대신 이걸 쓰는 이유는 종료코드만으로는 성공을 알 수 없기 때문이다.
#
#   · gpt 는 DEM 타일을 못 받아도(HTTP 404) 그 구역을 0으로 채우고 0 을 반환한다.
#   · 스택 오퍼레이터 일부는 입력이 요건을 못 맞춰도 결과를 상수로 채우고 정상 종료한다.
#   · 반대로 stderr 의 'WARNING' 은 대부분 무해하다.
#
# 그래서 여기서는 (a) 종료코드 (b) 로그의 진짜 error/exception (c) DEM 타일 404 를
# 각각 따로 본다. 해상 타일 404 처럼 무해한 것이 있으면 OCEAN_TILES 로 허용목록을 준다.
#
# 환경변수
#   GPT           gpt 경로 (load_env.sh 가 설정)
#   GPT_OPTS      gpt 공통 옵션. 예: "-q 16 -c 24G"
#   OCEAN_TILES   무해한 DEM 타일 404 허용목록 (정규식 대안, 예: "N33E126|N33E127")
#                 미설정이면 어떤 404 도 실패로 본다(안전측).
# ==========================================================================
set -uo pipefail

GRAPH="${1:?그래프 xml 경로가 필요하다}"
LOGF="${2:?로그파일 경로가 필요하다}"
shift 2

: "${GPT:?GPT 미설정 — source bin/load_env.sh 를 먼저 하라}"
[ -f "$GRAPH" ] || { echo "!! 그래프 없음: $GRAPH" >&2; exit 2; }
mkdir -p "$(dirname "$LOGF")"

# shellcheck disable=SC2086   # GPT_OPTS 는 의도적으로 단어분할한다
"$GPT" "$GRAPH" ${GPT_OPTS:-} "$@" > "$LOGF" 2>&1
rc=$?

# (a) 진짜 오류 — WARNING 과 http error 는 (c) 에서 따로 본다
realerr=$(grep -iE 'error|exception' "$LOGF" 2>/dev/null \
          | grep -viE 'warning|http error' | head -1)

# (b) DEM 타일 404 — 허용목록 밖의 타일만 실오류로 본다
ocean="${OCEAN_TILES:-}"
badtile=$(grep -hiE 'http error' "$LOGF" 2>/dev/null \
          | grep -oE '[NS][0-9]+[EW][0-9]+' \
          | { if [ -n "$ocean" ]; then grep -vE "^(${ocean})$"; else cat; fi; } \
          | sort -u | tr '\n' ' ')

if [ "$rc" -ne 0 ]; then
  echo "FAIL rc=$rc  $(basename "$GRAPH")  → $LOGF" >&2
  [ -n "$realerr" ] && echo "     $realerr" >&2
  exit 1
fi
if [ -n "$realerr" ]; then
  echo "FAIL(로그) $(basename "$GRAPH")  → $LOGF" >&2
  echo "     $realerr" >&2
  exit 1
fi
if [ -n "$badtile" ]; then
  echo "FAIL(DEM 타일 404) $(basename "$GRAPH"): $badtile" >&2
  echo "     해상 타일이라 무해하다면 OCEAN_TILES 에 추가하라." >&2
  exit 1
fi

echo "OK $(basename "$GRAPH")"
exit 0
