"""
iRent 站點爬蟲 — 同步和雲官網公開據點查詢介面 (LOCATION_Q)
僅保留官網列出的實體汽車站點：
  - 移除誤併的 Hi PARKING 一般臨停／月租停車場 (ParkingBrnhcdQ)
  - 過濾「路邊租還[機車] / 隨租隨還_城市」非實體佔位點
  - 過濾純機車同站站點與已知撤站幽靈點，並移除依關鍵字推測的假分類欄位
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_FILE = Path(__file__).parent.parent / "data" / "irent_stations.json"

API_URL = "https://www.irentcar.com.tw/EasyrentService2019/api/iRentWeb/LOCATION_Q"
MIN_EXPECTED_STATIONS = 500
MAX_RETRIES = 2

# 已知官方 App 撤站／停用／幽靈站點黑名單（LOCATION_Q 舊歷史資料庫遺留）
DEFUNCT_STATION_IDS = {
    5861,  # iRent臺北和平籃球館站（已於真實 App 撤站）
}
DEFUNCT_KEYWORDS = (
    "和平籃球館",
)

SCOOTER_NAME_PATTERN = re.compile(
    r"(同站機車|機車同站|機車站|機車停車場|[\(（\[【\-]機車[\)）\]】]?$|[\(（\[【]機車[\)）\]】]|\]機車)"
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/json;charset=utf-8",
    "Referer": "https://www.irentcar.com.tw/irent/web/location.shtml",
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


def _is_placeholder_station(name: str, address: str) -> bool:
    """判斷是否為非實體站點的城市隨還佔位點（例如「詳見APP服務範圍」）"""
    if name.startswith("iRent隨租隨還") or name.startswith("iRent路邊租還"):
        return True
    addr_lower = address.lower()
    return (
        "詳見app" in addr_lower
        or "範圍詳app" in addr_lower
        or "服務範圍" in addr_lower
    )


def _is_scooter_only_station(name: str) -> bool:
    """精準判斷純機車同站點，避免誤刪含『請勿將機車停放場內』警語的汽車站"""
    return bool(SCOOTER_NAME_PATTERN.search(name))


def _request_location_q() -> dict:
    """呼叫 LOCATION_Q，失敗時最多重試 MAX_RETRIES 次"""
    payload = json.dumps({"CITY": "A", "SOURCE": "WEB"}).encode("utf-8")
    last_err = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(API_URL, data=payload, headers=HEADERS)
            print(f"呼叫 iRent API ({attempt + 1}/{MAX_RETRIES + 1}): {API_URL}")
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            last_err = e
            print(f"  第 {attempt + 1} 次請求失敗: {e}")
            if attempt < MAX_RETRIES:
                time.sleep(2)
    raise last_err


def fetch_all_irent_stations() -> list[dict]:
    """呼叫 LOCATION_Q 取得並過濾全台灣 iRent 官網汽車據點"""
    data = _request_location_q()
    table1 = data.get("DATA", {}).get("Table1", [])
    print(f"API 回傳 {len(table1)} 筆原始資料")

    stations = []
    seen_ids = set()
    filtered_stats = {
        "invalid": 0,
        "defunct": 0,
        "placeholder": 0,
        "scooter": 0,
        "duplicate": 0,
    }

    for s in table1:
        coords = _parse_tw_coords(s.get("LAT", ""), s.get("LON", ""))
        name = str(s.get("STANAME", "")).strip()
        if not coords or not name:
            filtered_stats["invalid"] += 1
            continue

        station_id = s.get("STARFNBR")
        if station_id in DEFUNCT_STATION_IDS or any(dk in name for dk in DEFUNCT_KEYWORDS):
            filtered_stats["defunct"] += 1
            continue

        address = _clean_address(s.get("CITYADD", ""))
        if _is_placeholder_station(name, address):
            filtered_stats["placeholder"] += 1
            continue

        if _is_scooter_only_station(name):
            filtered_stats["scooter"] += 1
            continue

        sid_str = f"irent_{station_id}" if station_id else None
        if sid_str and sid_str in seen_ids:
            filtered_stats["duplicate"] += 1
            continue
        if sid_str:
            seen_ids.add(sid_str)

        lat, lng = coords
        stations.append({
            "id": sid_str,
            "name": name,
            "address": address,
            "lat": lat,
            "lng": lng,
        })

    print(
        f"有效站點: {len(stations)} 筆 | 已過濾: "
        f"撤站={filtered_stats['defunct']}, "
        f"非實體佔位={filtered_stats['placeholder']}, "
        f"純機車={filtered_stats['scooter']}, "
        f"無效座標={filtered_stats['invalid']}, "
        f"重複={filtered_stats['duplicate']}"
    )
    return stations


def main():
    print("=== iRent 站點爬蟲開始 ===\n")

    try:
        stations = fetch_all_irent_stations()
    except Exception as e:
        print(f"API 呼叫失敗: {e}")
        sys.exit(1)

    if len(stations) < MIN_EXPECTED_STATIONS:
        print(f"錯誤：有效站點僅 {len(stations)} 筆（低於安全下限 {MIN_EXPECTED_STATIONS}），停止覆寫檔案。")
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
