"""
iRent 站點爬蟲 — 使用官方 API 彙整同站與隨還特約／合作停車場站點
端點:
  1. POST EasyrentService2019/api/iRentWeb/LOCATION_Q
  2. POST EasyrentService2019/api/Exec/ParkingBrnhcdQ
無需 Playwright，直接呼叫即可取得全台灣所有 iRent 站點並分類 type ("relocation" | "roundtrip")
"""
import json
import math
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_FILE = Path(__file__).parent.parent / "data" / "irent_stations.json"

API_URL = "https://www.irentcar.com.tw/EasyrentService2019/api/iRentWeb/LOCATION_Q"
PARKING_API_URL = "https://www.irentcar.com.tw/EasyrentService2019/api/Exec/ParkingBrnhcdQ"

RELOCATION_KEYWORDS = (
    "Times", "Uspace", "USpace", "隨還", "隨租隨還", "特約",
    "調度", "場外", "路邊", "車旅", "嘟嘟房", "ViVi", "詮營", "應安", "便利付",
)

# 已知官方 App 撤站／停用／幽靈站點黑名單（LOCATION_Q 舊歷史資料庫遺留）
DEFUNCT_STATION_IDS = {
    5861,  # iRent臺北和平籃球館站（已於真實 App 撤站）
}
DEFUNCT_KEYWORDS = (
    "和平籃球館",
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/json;charset=utf-8",
    "Referer": "https://www.irentcar.com.tw/",
    "Origin": "https://www.irentcar.com.tw",
}


def _clean_address(address: str) -> str:
    """清理官方 API 中偶發重複的縣市行政區前綴（含「台/臺」混用）"""
    addr = str(address or "").strip()
    norm_addr = addr.replace("臺", "台")
    m_dup = re.match(r"^(.{3,6})\1+", norm_addr)
    if m_dup:
        keep_len = len(m_dup.group(1))
        addr = addr[:keep_len] + addr[m_dup.end():]
    return addr


def _parse_tw_coords(lng_raw, lat_raw) -> tuple[float, float] | None:
    """解析並驗證台灣經緯度座標（修正 iRent API LAT=經度、LON=緯度 的命名反轉）"""
    if not lat_raw or not lng_raw:
        return None
    try:
        lat = float(lat_raw)
        lng = float(lng_raw)
    except (ValueError, TypeError):
        return None

    if not (21.5 <= lat <= 26.0 and 119.0 <= lng <= 122.5):
        lat, lng = lng, lat
        if not (21.5 <= lat <= 26.0 and 119.0 <= lng <= 122.5):
            return None
    return round(lat, 7), round(lng, 7)


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """計算兩經緯度間的球面距離（公尺）"""
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def fetch_parking_lots() -> list[dict]:
    """呼叫 ParkingBrnhcdQ 取得官方 Hi PARKING 合作車牌辨識停車場清單"""
    payload = json.dumps({"Token": ""}).encode("utf-8")
    req = urllib.request.Request(PARKING_API_URL, data=payload, headers=HEADERS)

    print(f"呼叫 iRent 合作停車場 API: {PARKING_API_URL}")
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read().decode("utf-8"))

    table1 = data.get("DATA", {}).get("Table1", [])
    lots = []
    for s in table1:
        coords = _parse_tw_coords(s.get("LAT", ""), s.get("LON", ""))
        name = str(s.get("STANAME", "")).strip()
        if not coords or not name:
            continue
        code = str(s.get("STARFNBR", "")).strip()
        addr = _clean_address(s.get("ADDRESS_CN") or f"{s.get('CITYNM', '')}{s.get('COUNTRYNM', '')}{s.get('STAADDR', '')}")
        lots.append({
            "code": code,
            "name": name,
            "address": addr,
            "lat": coords[0],
            "lng": coords[1],
        })
    print(f"Hi PARKING 合作停車場: {len(lots)} 筆")
    return lots


def fetch_all_irent_stations() -> list[dict]:
    """呼叫 LOCATION_Q 與 ParkingBrnhcdQ 取得並分類全台灣 iRent 站點"""
    parking_lots = fetch_parking_lots()

    # CITY="A" 代表全台灣
    payload = json.dumps({"CITY": "A", "SOURCE": "WEB"}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=payload, headers=HEADERS)

    print(f"呼叫 iRent API: {API_URL}")
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        data = json.loads(raw.decode("utf-8"))

    table1 = data.get("DATA", {}).get("Table1", [])
    print(f"API 回傳 {len(table1)} 筆原始資料")

    stations = []
    skipped = 0

    for s in table1:
        coords = _parse_tw_coords(s.get("LAT", ""), s.get("LON", ""))
        name = str(s.get("STANAME", "")).strip()
        if not coords or not name:
            skipped += 1
            continue

        station_id = s.get("STARFNBR")
        if station_id in DEFUNCT_STATION_IDS or any(dk in name for dk in DEFUNCT_KEYWORDS):
            print(f"  [過濾已撤站幽靈站點] {name} (ID: {station_id})")
            skipped += 1
            continue

        lat, lng = coords
        address = _clean_address(s.get("CITYADD", ""))

        name_lower = name.lower()
        is_reloc = any(kw.lower() in name_lower for kw in RELOCATION_KEYWORDS) or any(
            _haversine_m(lat, lng, p["lat"], p["lng"]) < 120 for p in parking_lots
        )

        stations.append({
            "id": f"irent_{station_id}" if station_id else None,
            "name": name,
            "address": address,
            "lat": lat,
            "lng": lng,
            "type": "relocation" if is_reloc else "roundtrip",
        })

    # 併入獨立的 Hi PARKING 合作停車場（距離現有 LOCATION_Q 站點皆 >= 120 公尺）
    pk_added = 0
    for p in parking_lots:
        if all(_haversine_m(p["lat"], p["lng"], s["lat"], s["lng"]) >= 120 for s in stations):
            pk_name = p["name"] if p["name"].lower().startswith("irent") else f"iRent {p['name']}"
            pk_code = p["code"] or f"{p['lat']}_{p['lng']}"
            stations.append({
                "id": f"irent_pk_{pk_code}",
                "name": pk_name,
                "address": p["address"],
                "lat": p["lat"],
                "lng": p["lng"],
                "type": "relocation",
            })
            pk_added += 1

    reloc_cnt = sum(1 for s in stations if s["type"] == "relocation")
    rt_cnt = sum(1 for s in stations if s["type"] == "roundtrip")
    print(f"有效站點: {len(stations)} (含獨立 Hi PARKING 併入 {pk_added} 筆; 隨還特約={reloc_cnt}, 同站={rt_cnt}), 跳過: {skipped}")
    return stations


def main():
    print("=== iRent 站點爬蟲開始 ===\n")

    try:
        stations = fetch_all_irent_stations()
    except Exception as e:
        print(f"API 呼叫失敗: {e}")
        sys.exit(1)

    if not stations:
        print("未取得任何站點")
        sys.exit(1)

    # 按縣市統計
    cities = {}
    for s in stations:
        addr = s.get("address", "")
        for city in ["台北市", "新北市", "桃園市", "台中市", "台南市", "高雄市", "基隆市", "新竹市",
                     "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義市", "嘉義縣",
                     "屏東縣", "宜蘭縣", "花蓮縣", "台東縣", "澎湖縣", "連江縣"]:
            if city in addr:
                cities[city] = cities.get(city, 0) + 1
                break
        else:
            cities["其他"] = cities.get("其他", 0) + 1

    print("\n各縣市站點數:")
    for city, cnt in sorted(cities.items(), key=lambda x: -x[1]):
        print(f"  {city}: {cnt}")

    # 儲存
    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(stations, f, ensure_ascii=False, indent=2)

    print(f"\n✅ 儲存完成：{len(stations)} 個站點 → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
