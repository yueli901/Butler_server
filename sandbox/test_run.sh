#!/bin/bash
# Test the sandbox with the built-in low_stock_check task
set -e
cd "$(dirname "$0")/.."

echo "--- Running built-in task (low_stock_check) ---"
TMP_INPUT="$(mktemp -d)"
TMP_OUTPUT="$(mktemp -d)"

cat > "$TMP_INPUT/items.csv" << 'CSVEOF'
name,quantity,unit,location,expiry_date,low_stock_threshold,category,tags,updated_at,notes
燕麦奶,2,瓶,冰箱,,3,饮品,,2026-04-10 09:00:00,
鸡蛋,12,个,冰箱,,6,生鲜,,2026-04-10 09:00:00,
CSVEOF

cat > "$TMP_INPUT/input.json" << 'JSONEOF'
{"task_type": "low_stock_check"}
JSONEOF

docker run --rm \
  -v "$TMP_INPUT:/sandbox/input:ro" \
  -v "$TMP_OUTPUT:/sandbox/output" \
  inventory-sandbox

echo ""
echo "--- result.json ---"
cat "$TMP_OUTPUT/result.json"
echo ""

rm -rf "$TMP_INPUT" "$TMP_OUTPUT"
