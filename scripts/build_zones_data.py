#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
建置高精準度 GIS 路邊租還（隨租隨還）營運範圍圖資 (data/zones.json)

資料來源與幾何拓撲方法：
1. OpenStreetMap 台灣縣市鄉鎮市區真實行政區界與海岸線 (admin_level=7 / 8)
   - 精準貼齊台灣海岸線、河口與縣市行政區邊界，零溢入海面、零自交錯 (is_valid=True)。
2. OpenStreetMap 全台都會街廓基礎設施密度點雲 (traffic_signals + parking + convenience)
   結合本地真實共享汽車與軌道車站座標 (irent_stations + uride_stations + metro_stations)，
   透過形態學閉運算 (Morphological Closing) 描繪連續都會建成區路網。
3. OpenStreetMap 山林保護區向量圖資 (natural=wood / landuse=forest, 連續面積 >= 0.46 km²)
   自動挖除市區邊緣無路邊公有停車格之山坡林地（如大安福州山／辛亥山區、信義四獸山、
   士林北投陽明山系、內湖金面山、文山仙跡岩／貓空、五股八里觀音山、北屯大坑山區、
   高雄柴山／壽山與半屏山等），同時完整保留大安森林公園、松山機場等市區內部街廓。
4. Shapely 嚴格布林拓撲分解：
   - maskRings       : iRent ∪ GoSmart 聯集之互不重疊環（供暗色遮罩 evenodd 挖空與內部山林島回填）
   - iRentMaskRings  : 單獨檢視 iRent 時之遮罩環
   - goSmartMaskRings: 單獨檢視格上 GoSmart 時之遮罩環
   - Overlap         : iRent ∩ GoSmart（雙北桃核心雙平台路邊隨還重疊區）
   - iRentOnly       : iRent \\ GoSmart（iRent 獨佔路邊隨還區：北北基桃竹外圍、台中、台南、高雄）
   - GoSmartOnly     : GoSmart \\ iRent
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree
from shapely import set_precision
from shapely.geometry import LineString, MultiPoint, MultiPolygon, Point, Polygon
from shapely.ops import polygonize, unary_union
from shapely.validation import make_valid

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

# 台灣本島裁切框（自動排除旗津區代管之東沙／南沙群島及外海遠洋離島）
MAIN_ISLAND_BOX = Polygon([
    (119.98, 22.42),
    (122.03, 22.42),
    (122.03, 25.33),
    (119.98, 25.33),
])

# 100% 平地核心都會行政區（OSM relation ID）：全區平地街廓完整納入，再由山林圖層微調邊緣山丘
FULL_FLAT_IDS = {
    # 臺北市平地核心（大安、信義交由街廓＋山林裁切，以精準排除福州山與四獸山）
    2822030,  # 大同區
    2822029,  # 中山區
    2881029,  # 松山區（含松山機場完整街廓）
    2783061,  # 中正區
    2782528,  # 萬華區
    # 新北市平地核心
    2783510,  # 板橋區
    2783511,  # 永和區
    2869399,  # 三重區
    2869400,  # 蘆洲區
    # 基隆市港區核心
    3585233,  # 仁愛區
    # 臺中市平地核心
    2961869,  # 中區
    2961750,  # 西區
    2961859,  # 北區
    2958135,  # 東區
    2958047,  # 南區
    # 臺南市平地核心
    2162125,  # 中西區
    2162450,  # 北區
    2162104,  # 東區
    # 高雄市平地核心
    2106566,  # 新興區
    2106395,  # 前金區
    2106257,  # 鹽埕區
    2106534,  # 苓雅區
    2106383,  # 三民區
}

# iRent 汽車路邊租還（隨租隨還）三大營運區涵蓋之行政區基底（OSM relation ID）
IRENT_REGION_IDS = {
    "north": [
        # 臺北市 12 區
        2822030, 2822029, 2881029, 2783061, 2782528,
        2869465, 2881027, 2905065, 2881028, 2905066, 2905064, 2881105,
        # 新北市 20 都會／河谷／海岸核准營運區（排除烏來、坪林、石碇、平溪、雙溪、貢寮無路邊隨還山區）
        2783510, 2783511, 2869399, 2869400,
        2783060, 2878927, 2878929, 2878925, 2878928, 2878926, 1296139, 1296142,
        2783614, 2790384, 2878930, 2858710, 2782461, 1298302, 1297097, 1298303,
        # 基隆市 7 區
        3585233, 3585236, 3585235, 3585913, 3585914, 3585232, 3585006,
        # 桃園市 11 都會走廊行政區（排除復興山區與新屋偏鄉農區）
        2665196, 1526714, 3506753, 2539146, 2548289, 2665195, 2701538,
        3507526, 3425979, 3424909, 3507527,
        # 新竹市 3 區 + 新竹縣科技都會走廊（竹北、新豐、湖口、竹東、寶山竹科北側）
        3511327, 3511326, 3511328,
        2912442, 2912441, 2912440, 3511330, 3509837,
    ],
    "central": [
        # 臺中市都會盆地與海線走廊 20 區（排除和平山區、新社東勢外圍山區）
        2961869, 2961750, 2961859, 2958135, 2958047,
        2960369, 2961762, 2959946, 2958003, 2955698, 2958281, 2958207,
        2960300, 2960313, 2960240, 2960278, 2958311, 2960420, 2959620, 2958505,
    ],
    "south": [
        # 臺南市都會區＋南科＋高鐵沙崙生活圈 11 區
        2162125, 2162450, 2162104,
        2417095, 2153465, 2417094, 2162448, 2162097, 2162418, 2210364, 2222051,
        # 高雄市都會生活圈 18 區
        2106566, 2106395, 2106257, 2106534, 2106383,
        2106258, 2106266, 2106606, 2106835, 2106299, 2106746, 2106668,
        2106956, 2106851, 2118793, 2106341, 2108620, 2119900,
    ],
}

# 格上 GoSmart 路邊租還（隨租隨還）雙北營業範圍街道級精準多邊形
# 依據官方 GoSmart App「【異站租還】還車範圍」實機擷取之雙北青色路邊公有停車格邊界（共 8 個獨立街廓區塊）：
# 1. 臺北市核心區：
#    - 北界：民族西路 → 民族東路 → 建國北路 → 民權東路三～四段（嚴格排除臺北松山機場、大直、圓山、士林、北投）
#            → 塔悠路 → 松河街／環東大道南側東延至南港經貿園區北側（嚴格排除內湖全區）。
#    - 西界：淡水河／新店溪東岸（大同、萬華、中正至公館）。
#    - 東南／南界：公館 → 基隆路四段／三段／二段高架道路（臥龍街東南側與福州山在界外）→ 信義路五段南側（台北101、松勤街在內，
#                  吳興街山側與四獸山在外）→ 松德路 → 忠孝東路五～七段南側至南港展覽館（嚴格排除舊莊山區與文山全區）。
# 2. 蘆洲＋三重東岸區塊：二重疏洪道東岸堤防（疏洪東路）以東至淡水河西岸（二重疏洪道本身為空白分隔帶）。
# 3. 新莊區塊：新北大道二～四段以南（排除五股、泰山北側）、二重疏洪道西岸（含湯城園區）與大漢溪以北，西至輔大／貴子路／下新莊丹鳳（迴龍東側）。
# 4. 樹林火車站核心小區塊：樹林車站周邊核心街廓（中山路／博愛街／保安街／鎮前街／中華路北段獨立斜長方框）。
# 5. 板橋＋永和＋中和平地＋土城核心走廊區塊：大漢溪東岸涵蓋板橋市區、永和全區、中和平地（南至南勢角興南路北側）、土城海山～永寧金城路與中央路走廊。
# 6. 新店核心市區區塊：景美溪以南涵蓋大坪林 → 七張 → 寶橋路／寶中路 → 十四張／央北重劃區 → 新店市區北新路／中正路 → 碧潭東岸青潭北側（排除安坑）。
# 7a & 7b. 汐止兩塊獨立小區塊：社后中興路／福德一二路商圈小框 ＋ 汐科（東科）～汐止車站大同路／新台五路商圈小框。
# 8. 林口新市鎮（新北市境內）區塊：國道1號林口交流道以北（嚴格限於新北市林口區文化一～北路／忠孝路／仁愛路核心街廓，不跨入桃園龜山）。

def build_gosmart_street_geom(dist_geoms: dict[int, Polygon | MultiPolygon], irent_geom) -> Polygon | MultiPolygon:
    def clip_with_districts(poly_lonlat: list[tuple[float, float]], dist_ids: list[int], close_r: float = 0.0007):
        raw_poly = make_valid(Polygon(poly_lonlat))
        parts = [dist_geoms[i] for i in dist_ids if i in dist_geoms]
        if not parts:
            return raw_poly
        d_union = make_valid(unary_union(parts).buffer(close_r, resolution=4).buffer(-close_r, resolution=4))
        return make_valid(raw_poly.intersection(d_union))

    # 1. 臺北市核心區（大同、中山、松山、中正、萬華、大安、信義、南港之街道級裁切）
    tpe_core_ids = [2822030, 2822029, 2881029, 2783061, 2782528, 2869465, 2881027, 2881028]
    tpe_core_box = [
        (121.4850, 25.0686),
        (121.5200, 25.0686),  # 民族西路 → 民族東路
        (121.5370, 25.0686),  # 民族東路／建國北路口
        (121.5370, 25.0623),  # 沿建國北路南下至民權東路三段口
        (121.5525, 25.0623),  # 民權東路三～四段（松山機場南緣，排除松山機場！）
        (121.5642, 25.0623),  # 民權東路四段／塔悠路口
        (121.5668, 25.0562),  # 塔悠路南下
        (121.5738, 25.0515),  # 塔悠路／八德路四段／饒河街口（松河街起點）
        (121.5825, 25.0522),  # 基隆河南岸／環東大道南側
        (121.5945, 25.0558),  # 南港重陽路北側河岸
        (121.6085, 25.0598),  # 南港經貿園區北側
        (121.6192, 25.0602),  # 南港展覽館東北角
        (121.6195, 25.0542),  # 南港展覽館／研究院路一段北段
        (121.6130, 25.0518),  # 忠孝東路七段南側
        (121.6010, 25.0485),  # 忠孝東路六段／昆陽南側（排除舊莊山區）
        (121.5865, 25.0432),  # 後山埤／忠孝東路五段南側
        (121.5815, 25.0402),  # 春光公園／林口街南側
        (121.5762, 25.0355),  # 松德路／信義路六段北側（排除象山／四獸山）
        (121.5712, 25.0305),  # 松仁路／莊敬路（排除吳興街東南山麓）
        (121.5645, 25.0298),  # 台北101／信義路五段／松勤街南側
        (121.5580, 25.0298),  # 信義路四段／基隆路二段口
        (121.5542, 25.0260),  # 基隆路二段／和平東路三段口（六張犁北側）
        (121.5462, 25.0190),  # 基隆路三段高架（排除臥龍街東南側與福州山）
        (121.5378, 25.0128),  # 基隆路四段／公館圓環
        (121.5310, 25.0098),  # 公館水源路河岸
        (121.4850, 25.0120),
    ]
    p_tpe = clip_with_districts(tpe_core_box, tpe_core_ids)

    # 2. 蘆洲＋三重東岸區塊（二重疏洪道東岸疏洪東路以東）
    luzhou_sanchong_box = [
        (121.4635, 25.1030),
        (121.4598, 25.0920),
        (121.4612, 25.0815),
        (121.4692, 25.0718),
        (121.4748, 25.0608),
        (121.4808, 25.0498),
        (121.4868, 25.0435),
        (121.5200, 25.0435),
        (121.5200, 25.1050),
    ]
    p_lzs = clip_with_districts(luzhou_sanchong_box, [2869400, 2869399])

    # 3. 新莊區塊（新北大道以南、二重疏洪道西岸湯城至下新莊丹鳳，含貴子路交界，排除五股與泰山北段）
    xinzhuang_box = [
        (121.4372, 25.0628),
        (121.4520, 25.0630),
        (121.4660, 25.0630),
        (121.4682, 25.0540),
        (121.4718, 25.0468),
        (121.4600, 25.0365),
        (121.4480, 25.0260),
        (121.4345, 25.0125),
        (121.4255, 25.0045),
        (121.4185, 25.0075),
        (121.4188, 25.0175),
        (121.4125, 25.0215),
        (121.4150, 25.0285),
        (121.4235, 25.0375),
        (121.4368, 25.0465),
    ]
    p_xz = clip_with_districts(xinzhuang_box, [2878927, 2878929])

    # 4. 樹林火車站核心小區塊（獨立斜長方框）
    shulin_box = [
        (121.4282, 25.0012),
        (121.4338, 24.9965),
        (121.4206, 24.9838),
        (121.4142, 24.9885),
    ]
    p_sl = clip_with_districts(shulin_box, [2790384])

    # 5. 板橋＋永和＋中和平地＋土城核心走廊區塊
    bq_zy_tc_box = [
        (121.4820, 25.0410),
        (121.4580, 25.0330),
        (121.4480, 25.0225),
        (121.4445, 25.0080),
        (121.4375, 24.9875),
        (121.4305, 24.9715),
        (121.4348, 24.9655),
        (121.4475, 24.9720),
        (121.4635, 24.9805),
        (121.4785, 24.9858),
        (121.4950, 24.9862),
        (121.5065, 24.9852),
        (121.5150, 24.9825),
        (121.5285, 24.9895),
        (121.5330, 25.0080),
        (121.5220, 25.0240),
        (121.4950, 25.0390),
    ]
    p_bzt = clip_with_districts(bq_zy_tc_box, [2783510, 2783511, 2783060, 2783614])

    # 6. 新店核心市區區塊（大坪林～七張～寶橋／寶中～央北／十四張～新店市區～碧潭東岸，排除安坑）
    xindian_box = [
        (121.5345, 24.9895),
        (121.5438, 24.9878),
        (121.5492, 24.9815),
        (121.5472, 24.9750),
        (121.5442, 24.9665),
        (121.5415, 24.9565),
        (121.5388, 24.9522),
        (121.5355, 24.9535),
        (121.5332, 24.9665),
        (121.5248, 24.9760),
        (121.5268, 24.9840),
    ]
    p_xd = clip_with_districts(xindian_box, [2782461])

    # 7a & 7b. 汐止社后小框 ＋ 汐科～汐止車站小框
    xizhi_shehou_box = [
        (121.6275, 25.0640),
        (121.6318, 25.0725),
        (121.6392, 25.0705),
        (121.6378, 25.0628),
        (121.6320, 25.0622),
    ]
    xizhi_xike_box = [
        (121.6442, 25.0608),
        (121.6495, 25.0652),
        (121.6590, 25.0685),
        (121.6665, 25.0748),
        (121.6725, 25.0722),
        (121.6675, 25.0655),
        (121.6565, 25.0622),
        (121.6485, 25.0592),
    ]
    p_xz1 = clip_with_districts(xizhi_shehou_box, [1297097])
    p_xz2 = clip_with_districts(xizhi_xike_box, [1297097])

    # 8. 林口新市鎮（新北市境內）區塊（國道1號林口交流道以北，不跨入桃園龜山）
    linkou_box = [
        (121.3545, 25.0672),
        (121.3550, 25.0722),
        (121.3742, 25.0865),
        (121.3835, 25.0792),
        (121.3962, 25.0795),
        (121.3962, 25.0752),
        (121.3825, 25.0752),
        (121.3688, 25.0672),
    ]
    p_lk = clip_with_districts(linkou_box, [2878928])

    raw_gs = make_valid(unary_union([p_tpe, p_lzs, p_xz, p_sl, p_bzt, p_xd, p_xz1, p_xz2, p_lk]))
    clipped_gs = make_valid(raw_gs.intersection(irent_geom))
    return make_valid(unary_union(extract_polygons(clipped_gs, min_area=0.000040)))


def fetch_overpass(query: str, cache_dir: Path | None, cache_filename: str) -> dict:
    if cache_dir is not None:
        cache_path = cache_dir / cache_filename
        if cache_path.exists() and cache_path.stat().st_size > 1000:
            print(f"  [Cache] 讀取快取 {cache_path.name}")
            with open(cache_path, "r", encoding="utf-8") as f:
                return json.load(f)

    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            print(f"  [Overpass] 查詢 {endpoint} ({cache_filename}) ...")
            req = urllib.request.Request(
                endpoint,
                data=payload,
                headers={"User-Agent": "TaiwanCarsharingMapGISBuilder/2.0"},
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                raw = resp.read().decode("utf-8")
            obj = json.loads(raw)
            if cache_dir is not None:
                cache_dir.mkdir(parents=True, exist_ok=True)
                with open(cache_dir / cache_filename, "w", encoding="utf-8") as f:
                    f.write(raw)
            return obj
        except Exception as exc:
            print(f"  [Warn] {endpoint} 失敗: {exc}")
            last_err = exc
            time.sleep(2)
    raise RuntimeError(f"所有 Overpass 端點皆失敗: {last_err}")


def extract_polygons(geom, min_area: float = 0.0) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    geom = make_valid(geom)
    polys: list[Polygon] = []
    if isinstance(geom, Polygon):
        polys = [geom]
    elif isinstance(geom, MultiPolygon):
        polys = list(geom.geoms)
    else:
        for sub in getattr(geom, "geoms", []):
            if isinstance(sub, Polygon):
                polys.append(sub)
            elif isinstance(sub, MultiPolygon):
                polys.extend(sub.geoms)
    return [p for p in polys if not p.is_empty and p.area >= min_area]


def relation_to_geom(rel: dict, min_part_area: float = 0.00004):
    outers, inners = [], []
    for m in rel.get("members", []):
        if m.get("type") == "way" and "geometry" in m:
            coords = [(pt["lon"], pt["lat"]) for pt in m["geometry"]]
            if len(coords) >= 2:
                if m.get("role") == "inner":
                    inners.append(LineString(coords))
                else:
                    outers.append(LineString(coords))
    if not outers:
        return None
    outer_polys = list(polygonize(unary_union(outers)))
    if not outer_polys:
        return None
    geom = make_valid(unary_union(outer_polys))
    if inners:
        inner_polys = list(polygonize(unary_union(inners)))
        if inner_polys:
            geom = make_valid(geom.difference(make_valid(unary_union(inner_polys))))
    geom = make_valid(geom.intersection(MAIN_ISLAND_BOX))
    polys = extract_polygons(geom, min_area=min_part_area)
    return make_valid(unary_union(polys)) if polys else None


def build_mountain_forest_mask(forest_elements: list[dict], station_pts_lonlat: np.ndarray):
    """
    將 OSM natural=wood / landuse=forest 轉為連續山林遮罩：
    - 僅保留連續山林面積 >= 0.000038 deg²（約 0.42 km²）之山區林地，
      不會誤傷市區行道樹或小型鄰里綠地（且大安森林公園屬 leisure=park 亦不受影響）。
    - 內縮 0.00028 deg（約 30m）並避開實際租車站點周邊 120m，
      確保山麓沿線街道（如大安臥龍街、信義象山麓、鼓山萬壽路外緣）合法車格完整保留於營運區內。
    """
    raw_polys: list[Polygon] = []
    for el in forest_elements:
        etype = el.get("type")
        if etype == "way":
            geom_pts = el.get("geometry")
            if not geom_pts or len(geom_pts) < 4:
                continue
            lons = [p["lon"] for p in geom_pts]
            lats = [p["lat"] for p in geom_pts]
            # 快速略過 < ~180m 的零星小樹叢，大幅加速 union
            if (max(lons) - min(lons)) < 0.0016 and (max(lats) - min(lats)) < 0.0016:
                continue
            if geom_pts[0]["lon"] != geom_pts[-1]["lon"] or geom_pts[0]["lat"] != geom_pts[-1]["lat"]:
                continue
            poly = Polygon([(p["lon"], p["lat"]) for p in geom_pts])
            if not poly.is_valid:
                poly = make_valid(poly)
            raw_polys.extend(extract_polygons(poly, min_area=0.000002))
        elif etype == "relation":
            g = relation_to_geom(el, min_part_area=0.000005)
            if g is not None:
                raw_polys.extend(extract_polygons(g, min_area=0.000005))

    if not raw_polys:
        return Polygon()

    merged = make_valid(unary_union(raw_polys))
    # 僅保留面積 >= 0.000038 deg² (~0.42 km²) 的成片山林（如福州山+芳蘭山系、四獸山、劍潭山、仙跡岩、觀音山、大坑山、柴山、半屏山）
    major_forests = extract_polygons(merged, min_area=0.000038)
    if not major_forests:
        return Polygon()

    forest_union = make_valid(unary_union(major_forests))
    # 往山林內部退縮 ~22m，避免切到緊貼山邊的馬路（如臥龍街、辛亥路、鼓山路）
    eroded = make_valid(forest_union.buffer(-0.00020, resolution=4))
    major_eroded = extract_polygons(eroded, min_area=0.000025)
    if not major_eroded:
        return Polygon()

    result = make_valid(unary_union(major_eroded))
    if len(station_pts_lonlat) > 0:
        st_guard = MultiPoint([Point(x, y) for x, y in station_pts_lonlat]).buffer(0.0011, resolution=4)
        result = make_valid(result.difference(st_guard))
    return result


def build_regional_urban_geom(
    region_dist_ids: list[int],
    flat_ids: set[int],
    dist_geoms: dict[int, Polygon | MultiPolygon],
    dense_pts: np.ndarray,
    extra_pts: np.ndarray,
    forest_mask,
    keep_station_pts: list[Point],
    pt_buffer: float = 0.0031,
    close_expand: float = 0.0037,
    close_erode: float = 0.0034,
    min_poly_area: float = 0.00028,
    max_fill_hole_area: float = 0.0025,
):
    domain_parts = [dist_geoms[i] for i in region_dist_ids if i in dist_geoms]
    if not domain_parts:
        return Polygon()
    domain = make_valid(unary_union(domain_parts))
    # 微幅閉合行政區河道接縫 (~90m)，但不外擴海岸線
    domain_closed = make_valid(domain.buffer(0.0009, resolution=4).buffer(-0.0009, resolution=4))
    minx, miny, maxx, maxy = domain_closed.bounds

    # 擷取該大區 bbox 內的點雲並以 ~85m 網格去重，兼顧高精度與極速運算
    all_pts = np.vstack([dense_pts, extra_pts]) if len(extra_pts) > 0 else dense_pts
    in_box = (
        (all_pts[:, 0] >= minx - 0.02)
        & (all_pts[:, 0] <= maxx + 0.02)
        & (all_pts[:, 1] >= miny - 0.02)
        & (all_pts[:, 1] <= maxy + 0.02)
    )
    sub_pts = all_pts[in_box]
    grid_pts = np.unique(np.round(sub_pts / 0.0008) * 0.0008, axis=0)

    mp = MultiPoint([Point(x, y) for x, y in grid_pts])
    urban_blob = mp.buffer(pt_buffer, resolution=6).buffer(close_expand, resolution=6).buffer(-close_erode, resolution=6)

    flat_parts = [dist_geoms[i] for i in region_dist_ids if (i in flat_ids and i in dist_geoms)]
    if flat_parts:
        flat_union = make_valid(unary_union(flat_parts).buffer(0.0009, resolution=4).buffer(-0.0009, resolution=4))
        combined = make_valid(unary_union([flat_union, urban_blob]))
    else:
        combined = make_valid(urban_blob)

    clipped = make_valid(combined.intersection(domain_closed))

    # 先填補市區內部小型孔洞（如機場跑道、大型公園、河道 < ~5.5 km²）
    filled_polys = []
    for p in extract_polygons(clipped, min_area=0.00005):
        kept_holes = [h for h in p.interiors if Polygon(h).area >= max_fill_hole_area]
        filled_polys.append(Polygon(p.exterior, kept_holes))
    if not filled_polys:
        return Polygon()
    geom = make_valid(unary_union(filled_polys))

    # 再精準扣除真實山林保護區（福州山、四獸山、陽明山、觀音山、仙跡岩、大坑山、柴山、半屏山等）
    if forest_mask is not None and not forest_mask.is_empty:
        local_forest = make_valid(forest_mask.intersection(Point((minx + maxx) / 2, (miny + maxy) / 2).buffer(max(maxx - minx, maxy - miny))))
        if not local_forest.is_empty:
            geom = make_valid(geom.difference(local_forest))

    # 清除破碎山區孤立小塊，但保留含有 >= 2 個實際共享車站點的衛星市鎮聚落
    final_polys = []
    for p in extract_polygons(geom, min_area=0.00006):
        has_stations = False
        if p.area < min_poly_area and keep_station_pts:
            cnt = sum(1 for sp in keep_station_pts if p.contains(sp))
            has_stations = cnt >= 2
        if p.area >= min_poly_area or has_stations:
            # 清除山林裁切後可能殘留的極微小碎孔 (< 0.25 km²)
            clean_holes = [h for h in p.interiors if Polygon(h).area >= 0.000022]
            final_polys.append(Polygon(p.exterior, clean_holes))

    return make_valid(unary_union(final_polys)) if final_polys else Polygon()


def ring_to_latlng(coords, decimals: int = 4) -> list[list[float]]:
    pts = [[round(lat, decimals), round(lon, decimals)] for lon, lat in coords]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    # 移除連續重複頂點
    dedup = []
    for pt in pts:
        if not dedup or dedup[-1] != pt:
            dedup.append(pt)
    return dedup


def classify_region_label(poly: Polygon, prefix: str) -> str:
    c = poly.representative_point()
    lat, lon = c.y, c.x
    if lat >= 24.68:
        if lon >= 121.67 and lat >= 25.05:
            area_name = "基隆／瑞芳都會區"
        elif lat >= 25.14 and lon <= 121.50:
            area_name = "淡水／八里都會區"
        elif lon <= 121.08 and lat <= 24.93:
            area_name = "新竹市／竹北科技走廊"
        elif lon <= 121.33 and lat <= 25.09:
            area_name = "桃園都會生活圈"
        else:
            area_name = "北北基桃竹核心生活圈"
    elif lat >= 23.80:
        area_name = "臺中都會生活圈"
    elif lat >= 22.88:
        area_name = "臺南都會／南科高鐵生活圈"
    else:
        area_name = "高雄都會生活圈"
    return f"{prefix} ({area_name})"


def geom_to_zone_entries(geom, color: str, prefix: str, tol: float = 0.00032, min_area: float = 0.000040) -> list[dict]:
    if geom is None or geom.is_empty:
        return []
    simplified = make_valid(geom.simplify(tol, preserve_topology=True))
    snapped = make_valid(set_precision(simplified, grid_size=0.0001))
    polys = sorted(extract_polygons(snapped, min_area=min_area), key=lambda p: -p.area)
    entries = []
    for poly in polys:
        ext = ring_to_latlng(poly.exterior.coords)
        if len(ext) < 3:
            continue
        holes = []
        for interior in poly.interiors:
            if Polygon(interior).area >= 0.000025:
                hr = ring_to_latlng(interior.coords)
                if len(hr) >= 3:
                    holes.append(hr)
        # coords 統一採用多環格式 [outerRing, ...holeRings]，Leaflet L.polygon 原生支援挖洞渲染
        rings = [ext] + holes
        entries.append({
            "name": classify_region_label(poly, prefix),
            "color": color,
            "coords": rings,
        })
    return entries


def geom_to_mask_rings(geom, tol: float = 0.00032, min_area: float = 0.000040) -> list[list[list[float]]]:
    """
    將互不重疊的聯集 MultiPolygon 轉為 evenodd 暗色遮罩環清單：
    - 外環 (exterior) 使遮罩由暗翻亮（營運區挖空）
    - 內洞 (interiors，如被市區包圍的山林保護區) 使遮罩由亮翻暗（山區重新上暗色遮罩）
    透過 GEOS set_precision(grid_size=0.0001) 保證四位小數捨入後 100% 無自交錯！
    """
    if geom is None or geom.is_empty:
        return []
    simplified = make_valid(geom.simplify(tol, preserve_topology=True))
    snapped = make_valid(set_precision(simplified, grid_size=0.0001))
    rings: list[list[list[float]]] = []
    for poly in sorted(extract_polygons(snapped, min_area=min_area), key=lambda p: -p.area):
        ext = ring_to_latlng(poly.exterior.coords)
        if len(ext) >= 3:
            rings.append(ext)
        for interior in poly.interiors:
            if Polygon(interior).area >= 0.000025:
                hr = ring_to_latlng(interior.coords)
                if len(hr) >= 3:
                    rings.append(hr)
    return rings


def main():
    parser = argparse.ArgumentParser(description="建置 iRent 與 GoSmart 路邊租還 GIS 營運範圍")
    parser.add_argument("--cache-dir", type=str, default=None, help="Overpass JSON 本地快取目錄")
    args = parser.parse_args()
    cache_dir = Path(args.cache_dir) if args.cache_dir else None

    t_start = time.time()
    print("=== 開始建置 GIS 級路邊租還營運邊界 (data/zones.json) ===")

    admin_query = """
    [out:json][timeout:120];
    (
      relation(1293250); map_to_area->.tpe;
      relation(1527220); map_to_area->.ntpc;
      relation(1296154); map_to_area->.klc;
      relation(2770986); map_to_area->.tyn;
      relation(2849488); map_to_area->.hsz;
      relation(2912613); map_to_area->.hsq;
      relation(2921154); map_to_area->.txg;
      relation(2418506); map_to_area->.tnn;
      relation(2127079); map_to_area->.khh;
    );
    (
      relation["boundary"="administrative"]["admin_level"="7"](area.tpe);
      relation["boundary"="administrative"]["admin_level"="7"](area.ntpc);
      relation["boundary"="administrative"]["admin_level"="7"](area.klc);
      relation["boundary"="administrative"]["admin_level"="7"](area.tyn);
      relation["boundary"="administrative"]["admin_level"="7"](area.hsz);
      relation["boundary"="administrative"]["admin_level"="8"](area.hsq);
      relation["boundary"="administrative"]["admin_level"="7"](area.txg);
      relation["boundary"="administrative"]["admin_level"="7"](area.tnn);
      relation["boundary"="administrative"]["admin_level"="7"](area.khh);
    );
    out geom;
    """

    urban_query = """
    [out:json][timeout:120];
    (
      node["highway"="traffic_signals"](22.45,120.00,25.32,122.05);
      node["amenity"="parking"](22.45,120.00,25.32,122.05);
      node["shop"="convenience"](22.45,120.00,25.32,122.05);
    );
    out skel;
    """

    forest_query = """
    [out:json][timeout:120];
    (
      way["natural"="wood"](24.72,120.90,25.24,121.82);
      relation["natural"="wood"](24.72,120.90,25.24,121.82);
      way["landuse"="forest"](24.72,120.90,25.24,121.82);
      relation["landuse"="forest"](24.72,120.90,25.24,121.82);

      way["natural"="wood"](24.04,120.50,24.30,120.78);
      relation["natural"="wood"](24.04,120.50,24.30,120.78);
      way["landuse"="forest"](24.04,120.50,24.30,120.78);
      relation["landuse"="forest"](24.04,120.50,24.30,120.78);

      way["natural"="wood"](22.52,120.14,23.15,120.40);
      relation["natural"="wood"](22.52,120.14,23.15,120.40);
      way["landuse"="forest"](22.52,120.14,23.15,120.40);
      relation["landuse"="forest"](22.52,120.14,23.15,120.40);
    );
    out geom;
    """

    admin_data = fetch_overpass(admin_query, cache_dir, "osm_admin_districts.json")
    urban_data = fetch_overpass(urban_query, cache_dir, "osm_urban_nodes.json")
    forest_data = fetch_overpass(forest_query, cache_dir, "osm_forests.json")

    with open(DATA_DIR / "irent_stations.json", "r", encoding="utf-8") as f:
        irent_st = json.load(f)
    with open(DATA_DIR / "uride_stations.json", "r", encoding="utf-8") as f:
        uride_st = json.load(f)
    with open(DATA_DIR / "metro_stations.json", "r", encoding="utf-8") as f:
        metro_st = json.load(f)

    print("1. 重建行政區與海岸線真實多邊形 ...")
    dist_geoms = {}
    for el in admin_data.get("elements", []):
        g = relation_to_geom(el)
        if g is not None and not g.is_empty:
            dist_geoms[el["id"]] = g
    print(f"   成功載入 {len(dist_geoms)} 個鄉鎮市區行政區幾何")

    print("2. 建置山林保護區排除遮罩與都會街廓密度點雲 ...")
    car_station_lonlat = np.array([(s["lng"], s["lat"]) for s in (irent_st + uride_st)])
    all_station_lonlat = np.array([(s["lng"], s["lat"]) for s in (irent_st + uride_st + metro_st)])
    irent_shapely_pts = [Point(s["lng"], s["lat"]) for s in irent_st]

    forest_mask = build_mountain_forest_mask(forest_data.get("elements", []), car_station_lonlat)
    print(f"   山林保護區排除區塊數: {len(extract_polygons(forest_mask))}")

    osm_pts = np.array([
        (el["lon"], el["lat"])
        for el in urban_data.get("elements", [])
        if "lon" in el and "lat" in el
    ])
    tree = cKDTree(osm_pts)
    nb_counts = tree.query_ball_point(osm_pts, r=0.0052, return_length=True)
    dense_irent_pts = osm_pts[nb_counts >= 3]
    dense_gosmart_pts = osm_pts[nb_counts >= 5]

    print("3. 分區運算 iRent 北區／中區／南區與格上 GoSmart 路邊租還幾何 ...")
    irent_regions = []
    for reg_key, reg_ids in IRENT_REGION_IDS.items():
        g_reg = build_regional_urban_geom(
            region_dist_ids=reg_ids,
            flat_ids=FULL_FLAT_IDS,
            dist_geoms=dist_geoms,
            dense_pts=dense_irent_pts,
            extra_pts=all_station_lonlat,
            forest_mask=forest_mask,
            keep_station_pts=irent_shapely_pts,
            pt_buffer=0.0031,
            close_expand=0.0037,
            close_erode=0.0034,
            min_poly_area=0.00028,
            max_fill_hole_area=0.0025,
        )
        print(f"   iRent [{reg_key}] 多邊形數: {len(extract_polygons(g_reg))}")
        irent_regions.append(g_reg)

    irent_geom = make_valid(unary_union(irent_regions))

    # 格上 GoSmart 路邊租還營運區：精準對齊官方 App「【異站租還】還車範圍」實機擷取之雙北 8 大街道級區塊
    gosmart_geom = build_gosmart_street_geom(dist_geoms, irent_geom)
    print(f"   GoSmart [雙北街道級路邊範圍] 獨立區塊數: {len(extract_polygons(gosmart_geom))}")

    print("4. 執行嚴格布林拓撲分解 (Union / Intersection / Difference) ...")
    total_union = make_valid(unary_union([irent_geom, gosmart_geom]))
    overlap_geom = make_valid(irent_geom.intersection(gosmart_geom))
    irent_only_geom = make_valid(irent_geom.difference(gosmart_geom))
    gosmart_only_geom = make_valid(gosmart_geom.difference(irent_geom))

    # 保留汐止社后 (~0.85 km²)、樹林車站 (~1.75 km²) 等獨立合法小框，同時清除 < 0.000040 deg² 邊角碎屑
    overlap_clean = make_valid(unary_union(extract_polygons(overlap_geom, min_area=0.000040)))
    irent_only_clean = make_valid(unary_union(extract_polygons(irent_only_geom, min_area=0.000040)))
    gosmart_only_clean = make_valid(unary_union(extract_polygons(gosmart_only_geom, min_area=0.000040)))

    tol = 0.00032  # 約 34 公尺精度，完整保留民權東路／建國北路／基隆路街道轉折與輕量檔案體積
    output = {
        "updatedAt": time.strftime("%Y-%m-%d"),
        "majorZoneCount": 3,
        "maskRings": geom_to_mask_rings(total_union, tol=tol),
        "Overlap": geom_to_zone_entries(overlap_clean, "#f97316", "iRent & 格上雙平台路邊隨還區", tol=tol),
        "iRentOnly": geom_to_zone_entries(irent_only_clean, "#e30022", "iRent 獨佔路邊隨還區", tol=tol),
        "GoSmartOnly": geom_to_zone_entries(gosmart_only_clean, "#0070bc", "格上 GoSmart 獨佔路邊隨還區", tol=tol),
    }

    out_path = DATA_DIR / "zones.json"
    raw_json = json.dumps(output, ensure_ascii=False, separators=(",", ":"))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(raw_json)

    size_kb = len(raw_json.encode("utf-8")) / 1024.0
    print(f"5. 寫入完成: {out_path} ({size_kb:.1f} KB, 耗時 {time.time() - t_start:.2f}s)")
    print(
        f"   maskRings={len(output['maskRings'])}, "
        f"Overlap={len(output['Overlap'])}, "
        f"iRentOnly={len(output['iRentOnly'])}, "
        f"GoSmartOnly={len(output['GoSmartOnly'])}"
    )

    # 內建獨立幾何與地標驗證
    print("6. 執行地標與拓撲自我驗證 ...")
    checks = [
        ("大安臥龍街口 (應在範圍內)", True, 25.0195, 121.5495),
        ("福州山／富陽森林公園山區 (應排除於外!)", False, 25.0125, 121.5555),
        ("四獸山象山南側深山 (應排除於外!)", False, 25.0220, 121.5820),
        ("信義計畫區台北101 (應在範圍內)", True, 25.0339, 121.5645),
        ("大安森林公園中央 (應在範圍內)", True, 25.0300, 121.5358),
        ("台北松山機場中央 (應在範圍內)", True, 25.0694, 121.5525),
        ("三重正義北路 (舊版Bug變黑，應在範圍內!)", True, 25.0660, 121.4970),
        ("蘆洲集賢路 (舊版Bug變黑，應在範圍內!)", True, 25.0850, 121.4780),
        ("新莊副都心 (舊版Bug變黑，應在範圍內!)", True, 25.0580, 121.4460),
        ("板橋車站 (應在範圍內)", True, 25.0142, 121.4637),
        ("林口三井Outlet (應在範圍內)", True, 25.0708, 121.3653),
        ("林口西濱山坡林地 (應排除於外)", False, 25.1150, 121.3050),
        ("陽明山小油坑/七星山 (應排除於外)", False, 25.1760, 121.5530),
        ("烏來深山 (應排除於外)", False, 24.8650, 121.5510),
        ("桃園國際機場航廈 (應在範圍內)", True, 25.0777, 121.2328),
        ("高鐵桃園青埔站 (應在範圍內)", True, 25.0130, 121.2150),
        ("中壢市區 (應在範圍內)", True, 24.9537, 121.2256),
        ("新竹科學園區 (應在範圍內)", True, 24.7810, 121.0060),
        ("台中七期國家歌劇院 (應在範圍內)", True, 24.1627, 120.6403),
        ("台中北屯大坑頭嵙山 (應排除於外)", False, 24.1640, 120.7850),
        ("台南中西區赤崁樓 (應在範圍內)", True, 22.9975, 120.2025),
        ("高鐵台南沙崙站 (應在範圍內)", True, 22.9250, 120.2860),
        ("高雄柴山山頂森林 (應排除於外)", False, 22.6510, 120.2640),
        ("高雄左營巨蛋 (應在範圍內)", True, 22.6690, 120.3025),
        ("淡水外海台灣海峽 (應排除於外)", False, 25.1900, 121.4050),
    ]
    failed = 0
    for label, expected, lat, lng in checks:
        inside = total_union.contains(Point(lng, lat))
        ok = inside == expected
        if not ok:
            failed += 1
        mark = "PASS" if ok else "FAIL"
        print(f"   [{mark}] {label:38s} -> inside={inside}")

    if failed > 0:
        print(f"[Warn] 共有 {failed} 項地標檢查未達預期，請檢視參數！", file=sys.stderr)
        sys.exit(1)

    # 驗證 iRent 與格上 GoSmart 路邊租還差異化街道級邊界（對齊官方 App 實機青色框）
    diff_checks = [
        ("台北信義計畫區台北101 (雙平台重疊)", True, True, 25.0339, 121.5645),
        ("台北大安敦化南路和平東路口 (雙平台重疊)", True, True, 25.0262, 121.5488),
        ("台北松山機場跑道區 (僅 iRent 路邊，格上不含!)", True, False, 25.0694, 121.5525),
        ("台北大安臥龍街東南側 (僅 iRent 路邊，格上以基隆路為界!)", True, False, 25.0195, 121.5495),
        ("台北中山大直美麗華 (僅 iRent 路邊，格上為P點停車場!)", True, False, 25.0825, 121.5605),
        ("新北板橋車站 (雙平台重疊)", True, True, 25.0142, 121.4637),
        ("新北三重正義北路 (雙平台重疊)", True, True, 25.0660, 121.4970),
        ("新北新莊中港路市區 (雙平台重疊)", True, True, 25.0507, 121.4519),
        ("新北二重疏洪道中央 (格上路邊排除分隔帶)", True, False, 25.0610, 121.4700),
        ("新北五股洲子洋市區 (僅 iRent 路邊，格上不含!)", True, False, 25.0910, 121.4480),
        ("新北泰山明志北段市區 (僅 iRent 路邊，格上不含!)", True, False, 25.0580, 121.4310),
        ("新北樹林火車站核心框 (雙平台重疊!)", True, True, 24.9913, 121.4244),
        ("新北新店七張北新路核心 (雙平台重疊)", True, True, 24.9755, 121.5410),
        ("新北新店安坑安康路 (僅 iRent 路邊，格上不含!)", True, False, 24.9615, 121.5120),
        ("新北汐止社后中興路小框 (雙平台重疊!)", True, True, 25.0668, 121.6335),
        ("新北汐止汐科至汐止車站小框 (雙平台重疊!)", True, True, 25.0680, 121.6615),
        ("新北林口三井新市鎮新北市境內 (雙平台重疊)", True, True, 25.0708, 121.3653),
        ("桃園龜山長庚公九站桃園境內 (僅 iRent 路邊，格上為P點!)", True, False, 25.0554, 121.3681),
        ("台北內湖科學園區 (僅 iRent 路邊，格上不含!)", True, False, 25.0805, 121.5750),
        ("台北士林天母市區 (僅 iRent 路邊，格上不含!)", True, False, 25.1110, 121.5290),
        ("台北北投石牌市區 (僅 iRent 路邊，格上不含!)", True, False, 25.1145, 121.5155),
        ("台北文山木柵政大前 (僅 iRent 路邊，格上不含!)", True, False, 24.9885, 121.5750),
        ("新北淡水市區 (僅 iRent 路邊，格上不含!)", True, False, 25.1695, 121.4450),
        ("新北三峽北大特區 (僅 iRent 路邊，格上不含!)", True, False, 24.9430, 121.3710),
        ("桃園市區藝文特區 (僅 iRent 路邊，格上為P點停車場!)", True, False, 25.0165, 121.2995),
        ("桃園中壢市區 (僅 iRent 路邊，格上為P點停車場!)", True, False, 24.9537, 121.2256),
    ]
    for label, exp_ir, exp_gs, lat, lng in diff_checks:
        p = Point(lng, lat)
        in_ir = irent_geom.contains(p)
        in_gs = gosmart_geom.contains(p)
        ok = (in_ir == exp_ir) and (in_gs == exp_gs)
        print(f"   [{'PASS' if ok else 'FAIL'}] {label:42s} -> iRent={in_ir}, GoSmart={in_gs}")
        if not ok:
            sys.exit(1)

    # 驗證最終 JSON 捨入後之每一個多邊形與遮罩環皆 100% 拓撲合法 (無自交錯)
    invalid_rings = 0
    for key in ("Overlap", "iRentOnly", "GoSmartOnly"):
        for entry in output[key]:
            ext = [(lng, lat) for lat, lng in entry["coords"][0]]
            holes = [[(lng, lat) for lat, lng in h] for h in entry["coords"][1:]]
            if not Polygon(ext, holes).is_valid:
                invalid_rings += 1
    for r in output["maskRings"]:
        if not Polygon([(lng, lat) for lat, lng in r]).is_valid:
            invalid_rings += 1
    if invalid_rings > 0:
        print(f"[Error] 發現 {invalid_rings} 個捨入後自交錯多邊形！", file=sys.stderr)
        sys.exit(1)

    print("=== 全部 25 項地標檢查與 100% 多邊形無自交錯拓撲驗證通過！ ===")


if __name__ == "__main__":
    main()
