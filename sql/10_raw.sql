-- Raw layer landing strategy
--
-- This file is intentionally minimal. COCO and VisDrone are not plain
-- tabular sources -- before any row lands in raw.*, the ingestion scripts
-- have to decode images/frames, upload the heavy bytes to RustFS, and
-- replace them with URIs (per the project rule that image/video bytes
-- never enter a DuckLake table directly). That byte-handling step has to
-- happen in Python (boto3 for S3 puts, PIL/zipfile for encoding), so by
-- the time a CREATE TABLE statement runs, the real work is already done.
--
-- Raw-layer tables are created in:
--
--   notebooks/coco_ingest.py     -> CREATE TABLE raw.coco_annotations
--   notebooks/visdrone_ingest.py -> CREATE TABLE raw.visdrone_fragments
--
-- Both scripts stage data as Parquet under /data/local, then run
-- CREATE TABLE ... AS SELECT FROM read_parquet(...) against the DuckLake
-- connection (after sql/00_attach.sql). Each such CREATE TABLE produces
-- its own snapshot, visible via ducklake_snapshots('lake').
--
-- Sanity checks on the current raw layer state:

SELECT 'Raw layer check: COCO' AS status;
SELECT COUNT(*) AS total_rows, COUNT(DISTINCT image_id) AS distinct_images
FROM raw.coco_annotations;

SELECT 'Raw layer check: VisDrone' AS status;
SELECT COUNT(*) AS total_fragments, COUNT(DISTINCT sequence) AS distinct_sequences
FROM raw.visdrone_fragments;