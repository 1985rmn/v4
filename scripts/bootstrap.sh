#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_ROOT="${V4_DATA_ROOT:-$ROOT_DIR/state}"

mkdir -p "$ROOT_DIR/config"
mkdir -p "$ROOT_DIR/artifacts"
mkdir -p "$ROOT_DIR/testdata"
mkdir -p "$DATA_ROOT"/catalog
mkdir -p "$DATA_ROOT"/imports/audio
mkdir -p "$DATA_ROOT"/recordings
mkdir -p "$DATA_ROOT"/events/clips
mkdir -p "$DATA_ROOT"/analysis/runs

if [[ ! -f "$ROOT_DIR/config/versions.json" ]]; then
  cat > "$ROOT_DIR/config/versions.json" <<'JSON'
{
  "feature_schema_version": "v1",
  "extractor_hash": "pending",
  "taxonomy_version": "v1",
  "model_version": "v0"
}
JSON
fi

echo "v4 bootstrap complete"
echo "ROOT_DIR=$ROOT_DIR"
echo "V4_DATA_ROOT=$DATA_ROOT"
