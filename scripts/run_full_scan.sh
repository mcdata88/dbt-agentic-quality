#!/usr/bin/env bash
set -euo pipefail

# ──────────────────────────────────────────────────────────────
# Run the complete agentic quality pipeline:
#   1. dbt build (run + test)
#   2. Quality scanner
#   3. Anomaly detector
#   4. Test writer (suggest mode)
#   5. Remediation agent (suggest mode)
# ──────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_DIR"

TARGET="${1:-dev}"
LAYER="${2:-marts}"

echo "═══════════════════════════════════════════════════════"
echo "  dbt Agentic Quality — Full Scan"
echo "  Target: $TARGET | Layer: $LAYER"
echo "═══════════════════════════════════════════════════════"
echo ""

mkdir -p output

# Step 1: dbt build
echo "▶ Step 1: dbt build"
cd dbt_project
dbt deps --quiet
dbt build --target "$TARGET" 2>&1 | tee ../output/dbt_build.log
cd ..
echo ""

# Step 2: Quality Scanner
echo "▶ Step 2: Quality Scanner"
python agents/quality_scanner.py \
  --target "$TARGET" \
  --layer "$LAYER" \
  --threshold 0.05
echo ""

# Step 3: Anomaly Detector
echo "▶ Step 3: Anomaly Detector"
MODELS=$(cd dbt_project && dbt ls --resource-type model --select "$LAYER" --output name 2>/dev/null | tr '\n' ',')
python agents/anomaly_detector.py \
  --target "$TARGET" \
  --lookback-days 30 \
  --sensitivity medium \
  --models "$MODELS"
echo ""

# Step 4: Test Writer
echo "▶ Step 4: Test Writer (suggest mode)"
python agents/test_writer.py \
  --target "$TARGET"
echo ""

# Step 5: Remediation
echo "▶ Step 5: Remediation Agent (suggest mode)"
python agents/remediation_agent.py \
  --target "$TARGET" \
  --mode suggest
echo ""

echo "═══════════════════════════════════════════════════════"
echo "  Scan complete. Results in: output/"
echo "═══════════════════════════════════════════════════════"
