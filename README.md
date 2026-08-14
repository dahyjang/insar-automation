# insar-automation

**InSAR 처리 자동화 도구 모음** — SNAP(ESA SNAP / gpt) 기반 처리를 손으로 클릭하지 않고
스크립트로 돌리기 위한 그래프 템플릿, 드라이버, 검증 도구.

수백 장짜리 스택을 다루다 보면 처리 자체보다 **"조용히 잘못된 채로 끝까지 흘러가는 것"** 이
더 큰 문제가 된다. 이 저장소는 그 지점들에 검증을 끼워 넣는 데 초점이 있다.

> 이 저장소는 **처리 골격**이다. 지역별 파라미터(AOI, 마스터 날짜, 픽셀범위, DEM 선택 등)는
> 대상마다 다르고 실측으로 정해야 하므로 포함하지 않았다. 모든 설정값은 비어 있고,
> 채우지 않으면 실행이 시작되지 않는다.
>
> PS-InSAR(시계열) 쪽 자동화는 별도 저장소 → **[psinsar-automation](https://github.com/dahyjang/psinsar-automation)**

---

## 1. 무엇이 들어 있나

```
graphs/     SNAP GPT 그래프 템플릿 (파라미터는 전부 ${...} 로 외부에서 주입)
bin/        셸 드라이버 — 환경 로더, gpt 래퍼, 롤링 수집, 게이트 기록
python/     검증·산출 도구 — 장면 검색, 픽셀범위 산출, 산출물 무결성, 게이트 집계
config/     설정 템플릿
docs/       처리 흐름과 관례
```

| 그래프 | 하는 일 |
|---|---|
| `01_split_orbit.xml` | SLC → subswath 잘라내기 + 정밀궤도 |
| `02_coreg_ifg.xml` | 정합(ESD 포함) + 간섭도 |
| `03_coreg_ifg_noesd.xml` | 위와 같으나 ESD 없음 — **단일 버스트 스택 전용** |
| `04_merge_subset_export.xml` | subswath 병합 → 지형위상 제거 → 고정 픽셀범위 자르기 → 내보내기 |
| `05_subset_export.xml` | subswath 1개짜리 판 |
| `10_dinsar_pair.xml` | 두 장짜리 차분간섭 — 감김위상 + coherence |
| `11_snaphu_export.xml` | 위상 언래핑 입력 만들기 |
| `12_displacement_tc.xml` | 언래핑 → LOS 변위 → 지형보정 → GeoTIFF |
| `13_incidence_angle.xml` | 화소별 입사각 GeoTIFF |

그래프의 오퍼레이터·파라미터 이름은 SNAP 13.0 의 `gpt <Operator> -h` 출력과 대조해 확인했다.

---

## 2. 왜 이렇게 만들었나 — 조용히 틀어지는 지점들

InSAR 처리에서 값비싼 실패는 대부분 "오류 없이 잘못된 결과"다. 이 저장소의 구조는
그런 사고를 겪고 나서 붙인 방어책의 모음에 가깝다.

**gpt 의 종료코드는 성공을 뜻하지 않는다.**
DEM 타일을 못 받으면 그 구역을 0 으로 채우고 정상 종료한다. 일부 오퍼레이터는 입력이
요건을 못 맞춰도 결과를 상수로 채우고 끝난다. 그래서 `bin/run_graph.sh` 는 종료코드,
로그의 진짜 error, DEM 타일 404 를 각각 따로 본다. 무해한 해상 타일 404 는
허용목록(`OCEAN_TILES`)에 명시할 때만 넘어간다.

**ESD 는 버스트가 하나면 성립하지 않는다.**
Enhanced Spectral Diversity 는 버스트가 겹치는 띠에서 방위 오정합을 잰다. 버스트가
하나뿐이면 그 띠가 없는데, SNAP 은 오류 대신 보정량을 전부 0 으로 채운다. 로그로는 안 보인다.
`python/verify_dimap.py` 가 `linesPerBurst` 로 버스트 수를 추정해 알려주고,
단일 버스트면 `03_coreg_ifg_noesd.xml` 을 써야 한다.

**Subset 범위는 스택마다 새로 구해야 한다.**
쌍마다 지리좌표로 자르면 장면별 기하 차이로 격자가 어긋난다. 그래서 마스터 격자 기준
고정 픽셀범위를 한 번 구해 전 쌍에 쓴다. 다른 스택의 값을 재사용하면 엉뚱한 데를 자르는데,
이건 결과 그림을 볼 때까지 드러나지 않는다. → `python/compute_subset_region.py`

**설정을 잊었을 때 기본값으로 돌아가면 안 된다.**
경로·AOI·마스터 날짜에 기본값이 있으면, 설정을 안 넣었을 때 남의 설정으로 몇 시간짜리
처리가 돈다. `bin/load_env.sh` 는 필수 값이 비어 있으면 거기서 멈춘다.

**디스크가 먼저 죽는다.**
IW SLC 는 한 장에 4~8 GB 다. 100장이면 원본만 수백 GB. `bin/fetch_split_rolling.sh` 는
장면 단위로 [받고 → 자르고 → 원본 삭제] 를 돌아 순간 점유량을 눌러준다.
**split 산출이 실제로 생겼을 때만** 원본을 지운다.

**한 track 만 써야 한다.**
간섭 처리는 같은 궤도에서 같은 각도로 찍은 영상끼리만 성립한다. AOI 검색 결과를 그대로
쓰면 여러 track 이 섞이고, 그러면 정합 자체가 안 된다. `python/scene_search.py` 가
상대궤도를 계산해 걸러주고, track 을 안 주면 후보만 집계하고 멈춘다.

---

## 3. 쓰는 법

### 준비

- ESA SNAP (gpt 포함) — `gpt` 가 PATH 에 있거나 `SNAP_HOME` 을 지정
- Python 3.9+ — `numpy` (픽셀범위 산출), `requests` (장면 검색)
- 언래핑을 할 경우 `snaphu`

```bash
cp config/project.env.template config/project.env
$EDITOR config/project.env          # 값을 채운다. 비어 있으면 실행이 시작되지 않는다.
source bin/load_env.sh
```

### 장면 고르기

```bash
# 1) 먼저 track 후보를 본다 (인증 불필요)
python3 python/scene_search.py --aoi "$WKT_AOI" --start <YYYY-MM-DD> --end <YYYY-MM-DD> \
                               --orbit DESCENDING

# 2) track 을 정해 목록을 뽑는다
python3 python/scene_search.py --aoi "$WKT_AOI" --start <YYYY-MM-DD> --end <YYYY-MM-DD> \
                               --orbit DESCENDING --track <번호> --out scenes.csv
```

`slices` 열이 2 이상인 날짜는 확인이 필요하다. footprint 가 AOI 를 덮어도 **대상 subswath 의
버스트**가 AOI 를 덮는다는 보장은 없다. 그대로 자르면 산출물의 나머지가 0 으로 채워진 채
정상처럼 보인다.

### 수집 + 자르기

```bash
bin/fetch_split_rolling.sh scenes.csv           # 전체
bin/fetch_split_rolling.sh --keep scenes.csv    # 원본 보존
bin/fetch_split_rolling.sh scenes.csv <YYYYMMDD>  # 특정 날짜만
```

중간에 멈춰도 다시 돌리면 끝난 것은 건너뛴다. 자격증명이 필요한 내려받기는 포함하지 않았고,
`DOWNLOAD_CMD` 에 명령 틀을 준다.

### 픽셀범위 정하기

마스터를 한 번 병합/디버스트해 놓고:

```bash
python3 python/compute_subset_region.py --dim <master.dim> --aoi "$WKT_AOI"
# → REGION=... 을 config/project.env 에 적는다
```

### 검증

```bash
python3 python/verify_dimap.py <product.dim>     # 격자·파일크기 일치, 버스트 수
python3 python/gates.py summary                  # 단계별 판정 집계
python3 python/gates.py fails                    # 실패·경고만 (fail 있으면 종료코드 1)
```

각 도구는 `--selftest` 로 자기 동작을 확인할 수 있다 — 자료 없이, 네트워크 없이 돈다.

```bash
python3 python/gates.py selftest
python3 python/verify_dimap.py --selftest
python3 python/compute_subset_region.py --selftest
python3 python/scene_search.py --selftest
```

---

## 4. 결과를 해석하기 전에

**두 장짜리 DInSAR 에서 대기 지연은 침하와 구분되지 않는다.**
수증기가 만드는 위상 지연은 수 cm 에 달하고, 한 쌍만으로는 변형과 분리할 방법이 없다.
단일 페어 결과의 "침하 후보"는 대기일 수 있다. 시계열(PS-InSAR)로 넘어가거나,
최소한 여러 페어에서 공통으로 검출되는지를 봐야 한다.

**`LOS / cos θ` 는 순수 수직 운동을 가정한 근사다.**
수평 성분이 있으면 틀린다. 상·하행 두 궤도가 있어야 수직·동서 성분을 분리할 수 있다.

**InSAR 값은 언제나 상대값이다.**
어딘가를 0 으로 놓고 잰 값이다. 그 기준이 실제로 안정한지는 InSAR 안에서 확인할 수 없다.
GNSS·수준측량 같은 외부 자료와 맞춰봐야 절대값이 된다.

---

## 5. 라이선스

MIT. 자세한 것은 [LICENSE](LICENSE).

SNAP, snaphu 등 외부 도구는 각자의 라이선스를 따른다. 이 저장소는 그 도구들을
호출하는 스크립트와 그래프 정의만 담는다.
