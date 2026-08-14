#!/usr/bin/env bash
# ==========================================================================
# gate_emit.sh — 셸 단계에서 품질게이트 판정을 남긴다 (python/gates.py 의 셸판)
#
#   source bin/gate_emit.sh
#   gate_emit <stage> <gate> <pass|warn|fail> [threshold_json] [measured_json] [evidence] [msg]
#
#   예)
#     gate_emit split burst_count pass '{"min":2}' '{"bursts":10}' "logs/split_x.log" "단일 버스트 아님"
#
# 판정은 $GATES_FILE (기본 $WORK_ROOT/gates.jsonl) 에 JSON Lines 로 쌓인다.
# 나중에  python3 python/gates.py summary  로 한눈에 본다.
#
# ★ 기록 실패가 처리를 멈추면 안 된다 — 이 함수는 언제나 0 을 반환한다.
# ==========================================================================

gate_emit() {
  local stage="${1:-unknown}" gate="${2:-unknown}" verdict="${3:-warn}"
  local threshold="${4:-{\}}" measured="${5:-{\}}" evidence="${6:-}" msg="${7:-}"

  case "$verdict" in pass | warn | fail) ;; *) verdict="warn" ;; esac

  local out="${GATES_FILE:-}"
  if [ -z "$out" ]; then
    if [ -n "${WORK_ROOT:-}" ]; then out="$WORK_ROOT/gates.jsonl"; else out="gates.jsonl"; fi
  fi
  local run="${RUN_ID:-}"
  if [ -z "$run" ]; then
    if [ -n "${WORK_ROOT:-}" ]; then run="$(basename "$WORK_ROOT")"; else run="unknown"; fi
  fi

  # 큰따옴표만 이스케이프하면 이 용도엔 충분하다
  local esc_msg="${msg//\"/\\\"}"
  local esc_ev="${evidence//\"/\\\"}"

  {
    printf '{"ts":"%s","run":"%s","stage":"%s","gate":"%s","verdict":"%s","threshold":%s,"measured":%s' \
      "$(date -Is)" "$run" "$stage" "$gate" "$verdict" "$threshold" "$measured"
    [ -n "$evidence" ] && printf ',"evidence":"%s"' "$esc_ev"
    [ -n "$msg" ] && printf ',"msg":"%s"' "$esc_msg"
    printf '}\n'
  } >> "$out" 2>/dev/null || echo "[gate_emit] 기록 실패: $out" >&2

  return 0
}
