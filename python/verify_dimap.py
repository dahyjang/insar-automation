#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
verify_dimap.py — BEAM-DIMAP 산출물 무결성 검사

왜 필요한가
    gpt 는 종료코드 0 을 내고도 잘린 산출물을 남길 수 있다. 디스크가 도중에
    차거나, 오퍼레이터가 조건을 못 맞춰 밴드를 비워둔 경우가 그렇다.
    다음 단계는 그걸 정상으로 받아들여 계속 흘러가고, 이상은 맨 끝에서야 보인다.
    그래서 단계마다 "격자 크기와 파일 크기가 앞뒤로 맞는가"를 값싸게 확인한다.

검사 항목
    1) .dim 과 .data 폴더가 있는가
    2) Raster_Dimensions(NCOLS·NROWS·NBANDS) 를 읽을 수 있는가
    3) 밴드별로 .img 실제 크기 == 폭 × 높이 × 자료형 바이트수 인가
       (ENVI BAND_SEPARATE 기준. 이게 어긋나면 잘린 산출물이다)
    4) 자료형이 아는 것인가
    5) (참고) linesPerBurst 가 있으면 버스트 수를 추정해 알려준다
       → 버스트가 1개면 ESD 를 쓸 수 없다. graphs/03_coreg_ifg_noesd.xml 참고.

    파이썬 표준 라이브러리만 쓴다 — 설치 없이 어디서든 돈다.

사용
    python3 python/verify_dimap.py <product.dim> [...]
    python3 python/verify_dimap.py --quiet <product.dim>    # 실패만 출력
    python3 python/verify_dimap.py --json <product.dim>     # 기계용 출력
    python3 python/verify_dimap.py --selftest

종료코드: 전부 통과 0 / 하나라도 실패 1 / 사용법 오류 2
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# BEAM-DIMAP 의 DATA_TYPE 문자열 → 화소당 바이트수
DTYPE_BYTES = {
    "int8": 1, "uint8": 1,
    "int16": 2, "uint16": 2,
    "int32": 4, "uint32": 4,
    "int64": 8, "uint64": 8,
    "float32": 4, "float64": 8,
}


class Problem(Exception):
    """검사 실패. 메시지가 곧 실패 사유다."""


def _text(el, tag, default=None):
    if el is None:
        return default
    v = el.findtext(tag)
    return default if v is None else v.strip()


def inspect(dim_path: Path) -> dict:
    """.dim 하나를 검사해 결과 dict 를 돌려준다. 실패는 Problem 으로 올린다."""
    if not dim_path.exists():
        raise Problem(f"파일 없음: {dim_path}")
    data_dir = dim_path.with_suffix(".data")
    if not data_dir.is_dir():
        raise Problem(f".data 폴더 없음: {data_dir}")

    try:
        root = ET.parse(dim_path).getroot()
    except ET.ParseError as exc:
        raise Problem(f".dim 파싱 실패: {exc}") from exc

    rd = root.find(".//Raster_Dimensions")
    if rd is None:
        raise Problem("Raster_Dimensions 없음")
    try:
        ncols = int(_text(rd, "NCOLS"))
        nrows = int(_text(rd, "NROWS"))
    except (TypeError, ValueError) as exc:
        raise Problem(f"NCOLS/NROWS 를 읽지 못했다: {exc}") from exc
    nbands_declared = _text(rd, "NBANDS")

    # 밴드 목록 — Spectral_Band_Info 가 밴드별 크기와 자료형을 갖고 있다
    bands = []
    for bi in root.iter("Spectral_Band_Info"):
        name = _text(bi, "BAND_NAME")
        if not name:
            continue
        w = _text(bi, "BAND_RASTER_WIDTH") or str(ncols)
        h = _text(bi, "BAND_RASTER_HEIGHT") or str(nrows)
        bands.append({
            "name": name,
            "width": int(w),
            "height": int(h),
            "dtype": _text(bi, "DATA_TYPE") or "",
        })
    if not bands:
        raise Problem("Spectral_Band_Info 가 하나도 없다 (밴드 없는 산출물)")

    # 밴드별 .img 크기 대조
    checked, missing_img = [], []
    for b in bands:
        nbytes = DTYPE_BYTES.get(b["dtype"])
        if nbytes is None:
            raise Problem(f"모르는 자료형: 밴드 {b['name']} DATA_TYPE={b['dtype']!r}")
        img = data_dir / f"{b['name']}.img"
        if not img.exists():
            # 가상 밴드(virtual band)는 .img 가 없는 것이 정상이다
            if (data_dir / f"{b['name']}.hdr").exists():
                raise Problem(f".hdr 는 있는데 .img 가 없다: {img.name}")
            missing_img.append(b["name"])
            continue
        expect = b["width"] * b["height"] * nbytes
        actual = img.stat().st_size
        if actual != expect:
            raise Problem(
                f"밴드 {b['name']} 크기 불일치: 실제 {actual:,} B ≠ "
                f"기대 {expect:,} B ({b['width']}×{b['height']}×{nbytes})"
            )
        checked.append(b["name"])

    if not checked:
        raise Problem("크기를 확인할 수 있는 밴드가 하나도 없다")

    # (참고) 버스트 수 추정
    lines_per_burst = None
    for at in root.iter("MDATTR"):
        if at.get("name") == "linesPerBurst":
            try:
                lines_per_burst = int((at.text or "0").strip())
            except ValueError:
                lines_per_burst = None
            break
    bursts = None
    if lines_per_burst and lines_per_burst > 0:
        bursts = round(nrows / lines_per_burst)

    return {
        "product": str(dim_path),
        "ncols": ncols,
        "nrows": nrows,
        "nbands_declared": nbands_declared,
        "bands_checked": checked,
        "bands_virtual": missing_img,
        "lines_per_burst": lines_per_burst,
        "bursts_estimated": bursts,
    }


def _describe(res: dict) -> str:
    parts = [f"OK  {Path(res['product']).name}: "
             f"{res['ncols']}×{res['nrows']}, 밴드 {len(res['bands_checked'])}개 크기 일치"]
    if res["bands_virtual"]:
        parts.append(f" (가상밴드 {len(res['bands_virtual'])}개 제외)")
    if res["bursts_estimated"] is not None:
        parts.append(f", 버스트 ~{res['bursts_estimated']}")
        if res["bursts_estimated"] <= 1:
            parts.append("  ⚠ 단일 버스트 — ESD 사용 불가(03_coreg_ifg_noesd.xml)")
    return "".join(parts)


def _selftest() -> int:
    """합성 DIMAP 을 만들어 정상·이상 두 경우를 모두 확인한다."""
    import tempfile

    def make(td: Path, width: int, height: int, img_bytes: int) -> Path:
        td.mkdir(parents=True, exist_ok=True)
        dim = td / "p.dim"
        data = td / "p.data"
        data.mkdir(exist_ok=True)
        (data / "b1.img").write_bytes(b"\0" * img_bytes)
        (data / "b1.hdr").write_text("ENVI\n", encoding="utf-8")
        dim.write_text(f"""<?xml version="1.0"?>
<Dimap_Document>
  <Raster_Dimensions><NCOLS>{width}</NCOLS><NROWS>{height}</NROWS><NBANDS>1</NBANDS></Raster_Dimensions>
  <Image_Interpretation>
    <Spectral_Band_Info>
      <BAND_INDEX>0</BAND_INDEX><BAND_NAME>b1</BAND_NAME>
      <BAND_RASTER_WIDTH>{width}</BAND_RASTER_WIDTH>
      <BAND_RASTER_HEIGHT>{height}</BAND_RASTER_HEIGHT>
      <DATA_TYPE>int16</DATA_TYPE>
    </Spectral_Band_Info>
  </Image_Interpretation>
  <Dataset_Sources>
    <MDElem name="Abstracted_Metadata">
      <MDATTR name="linesPerBurst" type="ascii" mode="rw">{height // 2}</MDATTR>
    </MDElem>
  </Dataset_Sources>
</Dimap_Document>
""", encoding="utf-8")
        return dim

    with tempfile.TemporaryDirectory() as t:
        td = Path(t)

        good = make(td / "good", 10, 20, 10 * 20 * 2)
        res = inspect(good)
        assert res["ncols"] == 10 and res["nrows"] == 20, res
        assert res["bands_checked"] == ["b1"], res
        assert res["bursts_estimated"] == 2, res
        print(_describe(res))

        bad = make(td / "trunc", 10, 20, 10 * 20 * 2 - 8)   # 잘린 파일
        try:
            inspect(bad)
        except Problem as exc:
            assert "크기 불일치" in str(exc), exc
            print(f"OK  잘린 산출물을 잡아냈다: {exc}")
        else:
            raise AssertionError("잘린 산출물을 통과시켰다")

        try:
            inspect(td / "nope.dim")
        except Problem as exc:
            assert "파일 없음" in str(exc)
            print("OK  없는 파일을 잡아냈다")
        else:
            raise AssertionError("없는 파일을 통과시켰다")

    print("selftest OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BEAM-DIMAP 산출물 무결성 검사")
    ap.add_argument("products", nargs="*", help="검사할 .dim 경로")
    ap.add_argument("--quiet", action="store_true", help="실패만 출력")
    ap.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력")
    ap.add_argument("--selftest", action="store_true", help="합성 자료로 동작 확인")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.products:
        ap.error("검사할 .dim 경로를 하나 이상 주거나 --selftest 를 쓰라")

    results, failed = [], 0
    for p in args.products:
        try:
            res = inspect(Path(p))
            res["ok"] = True
            results.append(res)
            if not args.quiet and not args.json:
                print(_describe(res))
        except Problem as exc:
            failed += 1
            results.append({"product": p, "ok": False, "error": str(exc)})
            if not args.json:
                print(f"FAIL {Path(p).name}: {exc}", file=sys.stderr)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
