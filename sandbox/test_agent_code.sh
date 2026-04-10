#!/bin/bash
# Test the sandbox with agent-generated code (task.py mode)
set -e
cd "$(dirname "$0")/.."

# Create a temp input dir with CSVs + a task.py
TMPDIR=$(mktemp -d)

cat > "$TMPDIR/items.csv" << 'CSVEOF'
name,quantity,unit,location,expiry_date,low_stock_threshold,category,tags,updated_at,notes
胖大海,80,克,橱柜,,20,中药,,2026-04-10 09:00:00,
燕麦奶,6,瓶,冰箱,,2,饮品,,2026-04-10 09:00:00,
CSVEOF

cat > "$TMPDIR/task.py" << 'PYEOF'
import csv, json

with open("items.csv") as f:
    rows = list(csv.DictReader(f))

# Subtract 20g from 胖大海
for r in rows:
    if r["name"] == "胖大海":
        r["quantity"] = str(max(0, int(r["quantity"]) - 20))

fieldnames = list(rows[0].keys())
with open("items.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)

with open("result.json", "w") as f:
    json.dump({"status": "success", "summary": "胖大海减20克", "changed_files": ["items.csv"]}, f, ensure_ascii=False)

print("胖大海已减少20克")
PYEOF

OUTDIR=$(mktemp -d)

echo "--- Running agent-generated code ---"
docker run --rm \
  -v "$TMPDIR:/sandbox/input:ro" \
  -v "$OUTDIR:/sandbox/output" \
  inventory-sandbox

echo ""
echo "--- stdout above ---"
echo ""
echo "--- result.json ---"
cat "$OUTDIR/result.json"
echo ""
echo ""
echo "--- updated items.csv (first 5 lines) ---"
head -5 "$OUTDIR/items.csv"

rm -rf "$TMPDIR" "$OUTDIR"
