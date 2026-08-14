#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scene_search.py — Sentinel-1 SLC 장면 검색 → 처리용 CSV

Copernicus Data Space(CDSE) 카탈로그를 조회한다. **인증이 필요 없다** —
카탈로그는 공개 API 이고, 실제 내려받기만 계정이 필요하다.

하는 일
    1) AOI 와 겹치는 IW SLC 를 기간 안에서 전수 조회한다(페이지네이션 포함)
    2) 파일명의 절대궤도로 상대궤도(track)를 계산해 걸러낸다
    3) 같은 날짜에 슬라이스가 여럿이면 표시한다
    4) date, product, mission, orbit, track, size_gb 열의 CSV 로 저장한다

★ 왜 track 으로 걸러야 하나
    간섭 처리는 **같은 궤도에서 같은 각도로 찍은 영상끼리만** 성립한다.
    한 지역은 보통 상행·하행 여러 track 에 걸리는데, 이걸 섞으면 기하가 달라
    정합 자체가 되지 않는다. AOI 검색 결과를 그대로 쓰면 반드시 섞인다.

★ footprint 가 AOI 를 덮는다고 충분하지 않다
    footprint 는 subswath 3개 전체(약 250×170 km)의 외곽이다. 실제로 필요한 것은
    **대상 subswath 의 버스트**가 방위 방향으로 AOI 를 덮느냐다. 한 날짜에
    슬라이스가 2개이고 AOI 가 그 경계를 가로지르면, 어느 쪽도 필요한 버스트를
    다 갖지 못한다. 그대로 split 하면 산출물의 나머지가 0 으로 채워진 채
    정상처럼 보인다. 그래서 slices 열이 2 이상인 날짜는 따로 확인해야 하고,
    필요하면 SliceAssembly 로 이어붙인 뒤 split 한다.

사용
    python3 python/scene_search.py \
        --aoi "POLYGON((lon lat, lon lat, lon lat, lon lat, lon lat))" \
        --start 2020-01-01 --end 2021-01-01 \
        --track <상대궤도번호> --orbit ASCENDING \
        --out scenes.csv

    python3 python/scene_search.py --selftest    # 네트워크 없이 순수 함수만 확인
"""

from __future__ import annotations

import argparse
import csv
import re
import sys

CATALOG_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"

# S1A_IW_SLC__1SDV_20200101T092258_20200101T092327_030661_038419_XXXX.SAFE
NAME_RE = re.compile(
    r"(S1[A-D])_IW_SLC__1S(\w\w)_(\d{8})T(\d{6})_\d{8}T\d{6}_(\d{6})_")

# 절대궤도 → 상대궤도 변환의 위성별 오프셋. 반복주기는 175 궤도(12일)로 공통이다.
# ★ 여기 없는 위성의 오프셋을 추측해 넣지 말 것. 틀리면 엉뚱한 track 을 골라
#   기하가 다른 장면을 한 스택에 섞게 되고, 그 사고는 정합 단계까지 안 보인다.
#   새 위성을 쓸 때는 해당 미션 문서의 값을 확인해 여기에 추가한다.
ORBIT_OFFSET = {"S1A": 73, "S1B": 27}


def rel_orbit(mission: str, abs_orbit: int) -> int | None:
    """절대궤도 번호 → 상대궤도(track) 1~175. 오프셋을 모르는 위성이면 None."""
    off = ORBIT_OFFSET.get(mission)
    if off is None:
        return None
    return ((abs_orbit - off) % 175) + 1


def parse_name(name: str) -> dict | None:
    """제품명에서 위성·편파·날짜·절대궤도를 뽑는다. 형식이 다르면 None.

    track 은 오프셋을 아는 위성일 때만 값이 들어가고, 아니면 None 이다."""
    m = NAME_RE.search(name)
    if not m:
        return None
    mission, pol, date, time, abs_orbit = m.groups()
    return {
        "mission": mission,
        "pol": pol,
        "date": date,
        "time": time,
        "abs_orbit": int(abs_orbit),
        "track": rel_orbit(mission, int(abs_orbit)),
    }


def build_filter(aoi: str, start: str, end: str, orbit: str | None) -> str:
    """OData $filter 문자열을 만든다."""
    parts = [
        "Collection/Name eq 'SENTINEL-1'",
        "contains(Name,'IW_SLC')",
        f"OData.CSC.Intersects(area=geography'SRID=4326;{aoi}')",
        f"ContentDate/Start gt {start}T00:00:00.000Z",
        f"ContentDate/Start lt {end}T00:00:00.000Z",
    ]
    if orbit:
        parts.append(
            "Attributes/OData.CSC.StringAttribute/any(a:a/Name eq 'orbitDirection' "
            f"and a/OData.CSC.StringAttribute/Value eq '{orbit.upper()}')"
        )
    return " and ".join(parts)


def search(aoi: str, start: str, end: str, orbit: str | None = None,
           page: int = 200, max_pages: int = 50, timeout: int = 60) -> list[dict]:
    """카탈로그를 페이지 단위로 훑어 제품 목록을 모은다."""
    import requests  # 검색할 때만 필요하다 (selftest 는 없이도 돈다)

    flt = build_filter(aoi, start, end, orbit)
    out: list[dict] = []
    skip = 0
    for _ in range(max_pages):
        params = {"$filter": flt, "$top": str(page), "$skip": str(skip),
                  "$orderby": "ContentDate/Start asc"}
        r = requests.get(CATALOG_URL, params=params, timeout=timeout)
        r.raise_for_status()
        items = r.json().get("value", [])
        if not items:
            break
        out.extend(items)
        if len(items) < page:
            break
        skip += page
    else:
        print(f"[경고] 페이지 상한({max_pages})에 걸렸다 — 기간을 나눠 다시 조회하라.",
              file=sys.stderr)
    return out


def unknown_missions(items: list[dict]) -> set[str]:
    """track 을 계산할 수 없는 위성 목록. 조용히 버리지 않고 알리기 위해 쓴다."""
    out = set()
    for it in items:
        info = parse_name(it.get("Name", ""))
        if info and info["track"] is None:
            out.add(info["mission"])
    return out


def to_rows(items: list[dict], track: int | None) -> list[dict]:
    """카탈로그 응답 → CSV 행. track 이 주어지면 그 track 만 남긴다."""
    rows = []
    for it in items:
        name = it.get("Name", "")
        info = parse_name(name)
        if not info:
            continue
        if track is not None and info["track"] != track:
            continue
        size = it.get("ContentLength") or 0
        rows.append({
            "date": info["date"],
            "product": name.replace(".SAFE", ""),
            "mission": info["mission"],
            "pol": info["pol"],
            "orbit": info["abs_orbit"],
            "track": info["track"] if info["track"] is not None else "",
            "size_gb": round(int(size) / (1024 ** 3), 2) if size else "",
        })
    rows.sort(key=lambda r: (r["date"], r["product"]))
    return rows


def annotate_slices(rows: list[dict]) -> list[dict]:
    """같은 날짜의 장면 수를 slices 열로 붙인다."""
    per_date: dict[str, int] = {}
    for r in rows:
        per_date[r["date"]] = per_date.get(r["date"], 0) + 1
    for r in rows:
        r["slices"] = per_date[r["date"]]
    return rows


def track_histogram(items: list[dict]) -> dict[int, int]:
    """track 을 안 줬을 때 무엇을 골라야 할지 보여주기 위한 집계.
    track 을 못 구한 장면은 여기 들어가지 않는다 (unknown_missions 로 따로 본다)."""
    hist: dict[int, int] = {}
    for it in items:
        info = parse_name(it.get("Name", ""))
        if info and info["track"] is not None:
            hist[info["track"]] = hist.get(info["track"], 0) + 1
    return hist


def write_csv(rows: list[dict], path: str) -> None:
    cols = ["date", "product", "mission", "pol", "orbit", "track", "size_gb", "slices"]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def _selftest() -> int:
    n = "S1A_IW_SLC__1SDV_20200101T092258_20200101T092327_030661_038419_ABCD.SAFE"
    info = parse_name(n)
    assert info is not None
    assert info["mission"] == "S1A" and info["pol"] == "DV" and info["date"] == "20200101"
    assert info["abs_orbit"] == 30661
    assert info["track"] == rel_orbit("S1A", 30661)
    print(f"OK  parse_name → track {info['track']}")

    # 상대궤도는 1~175 안에 있어야 하고, 175 주기로 되풀이돼야 한다
    for miss in ("S1A", "S1B"):
        for ab in (1, 73, 100, 30661, 99999):
            t = rel_orbit(miss, ab)
            assert 1 <= t <= 175, (miss, ab, t)
            assert rel_orbit(miss, ab + 175) == t
    print("OK  rel_orbit 범위·주기")

    assert rel_orbit("S1Z", 1) is None, "모르는 위성인데 track 을 만들어냈다"
    unk = "S1C_IW_SLC__1SDV_20250101T092258_20250101T092327_001234_038419_X.SAFE"
    ui = parse_name(unk)
    assert ui is not None and ui["track"] is None
    assert unknown_missions([{"Name": unk}]) == {"S1C"}
    assert to_rows([{"Name": unk}], track=None)[0]["track"] == ""
    print("OK  오프셋을 모르는 위성은 track 을 비우고 드러낸다")

    assert parse_name("this_is_not_a_product") is None
    assert parse_name("S1A_IW_GRDH_1SDV_20200101T092258_x") is None   # GRD 는 대상 아님
    print("OK  형식이 다른 이름은 걸러진다")

    f = build_filter("POLYGON((0 0,1 0,1 1,0 1,0 0))", "2020-01-01", "2020-02-01", "DESCENDING")
    assert "SENTINEL-1" in f and "IW_SLC" in f and "DESCENDING" in f
    assert "2020-01-01T00:00:00.000Z" in f
    print("OK  OData 필터 조립")

    items = [{"Name": n, "ContentLength": 4 * 1024 ** 3},
             {"Name": n.replace("092258", "092325"), "ContentLength": 4 * 1024 ** 3},
             {"Name": "S1A_IW_SLC__1SDV_20200113T092258_20200113T092327_030836_038419_X.SAFE",
              "ContentLength": 0}]
    rows = annotate_slices(to_rows(items, track=None))
    assert len(rows) == 3
    assert rows[0]["slices"] == 2 and rows[2]["slices"] == 1
    assert rows[0]["size_gb"] == 4.0 and rows[2]["size_gb"] == ""
    print("OK  slices 표시·용량 환산")

    only = to_rows(items, track=9999)
    assert only == [], "없는 track 인데 결과가 나왔다"
    print("OK  track 필터")

    import tempfile, os
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "s.csv")
        write_csv(rows, p)
        with open(p, encoding="utf-8") as fh:
            got = list(csv.DictReader(fh))
        assert len(got) == 3 and got[0]["date"] == "20200101"
    print("OK  CSV 입출력")
    print("selftest OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sentinel-1 SLC 장면 검색 (CDSE, 인증 불필요)")
    ap.add_argument("--aoi", help="POLYGON WKT (경도 위도 순)")
    ap.add_argument("--start", help="시작일 YYYY-MM-DD")
    ap.add_argument("--end", help="종료일 YYYY-MM-DD")
    ap.add_argument("--track", type=int, help="상대궤도 번호. 생략하면 후보를 집계만 한다")
    ap.add_argument("--orbit", choices=["ASCENDING", "DESCENDING"], help="궤도 방향")
    ap.add_argument("--out", help="저장할 CSV 경로")
    ap.add_argument("--selftest", action="store_true", help="네트워크 없이 순수 함수 확인")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    for need in ("aoi", "start", "end"):
        if not getattr(args, need):
            ap.error(f"--{need} 가 필요하다 (또는 --selftest)")

    try:
        items = search(args.aoi, args.start, args.end, args.orbit)
    except Exception as exc:                       # 네트워크·API 오류를 그대로 보여준다
        print(f"!! 카탈로그 조회 실패: {exc}", file=sys.stderr)
        return 1

    print(f"조회 결과: {len(items)}건")
    if not items:
        print("   AOI·기간·궤도방향을 확인하라.")
        return 1

    unk = unknown_missions(items)
    if unk:
        print(f"⚠ 상대궤도 오프셋을 모르는 위성이 섞여 있다: {', '.join(sorted(unk))}")
        print("  scene_search.py 의 ORBIT_OFFSET 에 값을 추가하기 전까지 이 장면은 제외된다.")

    hist = track_histogram(items)
    print("track 별 장면 수: " + ", ".join(
        f"{t}:{c}" for t, c in sorted(hist.items(), key=lambda kv: -kv[1])))

    if args.track is None:
        print("\n--track 을 지정하지 않았다. 위 목록에서 하나를 골라 다시 실행하라.")
        print("서로 다른 track 을 섞으면 정합이 되지 않는다.")
        return 0

    rows = annotate_slices(to_rows(items, args.track))
    if not rows:
        print(f"!! track {args.track} 에 해당하는 장면이 없다.", file=sys.stderr)
        return 1

    dates = sorted({r["date"] for r in rows})
    multi = sorted({r["date"] for r in rows if r["slices"] > 1})
    total = sum(r["size_gb"] for r in rows if isinstance(r["size_gb"], float))
    print(f"\ntrack {args.track}: 장면 {len(rows)}개 / 날짜 {len(dates)}일 "
          f"({dates[0]} ~ {dates[-1]}), 합계 약 {total:.0f} GB")
    if multi:
        print(f"⚠ 한 날짜에 슬라이스가 여럿인 날 {len(multi)}일: "
              f"{', '.join(multi[:8])}{' ...' if len(multi) > 8 else ''}")
        print("  AOI 가 슬라이스 경계를 가로지르면 split 산출이 반쪽이 된다. 확인할 것.")

    if args.out:
        write_csv(rows, args.out)
        print(f"저장: {args.out}")
    else:
        print("(--out 을 주면 CSV 로 저장한다)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
