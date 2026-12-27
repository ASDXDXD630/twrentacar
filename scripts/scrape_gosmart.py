"""
GoSmart (格上) 站點驗證與維護腳本
由於格上 GoSmart 共享車 App 站點端點 (gateway.api.car-plus.com.tw/car2go/v1/stations) 需會員登入 Token 授權 (HTTP 401)，
且官網公開 API 僅提供傳統短租門市與訂閱車取車點，因此 data/gosmart_stations.json 採用自官方 GoSmart App
「【異站租還】還車範圍」實機地圖逐一核對之合作調度停車場站點（站名標有「-調」）。

本腳本於每週 GitHub Actions 自動排程執行時，負責驗證既有 App 實測核對站點之欄位與台灣座標合法性並予以保留，
避免誤用傳統門市覆蓋或將已核對之真實共享車調度站清空。
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_FILE = Path(__file__).parent.parent / "data" / "gosmart_stations.json"


def validate_stations(stations: list) -> list:
    valid = []
    seen_names = set()
    for idx, s in enumerate(stations, 1):
        if not isinstance(s, dict):
            continue
        name = str(s.get("name", "")).strip()
        address = str(s.get("address", "")).strip()
        lat = s.get("lat")
        lng = s.get("lng")
        if not name or name in seen_names:
            continue
        if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
            continue
        if not (21.8 <= float(lat) <= 25.4 and 119.9 <= float(lng) <= 122.1):
            continue
        seen_names.add(name)
        valid.append({
            "id": s.get("id") or f"gosmart_s2g_{idx:03d}",
            "name": name,
            "address": address,
            "lat": round(float(lat), 6),
            "lng": round(float(lng), 6),
        })
    return valid


def main():
    print("=== GoSmart 異站租還合作站點驗證開始 ===\n")
    if not OUTPUT_FILE.exists():
        print(f"⚠️ 找不到 {OUTPUT_FILE}，建立空白清單。")
        OUTPUT_FILE.write_text("[]\n", encoding="utf-8")
        return

    try:
        existing = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"❌ 讀取 {OUTPUT_FILE} 失敗: {exc}", file=sys.stderr)
        sys.exit(1)

    validated = validate_stations(existing if isinstance(existing, list) else [])
    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(validated, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"ℹ️ GoSmart 共享車 API 需登入授權；已驗證並保留 App 實測核對之【異站租還】合作停車場共 {len(validated)} 站 → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
