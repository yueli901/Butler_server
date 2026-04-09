#!/bin/bash
# Build the sandbox Docker image
set -e
cd "$(dirname "$0")"
docker build -t inventory-sandbox .
echo "✓ inventory-sandbox image built"
