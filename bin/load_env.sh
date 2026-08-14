#!/usr/bin/env bash
# ==========================================================================
# load_env.sh — 처리 환경 로더
#
#   source bin/load_env.sh
#
# 하는 일
#   1) 프로젝트 설정파일(project.env)을 읽는다
#   2) SNAP gpt 실행파일을 찾아 $GPT 에 넣는다
#   3) 필수 변수가 비어 있으면 **거기서 멈춘다**
#
# ★ 설계 원칙: 기본값을 심지 않는다.
#   경로·AOI·마스터 날짜 같은 값에 기본값을 두면, 설정을 안 넣었을 때
#   조용히 남의 설정으로 돌아가 엉뚱한 자료 위에 몇 시간짜리 처리를 얹는다.
#   비어 있으면 실패하는 편이 언제나 싸다.
# ==========================================================================

# source 로 불렀는지 확인 (직접 실행하면 export 가 사라져 의미가 없다)
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  echo "!! 이 스크립트는 source 로 불러야 한다:  source bin/load_env.sh" >&2
  exit 2
fi

_ie_repo_root() {
  local src="${BASH_SOURCE[0]}"
  cd "$(dirname "$src")/.." && pwd
}
export INSAR_TOOLKIT_ROOT="${INSAR_TOOLKIT_ROOT:-$(_ie_repo_root)}"

# ── 1) 프로젝트 설정 ─────────────────────────────────────────────
# PROJECT_ENV 로 지정하거나, 없으면 config/project.env 를 쓴다.
_ie_cfg="${PROJECT_ENV:-$INSAR_TOOLKIT_ROOT/config/project.env}"
if [ ! -f "$_ie_cfg" ]; then
  echo "!! 설정파일 없음: $_ie_cfg" >&2
  echo "   config/project.env.template 을 복사해 값을 채운 뒤 다시 시도하라." >&2
  unset _ie_cfg
  return 2
fi
# ★ set -a 로 감싼다. 설정파일이 정의하는 변수를 전부 export 대상으로 만든다.
#   드라이버 스크립트(split_one.sh 등)는 별도 프로세스로 돌기 때문에,
#   export 하지 않으면 설정을 하나도 못 본다.
set -a
# shellcheck source=/dev/null
. "$_ie_cfg"
set +a
export PROJECT_ENV="$_ie_cfg"

# ── 2) SNAP gpt 찾기 ─────────────────────────────────────────────
# 우선순위: 이미 설정된 $GPT → $SNAP_HOME/bin/gpt → PATH 의 gpt
if [ -z "${GPT:-}" ]; then
  if [ -n "${SNAP_HOME:-}" ] && [ -x "$SNAP_HOME/bin/gpt" ]; then
    GPT="$SNAP_HOME/bin/gpt"
  elif command -v gpt >/dev/null 2>&1; then
    GPT="$(command -v gpt)"
  fi
fi
if [ -z "${GPT:-}" ] || [ ! -x "$GPT" ]; then
  echo "!! SNAP gpt 를 찾지 못했다. project.env 의 SNAP_HOME 을 지정하거나" >&2
  echo "   gpt 를 PATH 에 올려라." >&2
  unset _ie_cfg
  return 2
fi
export GPT SNAP_HOME

export GRAPHS="${GRAPHS:-$INSAR_TOOLKIT_ROOT/graphs}"
export PYBIN="${PYBIN:-python3}"

# ── 3) 필수 변수 확인 ────────────────────────────────────────────
# 여기 목록은 "없으면 어떤 단계도 못 도는" 것만 둔다.
# 단계별 추가 요구(REGION 등)는 각 스크립트가 스스로 검사한다.
_ie_missing=""
for _v in WORK_ROOT RAW_DIR MASTER_DATE POL SUBSWATHS DEM WKT_AOI; do
  if [ -z "${!_v:-}" ]; then _ie_missing="$_ie_missing $_v"; fi
done
if [ -n "$_ie_missing" ]; then
  echo "!! project.env 에 값이 비어 있다:$_ie_missing" >&2
  unset _ie_cfg _ie_missing _v
  return 2
fi

mkdir -p "$WORK_ROOT" "$RAW_DIR" 2>/dev/null || true

echo "[env] config   = $PROJECT_ENV"
echo "[env] gpt      = $GPT"
echo "[env] graphs   = $GRAPHS"
echo "[env] work     = $WORK_ROOT"
echo "[env] master   = $MASTER_DATE   subswaths='$SUBSWATHS'   pol=$POL   dem='$DEM'"

unset _ie_cfg _ie_missing _v
