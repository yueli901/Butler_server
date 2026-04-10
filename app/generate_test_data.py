"""Generate complex, realistic test data for user_001."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "user_001"


def write_csv(path: Path, rows, fieldnames):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


ITEM_FIELDS = ["name", "quantity", "unit", "location", "expiry_date", "low_stock_threshold", "category", "tags", "updated_at", "notes", "_version"]
SHOPPING_FIELDS = ["name", "shopping_qty", "unit", "updated_at", "_version"]

ITEMS = [
    {"name": "燕麦奶", "quantity": "6", "unit": "瓶", "location": "冰箱", "expiry_date": "2026-04-20", "low_stock_threshold": "2", "category": "饮品", "tags": "", "notes": ""},
    {"name": "鸡蛋", "quantity": "3", "unit": "个", "location": "冰箱", "expiry_date": "2026-04-12", "low_stock_threshold": "6", "category": "生鲜", "tags": "low_stock", "notes": ""},
    {"name": "酸奶", "quantity": "2", "unit": "盒", "location": "冰箱", "expiry_date": "2026-04-03", "low_stock_threshold": "3", "category": "饮品", "tags": "expired", "notes": "已过期"},
    {"name": "牛奶", "quantity": "1", "unit": "瓶", "location": "冰箱", "expiry_date": "2026-04-10", "low_stock_threshold": "2", "category": "饮品", "tags": "low_stock", "notes": ""},
    {"name": "咖啡豆", "quantity": "500", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "100", "category": "饮品", "tags": "Monmouth", "notes": "Monmouth品牌"},
    {"name": "抽纸", "quantity": "3", "unit": "包", "location": "卫生间", "expiry_date": "", "low_stock_threshold": "5", "category": "日用品", "tags": "low_stock", "notes": ""},
    {"name": "胖大海", "quantity": "80", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "20", "category": "中药", "tags": "中药材", "notes": ""},
    {"name": "菊花", "quantity": "200", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "50", "category": "中药", "tags": "中药材", "notes": ""},
    {"name": "红豆", "quantity": "1000", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "200", "category": "干货", "tags": "", "notes": ""},
    {"name": "牛肉", "quantity": "0", "unit": "克", "location": "冷冻", "expiry_date": "", "low_stock_threshold": "500", "category": "冷冻肉类", "tags": "low_stock", "notes": ""},
    {"name": "猪肉", "quantity": "800", "unit": "克", "location": "冷冻", "expiry_date": "2026-05-01", "low_stock_threshold": "300", "category": "冷冻肉类", "tags": "", "notes": ""},
    {"name": "洗洁精", "quantity": "1", "unit": "瓶", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "1", "category": "日用品", "tags": "low_stock", "notes": ""},
    {"name": "洗手液", "quantity": "2", "unit": "瓶", "location": "卫生间", "expiry_date": "", "low_stock_threshold": "1", "category": "日用品", "tags": "", "notes": ""},
    {"name": "大米", "quantity": "5000", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "2000", "category": "主食", "tags": "东北", "notes": "东北大米"},
    {"name": "面粉", "quantity": "1000", "unit": "克", "location": "橱柜", "expiry_date": "2026-06-15", "low_stock_threshold": "500", "category": "主食", "tags": "", "notes": ""},
    {"name": "酱油", "quantity": "1", "unit": "瓶", "location": "橱柜", "expiry_date": "2027-01-01", "low_stock_threshold": "1", "category": "调味品", "tags": "", "notes": "生抽"},
    {"name": "食盐", "quantity": "2", "unit": "袋", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "1", "category": "调味品", "tags": "", "notes": ""},
    {"name": "白糖", "quantity": "500", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "200", "category": "调味品", "tags": "", "notes": ""},
    {"name": "香蕉", "quantity": "6", "unit": "个", "location": "橱柜", "expiry_date": "2026-04-08", "low_stock_threshold": "3", "category": "水果", "tags": "near_expiry", "notes": ""},
    {"name": "苹果", "quantity": "4", "unit": "个", "location": "冰箱", "expiry_date": "2026-04-15", "low_stock_threshold": "3", "category": "水果", "tags": "", "notes": ""},
    {"name": "垃圾袋", "quantity": "30", "unit": "个", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "10", "category": "日用品", "tags": "", "notes": "大号"},
    {"name": "保鲜膜", "quantity": "1", "unit": "盒", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "1", "category": "日用品", "tags": "low_stock", "notes": ""},
    {"name": "鸡胸肉", "quantity": "600", "unit": "克", "location": "冷冻", "expiry_date": "2026-04-25", "low_stock_threshold": "300", "category": "冷冻肉类", "tags": "", "notes": ""},
    {"name": "豆腐", "quantity": "2", "unit": "盒", "location": "冰箱", "expiry_date": "2026-04-07", "low_stock_threshold": "1", "category": "生鲜", "tags": "near_expiry", "notes": ""},
    {"name": "生姜", "quantity": "100", "unit": "克", "location": "橱柜", "expiry_date": "", "low_stock_threshold": "50", "category": "调味品", "tags": "", "notes": ""},
]

SHOPPING = [
    {"name": "咖啡滤纸", "shopping_qty": "100", "unit": "个"},
    {"name": "鸡蛋", "shopping_qty": "24", "unit": "个"},
    {"name": "酸奶", "shopping_qty": "6", "unit": "盒"},
    {"name": "牛肉", "shopping_qty": "1000", "unit": "克"},
    {"name": "洗洁精", "shopping_qty": "1", "unit": "瓶"},
    {"name": "香蕉", "shopping_qty": "6", "unit": "个"},
]


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = "2026-04-07 09:00:00"
    for item in ITEMS:
        item.setdefault("updated_at", now)
        item.setdefault("_version", "1")
    # Inactive item has older timestamp
    for item in ITEMS:
        if item["quantity"] == "0" and item["name"] == "牛肉":
            item["updated_at"] = "2026-03-20 10:00:00"
    write_csv(DATA_DIR / "items.csv", ITEMS, ITEM_FIELDS)
    for row in SHOPPING:
        row.setdefault("updated_at", now)
        row.setdefault("_version", "1")
    write_csv(DATA_DIR / "shopping.csv", SHOPPING, SHOPPING_FIELDS)
    # Remove legacy files
    for legacy in ["templates.csv", "categories.csv", "category_assignments.csv", "tags.csv", "tag_assignments.csv"]:
        p = DATA_DIR / legacy
        if p.exists():
            p.unlink()
    print(f"Generated: {len(ITEMS)} items, {len(SHOPPING)} shopping")
    print(f"Written to {DATA_DIR}")


if __name__ == "__main__":
    main()
