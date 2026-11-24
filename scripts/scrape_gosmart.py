"""
GoSmart (格上) 站點爬蟲
目前格上 GoSmart 共享車尚無對外公開的站點 API，
因此已停用先前誤抓的傳統短租門市 (common/srental/v1/station) 與訂閱車取車點 (common/subscribe/stations)，
同時清空早期手動寫死的無法驗證點位，避免誤標為 GoSmart 共享車特約場。
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

OUTPUT_FILE = Path(__file__).parent.parent / "data" / "gosmart_stations.json"


def main():
    print("=== GoSmart 站點爬蟲開始 ===\n")
    print("ℹ️ 目前 GoSmart 共享車尚無公開站點 API，已停用傳統短租門市與訂閱車點抓取，避免誤標為共享車隨還特約場。")

    with open(OUTPUT_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump([], f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"✅ 已清空殘留與非共享車點位：0 個站點 → {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
