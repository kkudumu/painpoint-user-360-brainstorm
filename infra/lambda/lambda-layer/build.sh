#!/usr/bin/env bash
# Build a Lambda layer zip with the runtime deps for user360, Linux/x86_64.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/layer.zip"

rm -rf "$HERE/python" "$OUT"
docker run --rm \
  --platform linux/amd64 \
  -v "$HERE":/work -w /work \
  public.ecr.aws/lambda/python:3.12 \
  bash -c "pip install --no-cache-dir -r requirements.txt -t python/ && python -c 'import boto3, duckdb, httpx, pyarrow, tenacity; print(\"ok\")'"

cd "$HERE"
zip -qr "$OUT" python/
echo "built $OUT ($(du -h "$OUT" | cut -f1))"
