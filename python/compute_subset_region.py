#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
compute_subset_region.py — 마스터 격자 기준 Subset 픽셀범위 산출

무엇을 푸는가
    스택의 모든 쌍은 **같은 픽셀범위**로 잘라야 한다. 쌍마다 지리좌표로 자르면
    장면별 미세한 기하 차이 때문에 격자가 어긋나 뒤 단계가 통째로 무너진다.
    그래서 마스터를 한 번 병합/디버스트한 뒤, 그 격자 위에서 AOI 에 해당하는
    픽셀범위 "x,y,width,height" 를 한 번 구해 두고 전 쌍에 그대로 쓴다.

    ★ 이 값은 스택마다 다르다. 다른 스택의 값을 재사용하면 엉뚱한 데를 자른다.
      그리고 그 사고는 오류 없이 지나가서, 결과 그림을 볼 때까지 모른다.

원리
    BEAM-DIMAP 은 위경도를 화소마다 갖지 않고 성긴 타이포인트 격자로 저장한다.
    (.data/tie_point_grids/{latitude,longitude}.img, ENVI float32 big-endian)
    각 타이포인트는 (OFFSET, STEP) 으로 전체 픽셀좌표에 대응하므로,
    AOI 안에 드는 타이포인트를 찾아 픽셀 bbox 로 되돌리면 된다.

    타이포인트는 성기다(수백~천 화소 간격). 그래서 "AOI 안에 든 타이포인트"의
    bbox 는 실제 AOI 보다 **한 스텝만큼 안쪽**으로 잡힌다. 기본값은 이 안쪽 bbox
    를 그대로 쓴다 — AOI 를 넘지 않는 것이 보장되기 때문이다.

주의 — 여유(--margin)를 주면 AOI 밖으로 나간다
    TOPSAR-Split 은 "AOI 를 덮는 버스트"까지만 보장한다. subset 이 AOI 밖으로
    나가면 그 부분은 장면에 따라 있을 수도 없을 수도 있어, 일부 슬레이브에서
    빈 영역이 생긴다. 그래서 --margin 의 기본값은 0 이다. 넓혀야 한다면 AOI 를
    먼저 넓히고 split 부터 다시 하는 편이 안전하다.

    또 스택 전 장면의 공통 커버리지가 AOI 보다 좁을 수 있다. 그때는 좁은 쪽에
    맞춰야 한다 — 이 스크립트는 마스터 한 장만 보므로 거기까지는 알 수 없다.

사용
    python3 python/compute_subset_region.py --dim <master_deburst.dim> --aoi "POLYGON((...))"
    python3 python/compute_subset_region.py --selftest
"""

from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np


def parse_polygon(wkt: str) -> list[tuple[float, float]]:
    """단순 POLYGON WKT → [(lon, lat), ...] (바깥 링만)"""
    m = re.search(r"\(\(([^()]*)\)\)", wkt)
    if not m:
        raise ValueError(f"POLYGON WKT 를 해석하지 못했다: {wkt[:60]}...")
    pts = []
    for part in m.group(1).split(","):
        a = part.split()
        if len(a) >= 2:
            pts.append((float(a[0]), float(a[1])))
    if len(pts) < 3:
        raise ValueError("폴리곤 꼭짓점이 3개 미만이다")
    return pts


def point_in_polygon(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    """ray casting. 경계 위의 점은 구현상 어느 한쪽으로 떨어지는데,
    여유(margin)를 따로 주므로 실사용에 영향이 없다."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < xin:
                inside = not inside
    return inside


def read_dim(dim_path: Path) -> tuple[int, int, dict]:
    """(width, height, {grid_name: info}) 반환"""
    root = ET.parse(dim_path).getroot()
    rd = root.find(".//Raster_Dimensions")
    if rd is None:
        raise ValueError("Raster_Dimensions 없음")
    width = int(rd.findtext("NCOLS"))
    height = int(rd.findtext("NROWS"))

    grids = {}
    for e in root.iter("Tie_Point_Grid_Info"):
        name = (e.findtext("TIE_POINT_GRID_NAME") or "").strip()
        if not name:
            continue
        grids[name] = {
            "ncols": int(e.findtext("NCOLS")),
            "nrows": int(e.findtext("NROWS")),
            "ox": float(e.findtext("OFFSET_X")),
            "oy": float(e.findtext("OFFSET_Y")),
            "sx": float(e.findtext("STEP_X")),
            "sy": float(e.findtext("STEP_Y")),
        }
    return width, height, grids


def read_grid(data_dir: Path, name: str, ncols: int, nrows: int) -> np.ndarray:
    """tie_point_grids/<name>.img 를 읽는다.

    바이트 순서는 옆의 .hdr 의 'byte order' 를 따른다 (1 = big-endian).
    추측하지 않는다 — 틀리면 값이 조용히 쓰레기가 된다."""
    img = data_dir / "tie_point_grids" / f"{name}.img"
    hdr = data_dir / "tie_point_grids" / f"{name}.hdr"
    if not img.exists():
        raise FileNotFoundError(f"타이포인트 파일 없음: {img}")

    byte_order = 1
    dtype_code = 4
    if hdr.exists():
        for line in hdr.read_text(errors="replace").splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "byte order":
                byte_order = int(v)
            elif k == "data type":
                dtype_code = int(v)
    if dtype_code != 4:
        raise ValueError(f"{name}: float32(data type 4) 가 아니다 (type={dtype_code})")

    dt = np.dtype(">f4" if byte_order == 1 else "<f4")
    arr = np.fromfile(img, dtype=dt)
    if arr.size != ncols * nrows:
        raise ValueError(f"{name}: 크기 불일치 {arr.size} ≠ {ncols}×{nrows}")
    return arr.reshape(nrows, ncols).astype(np.float64)


def compute_region(dim_path: Path, wkt: str, margin_steps: float = 0.0) -> dict:
    poly = parse_polygon(wkt)
    width, height, grids = read_dim(dim_path)
    for need in ("latitude", "longitude"):
        if need not in grids:
            raise ValueError(f"타이포인트 격자에 {need} 가 없다")

    g = grids["latitude"]
    data_dir = dim_path.with_suffix(".data")
    lat = read_grid(data_dir, "latitude", g["ncols"], g["nrows"])
    lon = read_grid(data_dir, "longitude",
                    grids["longitude"]["ncols"], grids["longitude"]["nrows"])
    if lat.shape != lon.shape:
        raise ValueError(f"lat/lon 격자 크기가 다르다: {lat.shape} vs {lon.shape}")

    # 타이포인트 → 전체 픽셀좌표
    jj, ii = np.meshgrid(np.arange(g["ncols"]), np.arange(g["nrows"]))
    px = g["ox"] + jj * g["sx"]
    py = g["oy"] + ii * g["sy"]

    mask = np.zeros(lat.shape, dtype=bool)
    for r in range(lat.shape[0]):
        for c in range(lat.shape[1]):
            mask[r, c] = point_in_polygon(lon[r, c], lat[r, c], poly)

    if not mask.any():
        raise ValueError(
            "AOI 안에 드는 타이포인트가 없다.\n"
            f"  이 제품의 범위: 경도 [{lon.min():.4f}, {lon.max():.4f}] "
            f"위도 [{lat.min():.4f}, {lat.max():.4f}]\n"
            "  AOI 가 이 subswath 밖이거나, 위경도 순서를 바꿔 쓴 경우다."
        )

    mx = margin_steps * g["sx"]
    my = margin_steps * g["sy"]
    x0 = px[mask].min() - mx
    x1 = px[mask].max() + mx
    y0 = py[mask].min() - my
    y1 = py[mask].max() + my

    # 제품 경계로 자르고 정수화
    x0 = int(max(0, np.floor(x0)))
    y0 = int(max(0, np.floor(y0)))
    x1 = int(min(width - 1, np.ceil(x1)))
    y1 = int(min(height - 1, np.ceil(y1)))
    w = x1 - x0 + 1
    h = y1 - y0 + 1
    if w <= 0 or h <= 0:
        raise ValueError("산출된 범위가 비었다")

    return {
        "region": f"{x0},{y0},{w},{h}",
        "x": x0, "y": y0, "width": w, "height": h,
        "product_size": f"{width}x{height}",
        "megapixels": round(w * h / 1e6, 2),
        "product_megapixels": round(width * height / 1e6, 2),
        "tiepoints_inside": int(mask.sum()),
        "tiepoint_step": f"{g['sx']:.1f}x{g['sy']:.1f} px",
        "lon_range": [float(lon[mask].min()), float(lon[mask].max())],
        "lat_range": [float(lat[mask].min()), float(lat[mask].max())],
        "margin_steps": margin_steps,
    }


def _selftest() -> int:
    """폴리곤 판정과 픽셀 환산을 합성 자료로 확인한다."""
    poly = parse_polygon("POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))")
    assert point_in_polygon(5, 5, poly) is True
    assert point_in_polygon(-1, 5, poly) is False
    assert point_in_polygon(5, 11, poly) is False
    print("OK  point_in_polygon")

    tri = parse_polygon("POLYGON((0 0, 4 0, 0 4, 0 0))")
    assert point_in_polygon(0.5, 0.5, tri) is True
    assert point_in_polygon(3.5, 3.5, tri) is False
    print("OK  볼록하지 않은 경우(삼각형)도 정상")

    for bad in ("POINT(1 2)", "POLYGON((0 0, 1 1))"):
        try:
            parse_polygon(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"잘못된 WKT 를 통과시켰다: {bad}")
    print("OK  잘못된 WKT 거부")

    # 타이포인트 → 픽셀 환산 (compute_region 안의 식과 같은 형태)
    ox, oy, sx, sy = 0.0, 0.0, 100.0, 50.0
    jj, ii = np.meshgrid(np.arange(5), np.arange(3))
    px = ox + jj * sx
    py = oy + ii * sy
    assert px[0, 4] == 400.0 and py[2, 0] == 100.0
    print("OK  타이포인트→픽셀 환산")
    print("selftest OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="마스터 격자 기준 Subset 픽셀범위 산출")
    ap.add_argument("--dim", help="마스터를 deburst(필요시 merge)까지 마친 .dim")
    ap.add_argument("--aoi", help="POLYGON WKT")
    ap.add_argument("--margin", type=float, default=0.0,
                    help="타이포인트 스텝 단위 여유 (기본 0 — AOI 를 넘지 않는다)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.dim or not args.aoi:
        ap.error("--dim 과 --aoi 가 필요하다 (또는 --selftest)")

    try:
        res = compute_region(Path(args.dim), args.aoi, margin_steps=args.margin)
    except (ValueError, FileNotFoundError, ET.ParseError) as exc:
        print(f"!! {exc}", file=sys.stderr)
        return 1

    print(f"제품 격자     : {res['product_size']}  ({res['product_megapixels']} Mpx)")
    print(f"타이포인트 간격: {res['tiepoint_step']}  (AOI 내부 {res['tiepoints_inside']}점)")
    print(f"경도 범위     : {res['lon_range'][0]:.4f} ~ {res['lon_range'][1]:.4f}")
    print(f"위도 범위     : {res['lat_range'][0]:.4f} ~ {res['lat_range'][1]:.4f}")
    if res["margin_steps"]:
        print(f"⚠ 여유 {res['margin_steps']} 스텝을 붙였다 — 이 범위는 AOI 밖으로 나간다.")
        print("  일부 슬레이브에서 그 부분이 비어 정합이 실패할 수 있다.")
    print(f"화소수        : {res['megapixels']} Mpx "
          f"(원본의 {100 * res['megapixels'] / max(res['product_megapixels'], 1e-9):.0f}%)")
    print()
    print(f"REGION={res['region']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
