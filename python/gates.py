#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gates.py — 품질게이트 기록·집계

왜 필요한가
    InSAR 처리는 단계가 길고 한 단계가 수 시간이다. 중간에 조용히 틀어진 것을
    맨 끝 그림에서 알아채면 처음부터 다시 돌려야 한다. 그래서 단계마다
    "이 조건을 만족해야 다음으로 간다"는 판정을 남기고, 나중에 그 줄만 훑어
    어디서 어긋났는지 찾는다.

    판정은 JSON Lines 로 append 만 한다. 이렇게 하면 여러 단계가 동시에 써도
    서로 덮어쓰지 않고, 중간에 죽어도 그때까지의 기록이 남는다.

쓰는 법 (모듈)
    from gates import emit
    emit("split", "burst_count", "pass",
         threshold={"min": 2}, measured={"bursts": 10},
         evidence="logs/split_20200101.log")

쓰는 법 (CLI)
    python3 python/gates.py emit --stage split --gate burst_count --verdict pass \
        --measured '{"bursts": 10}'
    python3 python/gates.py summary            # 단계별 pass/warn/fail 집계
    python3 python/gates.py fails              # 실패·경고만 뽑아보기
    python3 python/gates.py selftest           # 의존성 없이 동작 확인

기록 위치
    $GATES_FILE → 없으면 $WORK_ROOT/gates.jsonl → 없으면 ./gates.jsonl
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from pathlib import Path

VERDICTS = ("pass", "warn", "fail")


def gates_path(explicit: str | None = None) -> Path:
    """게이트 기록 파일 경로를 결정한다."""
    if explicit:
        return Path(explicit)
    env = os.environ.get("GATES_FILE")
    if env:
        return Path(env)
    work = os.environ.get("WORK_ROOT")
    if work:
        return Path(work) / "gates.jsonl"
    return Path("gates.jsonl")


def emit(stage: str,
         gate: str,
         verdict: str,
         threshold: dict | None = None,
         measured: dict | None = None,
         evidence: str | None = None,
         msg: str | None = None,
         path: str | None = None) -> dict:
    """게이트 판정 한 줄을 남기고, 남긴 레코드를 돌려준다.

    ★ 기록에 실패해도 예외를 올리지 않는다. 로그를 못 남긴다고 해서
      몇 시간짜리 처리를 죽이는 것은 손해다. 경고만 내고 계속한다.
    """
    if verdict not in VERDICTS:
        verdict = "warn"

    rec = {
        "ts": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "run": os.environ.get("RUN_ID") or _default_run(),
        "stage": stage,
        "gate": gate,
        "verdict": verdict,
        "threshold": threshold or {},
        "measured": measured or {},
    }
    if evidence:
        rec["evidence"] = evidence
    if msg:
        rec["msg"] = msg

    p = gates_path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[gates] 기록 실패({p}): {exc}", file=sys.stderr)
    return rec


def _default_run() -> str:
    work = os.environ.get("WORK_ROOT")
    return Path(work).name if work else "unknown"


def read(path: str | None = None) -> list[dict]:
    """기록을 읽어 리스트로 돌려준다. 깨진 줄은 건너뛴다."""
    p = gates_path(path)
    out: list[dict] = []
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def summarize(records: list[dict]) -> dict[str, dict[str, int]]:
    """단계별 판정 집계 {stage: {verdict: count}}"""
    agg: dict[str, dict[str, int]] = {}
    for r in records:
        stage = r.get("stage", "?")
        verdict = r.get("verdict", "?")
        agg.setdefault(stage, {}).setdefault(verdict, 0)
        agg[stage][verdict] += 1
    return agg


def _fmt_summary(agg: dict[str, dict[str, int]]) -> str:
    if not agg:
        return "기록 없음"
    lines = [f"{'stage':<24} {'pass':>6} {'warn':>6} {'fail':>6}",
             "-" * 46]
    for stage in sorted(agg):
        c = agg[stage]
        lines.append(f"{stage:<24} {c.get('pass', 0):>6} "
                     f"{c.get('warn', 0):>6} {c.get('fail', 0):>6}")
    return "\n".join(lines)


# ── CLI ────────────────────────────────────────────────────────────

def _cmd_emit(args) -> int:
    def _json(s):
        if not s:
            return {}
        try:
            v = json.loads(s)
        except json.JSONDecodeError as exc:
            print(f"!! JSON 파싱 실패: {s} ({exc})", file=sys.stderr)
            raise SystemExit(2)
        return v if isinstance(v, dict) else {"value": v}

    rec = emit(args.stage, args.gate, args.verdict,
               threshold=_json(args.threshold), measured=_json(args.measured),
               evidence=args.evidence, msg=args.msg, path=args.file)
    print(json.dumps(rec, ensure_ascii=False))
    return 0


def _cmd_summary(args) -> int:
    print(_fmt_summary(summarize(read(args.file))))
    return 0


def _cmd_fails(args) -> int:
    bad = [r for r in read(args.file) if r.get("verdict") in ("fail", "warn")]
    if not bad:
        print("fail/warn 없음")
        return 0
    for r in bad:
        print(f"[{r.get('verdict','?'):>4}] {r.get('stage','?')}/{r.get('gate','?')}"
              f"  measured={json.dumps(r.get('measured', {}), ensure_ascii=False)}"
              f"  {r.get('msg', '')}")
    # 실패가 있으면 종료코드 1 — CI 나 드라이버 스크립트가 이걸 본다
    return 1 if any(r.get("verdict") == "fail" for r in bad) else 0


def _cmd_selftest(args) -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f = str(Path(td) / "gates.jsonl")
        emit("split", "burst_count", "pass", {"min": 2}, {"bursts": 10}, path=f)
        emit("split", "burst_count", "fail", {"min": 2}, {"bursts": 1},
             msg="단일 버스트 — ESD 사용 불가", path=f)
        emit("export", "grid_size", "warn", path=f)
        emit("export", "grid_size", "이상한값", path=f)   # → warn 으로 강등

        recs = read(f)
        assert len(recs) == 4, f"기록 4줄이어야 하는데 {len(recs)}줄"
        assert recs[3]["verdict"] == "warn", "잘못된 verdict 는 warn 으로 강등돼야 한다"
        agg = summarize(recs)
        assert agg["split"] == {"pass": 1, "fail": 1}, agg["split"]
        assert agg["export"] == {"warn": 2}, agg["export"]
        assert set(recs[0]) >= {"ts", "run", "stage", "gate", "verdict",
                                "threshold", "measured"}
        # 기록 불가 경로에서도 예외가 나지 않아야 한다
        emit("x", "y", "pass", path="/proc/nonexistent-dir/gates.jsonl")
        print(_fmt_summary(agg))
    print("selftest OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="품질게이트 기록·집계")
    ap.add_argument("--file", help="게이트 파일 경로 (기본: $GATES_FILE → $WORK_ROOT/gates.jsonl)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("emit", help="판정 한 줄 기록")
    e.add_argument("--stage", required=True)
    e.add_argument("--gate", required=True)
    e.add_argument("--verdict", required=True, choices=list(VERDICTS))
    e.add_argument("--threshold", default="")
    e.add_argument("--measured", default="")
    e.add_argument("--evidence", default="")
    e.add_argument("--msg", default="")
    e.set_defaults(func=_cmd_emit)

    s = sub.add_parser("summary", help="단계별 집계")
    s.set_defaults(func=_cmd_summary)

    f = sub.add_parser("fails", help="fail/warn 만 출력 (fail 있으면 종료코드 1)")
    f.set_defaults(func=_cmd_fails)

    t = sub.add_parser("selftest", help="의존성 없이 동작 확인")
    t.set_defaults(func=_cmd_selftest)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
