"""
全台軌道運輸資料建置腳本 (高鐵 THSR / 台鐵 TRA / 全台捷運 MRT / 輕軌 LRT)
從 OpenStreetMap Overpass API 擷取全台灣營運中客運車站與路線幾何，
經去重、雙線軌道合併、Ramer-Douglas-Peucker 幾何簡化後輸出至：
  - data/metro_stations.json
  - data/metro_lines.json
"""
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DATA_DIR = Path(__file__).parent.parent / "data"
STATIONS_OUT = DATA_DIR / "metro_stations.json"
LINES_OUT = DATA_DIR / "metro_lines.json"

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

EXCLUDED_OP_KEYWORDS = (
    "林業", "阿里山", "糖", "臺糖", "林區", "貓空", "台車", "纜車", "遊樂", "礦",
)
EXCLUDED_STATION_NAMES = {
    "烏來", "瀑布", "中興車站", "中興一號", "勝興", "勝興車站", "龍騰", "龍騰車站", "古莊號誌站", "古莊號誌",
}
EXCLUDED_NAME_SUBSTR = (
    "纜車", "機廠", "基地", "貨場", "號誌", "陽光小",
)

# 台鐵自強號／普悠瑪／太魯閣／新自強3000 主要停靠大站（特等站、一等站與主力二等停靠站）
TRA_MAJOR_HUBS = {
    # 北北基桃竹苗
    "基隆", "八堵", "七堵", "汐止", "南港", "松山", "台北", "萬華",
    "板橋", "樹林", "鶯歌", "桃園", "中壢", "楊梅",
    "湖口", "竹北", "新竹", "竹南",
    "後龍", "白沙屯", "通霄", "苑裡", "苗栗", "三義",
    # 中彰雲嘉（含海線與山線自強號大站）
    "大甲", "清水", "沙鹿", "后里", "豐原", "台中", "新烏日",
    "彰化", "員林", "田中", "二水",
    "斗六", "斗南", "大林", "民雄", "嘉義",
    # 南高屏
    "新營", "隆田", "善化", "永康", "台南",
    "岡山", "新左營", "高雄", "鳳山", "九曲堂",
    "屏東", "潮州", "南州", "林邊", "枋寮",
    # 宜花東與南迴線（普悠瑪／太魯閣／自強號主力站）
    "瑞芳", "雙溪", "福隆", "頭城", "礁溪", "宜蘭", "羅東", "冬山", "蘇澳新", "蘇澳",
    "南澳", "和平", "新城", "花蓮", "吉安", "壽豐", "鳳林", "光復", "瑞穗", "玉里", "富里",
    "池上", "關山", "鹿野", "台東", "知本", "太麻里", "金崙", "大武",
}

# 全台捷運主要轉乘／端點站（正規化「臺→台」並去掉尾綴「站」後比對）
MRT_MAJOR_HUBS = {
    "台北車站", "板橋", "南港", "南港展覽館", "松山", "中山", "松江南京",
    "忠孝新生", "忠孝復興", "大安", "東門", "中正紀念堂", "古亭", "西門",
    "民權西路", "大橋頭", "三重", "新北產業園區", "頭前庄", "景安",
    "大坪林", "七張", "北投", "淡水", "象山", "頂埔", "鶯桃福德", "三峽",
    "南勢角", "蘆洲", "迴龍", "動物園", "劍南路",
    "機場第一航廈", "機場第二航廈", "高鐵桃園", "長庚醫院", "環北", "老街溪",
    "北屯總站", "松竹", "文心崇德", "文心中清", "市政府", "文心森林公園", "大慶", "高鐵台中",
    "美麗島", "高雄車站", "左營", "巨蛋", "三多商圈", "小港", "岡山車站",
    "哈瑪星", "西子灣", "衛武營", "大寮",
}

LRT_MAJOR_HUBS = {
    "紅樹林", "淡水漁人碼頭", "崁頂", "十四張", "安康",
    "哈瑪星", "凱旋", "前鎮之星", "夢時代", "愛河之心", "美術館",
}


def _overpass_post(query: str) -> dict:
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    headers = {"User-Agent": "TaiwanCarsharingMapTransitBuilder/1.0"}
    last_err = None
    for ep in OVERPASS_ENDPOINTS:
        for attempt in range(2):
            try:
                print(f"呼叫 Overpass ({ep}, attempt {attempt + 1})...")
                req = urllib.request.Request(ep, data=payload, headers=headers)
                with urllib.request.urlopen(req, timeout=75) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:
                last_err = e
                print(f"  Overpass 失敗: {e}")
                time.sleep(2)
    raise RuntimeError(f"Overpass 全部節點失敗: {last_err}")


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _clean_zh_name(tags: dict) -> str:
    raw = (tags.get("name:zh-Hant") or tags.get("name:zh") or tags.get("name") or "").strip()
    # 移除括號內英文或空白後英文尾綴（若前方已有中文字）
    m = re.match(r"^([\u4e00-\u9fff0-9A-Za-z\-／/（）()]+?)\s+[A-Za-z][A-Za-z\s.\-']+$", raw)
    if m and re.search(r"[\u4e00-\u9fff]", m.group(1)):
        raw = m.group(1).strip()
    return raw


def _strip_station_affixes(name: str, prefixes: tuple[str, ...], keep_compound_station: bool = False) -> str:
    s = name.strip()
    for p in prefixes:
        if s.startswith(p) and len(s) > len(p):
            s = s[len(p):].strip()
    if keep_compound_station and s.endswith(("總站", "車站")):
        return s
    if s.endswith("車站") and len(s) > 2:
        s = s[:-2].strip()
    elif s.endswith("站") and len(s) > 2 and not s.endswith("總站"):
        s = s[:-1].strip()
    return s


def fetch_and_process_stations() -> list[dict]:
    query = """
[out:json][timeout:60];
area["ISO3166-1"="TW"]->.tw;
(
  node["railway"="station"][!"construction"][!"proposed"](area.tw);
  node["railway"="halt"][!"construction"][!"proposed"](area.tw);
);
out body;
"""
    data = _overpass_post(query)
    elements = data.get("elements", [])
    print(f"取得車站原始節點: {len(elements)} 筆")

    raw_items = []
    for el in elements:
        tags = el.get("tags", {})
        if any(tags.get(k) == "yes" for k in ("disused", "abandoned", "razed")):
            continue
        if tags.get("railway") in ("construction", "proposed", "disused", "abandoned"):
            continue
        if tags.get("construction") or tags.get("proposed"):
            continue
        if tags.get("usage") in ("industrial", "freight", "military", "tourism") or tags.get("passenger") == "no":
            continue

        raw_name = _clean_zh_name(tags)
        if not raw_name or raw_name in EXCLUDED_STATION_NAMES:
            continue
        if any(sub in raw_name for sub in EXCLUDED_NAME_SUBSTR):
            continue

        op = " ".join([
            tags.get("operator", ""),
            tags.get("network", ""),
            tags.get("operator:zh", ""),
            tags.get("network:zh", ""),
        ])
        if any(kw in op for kw in EXCLUDED_OP_KEYWORDS):
            continue

        lat = float(el["lat"])
        lng = float(el["lon"])
        if not (21.5 <= lat <= 26.0 and 119.0 <= lng <= 122.5):
            continue

        st_tag = tags.get("station", "")
        is_highspeed = (
            "高速鐵路" in op or "台灣高鐵" in op or "THSR" in op
            or st_tag == "highspeed" or tags.get("highspeed") == "yes"
        )
        is_lrt = (
            st_tag == "light_rail" or tags.get("light_rail") == "yes"
            or "輕軌" in op or "輕軌" in raw_name
        )
        is_mrt = (
            st_tag == "subway" or tags.get("subway") == "yes"
            or any(x in op for x in (
                "臺北大眾捷運", "台北捷運", "新北捷運", "新北大眾捷運",
                "桃園大眾捷運", "臺中捷運", "台中捷運", "高雄捷運"
            ))
        )
        is_tra = any(x in op for x in ("臺灣鐵路", "臺鐵", "台鐵", "TRA"))

        if is_highspeed:
            base = _strip_station_affixes(raw_name, ("台灣高鐵", "臺灣高鐵", "高鐵"))
            norm_base = base.replace("臺", "台")
            raw_items.append({
                "category": "thsr",
                "norm_key": norm_base,
                "name": f"台灣高鐵{norm_base}站",
                "label": f"高鐵{norm_base}",
                "system": "台灣高鐵",
                "color": "#ea580c",
                "major": True,
                "lat": lat,
                "lng": lng,
            })
        elif is_lrt:
            if not any(x in op for x in ("新北", "高雄", "捷運")):
                continue
            base = _strip_station_affixes(raw_name, ("高雄輕軌", "淡海輕軌", "安坑輕軌", "輕軌"))
            norm_base = base.replace("臺", "台")
            if "高雄" in op or lat < 23.0:
                system, color = "高雄環狀輕軌", "#65a30d"
            elif "安坑" in op or (24.93 <= lat <= 25.00 and 121.48 <= lng <= 121.55):
                system, color = "新北安坑輕軌", "#d4a373"
            else:
                system, color = "新北淡海輕軌", "#fb7185"
            raw_items.append({
                "category": "lrt",
                "norm_key": norm_base,
                "name": f"{base}站" if not base.endswith(("站", "車站")) else base,
                "label": base,
                "system": system,
                "color": color,
                "major": norm_base in LRT_MAJOR_HUBS,
                "lat": lat,
                "lng": lng,
            })
        elif is_mrt:
            base = _strip_station_affixes(
                raw_name,
                ("台北捷運", "臺北捷運", "高雄捷運", "台中捷運", "臺中捷運", "桃園捷運", "捷運"),
                keep_compound_station=True,
            )
            norm_base = base.replace("臺", "台")

            if "桃園" in op:
                system, color = "桃園機場捷運", "#9333ea"
            elif "臺中" in op or "台中" in op or (24.05 <= lat <= 24.25 and 120.55 <= lng <= 120.78):
                system, color = "台中捷運", "#16a34a"
            elif "高雄" in op or lat < 23.0:
                c_tag = (tags.get("colour") or "").lower()
                system = "高雄捷運"
                color = "#f59e0b" if ("orange" in c_tag or "ffa500" in c_tag) else "#e11d48"
            elif "新北" in op:
                system, color = "新北捷運", "#0284c7"
            else:
                system, color = "台北捷運", "#0284c7"

            display_name = base if base.endswith(("站", "車站")) else f"{base}站"
            raw_items.append({
                "category": "mrt",
                "norm_key": norm_base,
                "name": display_name,
                "label": base,
                "system": system,
                "color": color,
                "major": (norm_base in MRT_MAJOR_HUBS or base in MRT_MAJOR_HUBS),
                "lat": lat,
                "lng": lng,
            })
        elif is_tra:
            base = _strip_station_affixes(raw_name, ("臺鐵", "台鐵"))
            norm_base = base.replace("臺", "台")
            # 處理如「新城 (太魯閣)」帶括號副站名的自強／普悠瑪大站比對
            core_base = re.sub(r"\s*[\(（].*?[\)）]", "", norm_base).strip()
            is_tra_major = (norm_base in TRA_MAJOR_HUBS) or (core_base in TRA_MAJOR_HUBS)
            raw_items.append({
                "category": "tra",
                "norm_key": core_base or norm_base,
                "name": f"台鐵{norm_base}車站",
                "label": f"{norm_base}車站",
                "system": "台鐵（主要大站）" if is_tra_major else "台鐵",
                "color": "#1d4ed8",
                "major": is_tra_major,
                "lat": lat,
                "lng": lng,
            })

    # 同類別、同站名且距離 < 600m 合併去重（避免雙月台／轉乘層重疊顯示兩個一樣站名）
    merged: list[dict] = []
    for item in raw_items:
        found = None
        for m in merged:
            if m["category"] == item["category"] and m["norm_key"] == item["norm_key"]:
                if _haversine_m(m["lat"], m["lng"], item["lat"], item["lng"]) < 600:
                    found = m
                    break
        if found:
            n = found["_cnt"]
            found["lat"] = (found["lat"] * n + item["lat"]) / (n + 1)
            found["lng"] = (found["lng"] * n + item["lng"]) / (n + 1)
            found["_cnt"] = n + 1
            found["major"] = found["major"] or item["major"]
            if item["system"] not in found["_systems"]:
                found["_systems"].append(item["system"])
        else:
            entry = dict(item)
            entry["_cnt"] = 1
            entry["_systems"] = [item["system"]]
            merged.append(entry)

    # 整理最終輸出結構並穩定排序
    cat_order = {"thsr": 0, "tra": 1, "mrt": 2, "lrt": 3}
    merged.sort(key=lambda x: (cat_order.get(x["category"], 9), -x["lat"], x["lng"]))

    final_stations = []
    for idx, m in enumerate(merged, 1):
        final_stations.append({
            "id": f"{m['category']}_{idx}",
            "name": m["name"],
            "label": m["label"],
            "category": m["category"],
            "system": " / ".join(m["_systems"]),
            "color": m["color"],
            "major": bool(m["major"]),
            "lat": round(m["lat"], 5),
            "lng": round(m["lng"], 5),
        })

    return final_stations


def _point_line_dist(pt, a, b) -> float:
    px, py = pt[1], pt[0]
    ax, ay = a[1], a[0]
    bx, by = b[1], b[0]
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _rdp_simplify(pts: list[list[float]], epsilon: float) -> list[list[float]]:
    if len(pts) <= 2:
        return pts
    # Iterative RDP to avoid recursion depth issues on long rail lines
    keep = [False] * len(pts)
    keep[0] = True
    keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        start, end = stack.pop()
        if end - start <= 1:
            continue
        max_d = -1.0
        idx = -1
        a, b = pts[start], pts[end]
        for i in range(start + 1, end):
            d = _point_line_dist(pts[i], a, b)
            if d > max_d:
                max_d = d
                idx = i
        if max_d > epsilon and idx != -1:
            keep[idx] = True
            stack.append((start, idx))
            stack.append((idx, end))
    return [pts[i] for i in range(len(pts)) if keep[i]]


def _chain_segments(segments: list[list[list[float]]]) -> list[list[list[float]]]:
    """將端點相接（量化至 0.0002 度 ≈ 20m）的線段串接成連續長折線"""
    def qkey(pt):
        return (round(pt[0] * 5000), round(pt[1] * 5000))

    adj: dict[tuple[int, int], list[tuple[int, bool]]] = {}
    for idx, seg in enumerate(segments):
        if len(seg) < 2:
            continue
        k_start = qkey(seg[0])
        k_end = qkey(seg[-1])
        adj.setdefault(k_start, []).append((idx, False))  # False = starts here
        adj.setdefault(k_end, []).append((idx, True))     # True = ends here

    used = [False] * len(segments)
    chains = []

    for i, seg in enumerate(segments):
        if used[i] or len(seg) < 2:
            continue
        used[i] = True
        chain = list(seg)

        # Extend forward
        while True:
            k = qkey(chain[-1])
            nxt = None
            for cand_idx, ends_here in adj.get(k, []):
                if not used[cand_idx]:
                    nxt = (cand_idx, ends_here)
                    break
            if nxt is None:
                break
            c_idx, ends_here = nxt
            used[c_idx] = True
            pts = list(reversed(segments[c_idx])) if ends_here else segments[c_idx]
            chain.extend(pts[1:])

        # Extend backward
        while True:
            k = qkey(chain[0])
            prv = None
            for cand_idx, ends_here in adj.get(k, []):
                if not used[cand_idx]:
                    prv = (cand_idx, ends_here)
                    break
            if prv is None:
                break
            c_idx, ends_here = prv
            used[c_idx] = True
            pts = segments[c_idx] if ends_here else list(reversed(segments[c_idx]))
            chain = pts[:-1] + chain

        chains.append(chain)

    # Sort longest chains first so parallel-track dedup keeps the primary long trunk!
    chains.sort(key=len, reverse=True)
    return chains


def _dedupe_parallel_chains(chains: list[list[list[float]]], cell_deg: float = 0.00045) -> list[list[list[float]]]:
    """去除雙線鐵路／上下行平行軌道造成的重疊重複折線（~45m 網格覆蓋率過濾）"""
    covered_cells: set[tuple[int, int]] = set()
    kept = []

    def sample_points(pts):
        out = []
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            dist_deg = math.hypot(b[0] - a[0], b[1] - a[1])
            steps = max(1, int(dist_deg / (cell_deg * 0.6)))
            for s in range(steps):
                t = s / steps
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        out.append((pts[-1][0], pts[-1][1]))
        return out

    for chain in chains:
        samples = sample_points(chain)
        if not samples:
            continue
        hit = 0
        for lat, lng in samples:
            gx, gy = int(round(lat / cell_deg)), int(round(lng / cell_deg))
            if any((gx + dx, gy + dy) in covered_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                hit += 1
        if hit / len(samples) >= 0.85 and len(kept) > 0:
            continue
        kept.append(chain)
        for lat, lng in samples:
            covered_cells.add((int(round(lat / cell_deg)), int(round(lng / cell_deg))))

    return kept


def _classify_way(tags: dict, mid_lat: float, mid_lng: float) -> tuple[str, str, str] | None:
    op_name = " ".join([
        tags.get("operator", ""),
        tags.get("network", ""),
        tags.get("name", ""),
        tags.get("name:zh", ""),
    ])
    if any(kw in op_name for kw in EXCLUDED_OP_KEYWORDS):
        return None

    rw = tags.get("railway", "")
    if rw == "rail":
        if tags.get("highspeed") == "yes":
            return ("thsr", "台灣高鐵", "#ea580c")
        return ("tra", "台鐵環島鐵路", "#3b82f6")

    if rw == "light_rail":
        if "高雄" in op_name or mid_lat < 23.0:
            return ("lrt", "高雄環狀輕軌", "#65a30d")
        if "安坑" in op_name or (24.93 <= mid_lat <= 25.00 and 121.48 <= mid_lng <= 121.55):
            return ("lrt", "新北安坑輕軌", "#d4a373")
        return ("lrt", "新北淡海輕軌", "#fb7185")

    if rw == "subway":
        c = (tags.get("colour") or "").lower().strip()
        if "臺中" in op_name or "台中" in op_name or (24.05 <= mid_lat <= 24.25 and 120.55 <= mid_lng <= 120.78):
            return ("mrt", "台中捷運綠線", "#22c55e")
        if "高雄" in op_name or mid_lat < 23.0:
            if "橘" in op_name or "orange" in c or "ffa500" in c:
                return ("mrt", "高雄捷運橘線", "#f59e0b")
            return ("mrt", "高雄捷運紅線", "#e11d48")
        if "桃園" in op_name or "機場" in op_name or "purple" in c or "2c5aa5" in c or "800080" in c:
            return ("mrt", "桃園機場捷運", "#9333ea")
        if "三鶯" in op_name or "6db7d0" in c:
            return ("mrt", "新北捷運三鶯線", "#38bdf8")
        if "環狀" in op_name or "yellow" in c or "ffd900" in c:
            return ("mrt", "新北捷運環狀線", "#eab308")
        if "文湖" in op_name or "內湖" in op_name or "木柵" in op_name or "brown" in c or "a74c00" in c or "c48c31" in c:
            return ("mrt", "台北捷運文湖線", "#b45309")
        if "淡水" in op_name or "信義" in op_name or "新北投" in op_name or "red" in c or "ff0000" in c or "e30022" in c or "f890a5" in c:
            return ("mrt", "台北捷運淡水信義線", "#e11d48")
        if "松山" in op_name or "新店" in op_name or "小碧潭" in op_name or "green" in c or "1e7b54" in c or "008659" in c or "cedc00" in c:
            return ("mrt", "台北捷運松山新店線", "#10b981")
        if "中和" in op_name or "新蘆" in op_name or "蘆洲" in op_name or "迴龍" in op_name or "orange" in c or "f8b61c" in c:
            return ("mrt", "台北捷運中和新蘆線", "#f59e0b")
        return ("mrt", "台北捷運板南線", "#0284c7")

    return None


def fetch_and_process_lines() -> list[dict]:
    query = """
[out:json][timeout:60];
area["ISO3166-1"="TW"]->.tw;
(
  way["railway"="subway"][!"construction"][!"proposed"]["service"!~"^(yard|siding|spur|crossover)$"](area.tw);
  way["railway"="light_rail"][!"construction"][!"proposed"]["service"!~"^(yard|siding|spur|crossover)$"](area.tw);
  way["railway"="rail"]["highspeed"="yes"][!"construction"][!"proposed"]["service"!~"^(yard|siding|spur|crossover)$"](area.tw);
  way["railway"="rail"][!"highspeed"]["usage"~"^(main|branch)$"][!"construction"][!"proposed"]["service"!~"^(yard|siding|spur|crossover)$"](area.tw);
);
out tags geom;
"""
    data = _overpass_post(query)
    ways = data.get("elements", [])
    print(f"取得路線原始區段: {len(ways)} 筆")

    grouped: dict[tuple[str, str, str], list[list[list[float]]]] = {}
    for w in ways:
        tags = w.get("tags", {})
        if any(tags.get(k) == "yes" for k in ("disused", "abandoned", "razed")):
            continue
        geom = w.get("geometry", [])
        if len(geom) < 2:
            continue
        pts = [[p["lat"], p["lon"]] for p in geom]
        mid = pts[len(pts) // 2]
        cls = _classify_way(tags, mid[0], mid[1])
        if not cls:
            continue
        grouped.setdefault(cls, []).append(pts)

    cat_order = {"tra": 0, "thsr": 1, "lrt": 2, "mrt": 3}
    sorted_keys = sorted(grouped.keys(), key=lambda k: (cat_order.get(k[0], 9), k[1]))

    lines_out = []
    total_pts = 0
    for cat, name, color in sorted_keys:
        raw_segs = grouped[(cat, name, color)]
        chained = _chain_segments(raw_segs)
        deduped = _dedupe_parallel_chains(chained, cell_deg=0.0005 if cat in ("tra", "thsr") else 0.00035)
        eps = 0.00065 if cat in ("tra", "thsr") else 0.00025
        simplified = []
        for ch in deduped:
            simp = _rdp_simplify(ch, eps)
            rounded = [[round(p[0], 4), round(p[1], 4)] for p in simp]
            # Remove consecutive identical rounded points
            clean_pts = [rounded[0]]
            for p in rounded[1:]:
                if p != clean_pts[-1]:
                    clean_pts.append(p)
            if len(clean_pts) >= 2:
                simplified.append(clean_pts)
                total_pts += len(clean_pts)

        if simplified:
            lines_out.append({
                "name": name,
                "category": cat,
                "color": color,
                "coords": simplified,
            })
            print(f"  [{cat.upper():4s}] {name}: {len(raw_segs)} 段 -> 合併簡化為 {len(simplified)} 條折線 ({sum(len(x) for x in simplified)} 點)")

    print(f"全部路線簡化後總點數: {total_pts}")
    return lines_out


def main():
    print("=== 建立全台軌道運輸資料集 ===\n")
    stations = fetch_and_process_stations()
    by_cat = {}
    for s in stations:
        by_cat[s["category"]] = by_cat.get(s["category"], 0) + 1
    print(f"\n車站統計: 總計 {len(stations)} 站 -> {by_cat}")

    if by_cat.get("thsr") != 12:
        print(f"錯誤：高鐵站數異常（預期 12 站，實際 {by_cat.get('thsr')} 站）")
        sys.exit(1)
    if by_cat.get("tra", 0) < 200 or by_cat.get("mrt", 0) < 180:
        print(f"錯誤：台鐵或捷運站數不足: {by_cat}")
        sys.exit(1)

    lines = fetch_and_process_lines()

    with open(STATIONS_OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(stations, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    with open(LINES_OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(lines, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    st_kb = STATIONS_OUT.stat().st_size / 1024
    ln_kb = LINES_OUT.stat().st_size / 1024
    print(f"\n✅ 輸出完成：")
    print(f"  - {STATIONS_OUT} ({st_kb:.1f} KB, {len(stations)} 站)")
    print(f"  - {LINES_OUT} ({ln_kb:.1f} KB, {len(lines)} 條路網)")


if __name__ == "__main__":
    main()
