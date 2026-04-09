#!/bin/bash
# Test the sandbox with the built-in low_stock_check task
set -e
cd "$(dirname "$0")/.."

echo "--- Running built-in task (low_stock_check) ---"
rm -f test_output/result.json

docker run --rm \
  -v "$(pwd)/test_input:/sandbox/input:ro" \
  -v "$(pwd)/test_output:/sandbox/output" \
  inventory-sandbox

echo ""
echo "--- result.json ---"
cat test_output/result.json
echo ""
