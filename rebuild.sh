#!/usr/bin/env bash
set -e

echo "=== Rebuilding lakehouse from scratch ==="

echo "[1/5] Clearing stale local Parquet staging files..."
rm -f /data/local/*_raw_tmp.parquet

echo "[2/5] Running raw ingestion (COCO, VisDrone)..."
python notebooks/coco_ingest.py
python notebooks/visdrone_ingest.py

echo "[3/5] Building silver layer..."
python -c "import duckdb; con=duckdb.connect(); con.execute(open('sql/00_attach.sql').read()); con.execute(open('sql/20_silver.sql').read()); print('Silver layer built.')"

echo "[4/5] Building gold layer..."
python -c "import duckdb; con=duckdb.connect(); con.execute(open('sql/00_attach.sql').read()); con.execute(open('sql/30_gold.sql').read()); print('Gold layer built.')"

echo "[5/5] Sanity check..."
python -c "
import duckdb
con = duckdb.connect()
con.execute(open('sql/00_attach.sql').read())

print('\nRecent snapshots:')
print(con.sql('FROM ducklake_snapshots(\'lake\') ORDER BY snapshot_id DESC LIMIT 5'))

print('\nCOCO silver row count:')
print(con.sql('SELECT COUNT(*) AS total_rows FROM silver.coco_annotations'))

print('\nVisDrone gold row count:')
print(con.sql('SELECT COUNT(*) AS total_rows FROM gold.visdrone_priority_inference'))
"

echo "=== Rebuild complete ==="