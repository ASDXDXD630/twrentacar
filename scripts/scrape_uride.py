"""
URiDE (恣意) 站點爬蟲
使用官方公開 API 完整同步所有「恣意租還」站點（直接覆寫最新清單，自動清除已下架站點）
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_FILE = Path(__file__).parent.parent / "data" / "uride_stations.json"
APIGW = "https://web-apigw.uridego.com.tw/sharecar-backstage-service/openapi/officialweb"
MIN_EXPECTED_STATIONS = 50

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://www.uridego.com.tw",
    "Referer": "https://www.uridego.com.tw/",
}


def fetch_regions(station_type: str) -> list[dict]:
    url = f"{APIGW}/regions?language=zh-TW&stationType={station_type}"
    print(f"取得 URiDE 地區清單: {url}")
    try:
        req = urllib.request.Request(url, headers={k: v for k, v in HEADERS.items() if k != "Content-Type"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8")).get("regions", [])
    except Exception as e:
        print(f"  地區 API 失敗: {e}")
        return []


def query_stations_for_county(county: dict, station_type: str) -> tuple[list[dict], bool]:
    url = f"{APIGW}/stations/search?language=zh-TW"

    payload = {
        "regions": [{
            "id": county.get("id"),
            "children": [child.get("id") for child in county.get("children", [])]
        }],
        "stationType": station_type
    }

    data = json.dumps(payload).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=data, headers=HEADERS, method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8")).get("stations", []), True
    except Exception as e:
        print(f"  查詢縣市 {county.get('name')} 失敗: {e}")
        return [], False


def _normalize_uride(s: dict) -> dict:
    return {
        "id": s.get("id") or s.get("stationId"),
        "code": s.get("code") or s.get("stationCode", ""),
        "name": str(s.get("name") or s.get("stationName") or "").strip(),
        "address": str(s.get("address") or s.get("stationAddress") or "").strip(),
        "lat": float(s.get("lat") or s.get("latitude") or 0),
        "lng": float(s.get("lng") or s.get("longitude") or 0)
    }


def _station_sort_key(station: dict) -> tuple[int, int | str]:
    sid = station.get("id")
    if isinstance(sid, int):
        return (0, sid)
    if sid is not None and str(sid).isdigit():
        return (0, int(str(sid)))
    return (1, str(sid or ""))


def _load_existing_by_id(existing_file: Path) -> dict:
    if not existing_file.exists():
        return {}
    try:
        with open(existing_file, "r", encoding="utf-8") as f:
            existing = json.load(f)
        return {s["id"]: s for s in existing if s.get("id") is not None}
    except Exception:
        return {}


def main():
    print("=== URiDE 站點爬蟲開始 ===\n")

    station_type = "RENT_FROM_ANY_PLACE"
    regions = fetch_regions(station_type)

    if not regions:
        print("無法取得地區清單")
        sys.exit(1)

    print(f"取得 {len(regions)} 個縣市區域")

    all_stations = []
    failed_counties = 0
    for county in regions:
        name = county.get("name")
        print(f"正在抓取 {name}...")
        stations, ok = query_stations_for_county(county, station_type)
        if not ok:
            failed_counties += 1
            continue
        print(f"  找到 {len(stations)} 個站點")
        for s in stations:
            all_stations.append(_normalize_uride(s))
        time.sleep(0.5)  # 禮貌延遲

    if failed_counties > 0:
        print(f"\n錯誤：有 {failed_counties} 個縣市查詢失敗，為避免誤刪現有站點，本次不覆寫資料。")
        sys.exit(1)

    # 先以站點 ID 去重，再以座標去重
    seen_ids = set()
    seen_coords = set()
    unique_stations = []
    for s in all_stations:
        sid = s.get("id")
        if not sid or not s.get("lat") or not s.get("lng"):
            continue
        coord_key = f"{s['lat']:.5f},{s['lng']:.5f}"
        if sid in seen_ids or coord_key in seen_coords:
            continue
        seen_ids.add(sid)
        seen_coords.add(coord_key)
        unique_stations.append(s)

    if len(unique_stations) < MIN_EXPECTED_STATIONS:
        print(f"\n錯誤：有效站點僅 {len(unique_stations)} 筆（低於安全下限 {MIN_EXPECTED_STATIONS}），停止覆寫以防異常清空。")
        sys.exit(1)

    unique_stations.sort(key=_station_sort_key)

    existing_by_id = _load_existing_by_id(OUTPUT_FILE)
    new_ids = {s["id"] for s in unique_stations}
    added_ids = new_ids - set(existing_by_id)
    removed_ids = set(existing_by_id) - new_ids

    print(f"\nAPI 抓取完畢，共取得 {len(unique_stations)} 個有效獨立站點")
    print(f"同步統計：{len(existing_by_id)} → {len(unique_stations)}（新增 {len(added_ids)} 個、移除已下架 {len(removed_ids)} 個）")

    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(unique_stations, f, ensure_ascii=False, indent=2)
    print(f"✅ 儲存完成：{len(unique_stations)} 個站點 → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
