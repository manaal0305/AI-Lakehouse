# Project Report: Multimodal ML Lakehouse Design & Implementation

## 1. Separation of Compute and Storage

In traditional database setups, the query engine and the actual data files live on the same machine. While that works fine for simple text tables, it breaks down quickly when dealing with heavy machine learning assets like raw images and video clips. If you scale up storage to hold terabytes of video, you end up overpaying for compute power that isn't being used.

To fix this, this project splits compute and storage completely apart. DuckDB is used strictly as the compute engine to handle SQL logic and metadata planning, while a local RustFS object storage server (accessed via an S3-compatible API) handles the actual file storage.

The connection between the two is handled entirely in the database initialization step (`00_attach.sql`):

```sql
INSTALL httpfs;
LOAD httpfs;
CREATE OR REPLACE SECRET rustfs (
    TYPE s3,
    KEY_ID 'rustfsadmin',
    SECRET 'rustfsadmin',
    ENDPOINT 'rustfs:9000',
    URL_STYLE 'path',
    USE_SSL false
);
ATTACH 'ducklake:metadata.ducklake' AS lake (DATA_PATH 's3://lakehouse/');
```

With this architecture, all the heavy unstructured assets, like raw COCO images and VisDrone video frames, are streamed and saved directly to the S3 bucket (`s3://lakehouse/assets/...`). DuckDB never loads raw image pixels into its own database rows. Instead, it only keeps track of lightweight text pointers, bounding box coordinates, and schema definitions. This setup makes it possible to throw millions of images into object storage without slowing down SQL queries or bloating the database's memory footprint.

## 2. Immutable Object Storage & Transactional Snapshots

Instead of modifying existing data files directly when an `UPDATE` or `DELETE` statement runs, the lakehouse treats storage as completely immutable (unchangeable). Modifying files in place risks corrupted data if a script crashes halfway through, and it prevents multiple users from querying the data safely at the same time.

Using the DuckLake extension, every single data write or schema change is purely additive. When new data comes in, it is written to a brand-new, isolated Parquet file inside the S3 bucket. Once the file is written completely, the system updates its internal transaction log to point to this new file, incrementing the system's `snapshot_id`.

The latest successful `./rebuild.sh` run shows this layout clearly in the terminal output:

```
┌─────────────┬───────────────────────┬────────────────┐
│ snapshot_id │     snapshot_time     │ commit_message │
├─────────────┼───────────────────────┼────────────────┤
│         116 │ 2026-06-26 22:25:34   │ NULL           │
│         115 │ 2026-06-26 22:25:34   │ NULL           │
│         114 │ 2026-06-26 22:25:34   │ NULL           │
└─────────────┴───────────────────────┴────────────────┘
```

Because old files are never altered, read operations and write operations never block each other. When a user runs a query, they are safely reading a frozen, consistent snapshot of the data from a specific point in time, fulfilling standard ACID database guarantees.

## 3. Time Travel, Snapshot Comparisons, and State Rollbacks

Because data changes track linearly through these snapshot IDs, the lakehouse allows looking back at previous database states or undoing mistakes without needing to restore a massive database backup file. This behavior was tested and verified using the `version_control_demo.py` script.

The script simulates a realistic data corruption and recovery lifecycle across three snapshot phases:

1. **Baseline Stable State (`Snapshot ID: 114`)**: The initial data ingestion finishes cleanly, populating the raw tables with accurate COCO and VisDrone annotations.
2. **Data Corruption Event (`Snapshot ID: 115`)**: A broken transform script is simulated, executing an accidental, unconstrained `UPDATE` query that replaces valid feature columns with `-999` error flags.
3. **Recovery and Rollback (`Snapshot ID: 116`)**: Rather than writing a messy manual query to try and fix the numbers, DuckDB's time-travel syntax (`AT (VERSION => n)`) is used to select the exact data state from right before the corruption happened. That clean state is then written back to the active table:

```sql
CREATE OR REPLACE TABLE silver.visdrone_fragments AS 
SELECT * FROM silver.visdrone_fragments AT (VERSION => 114);
```

This operation restores the active table back to healthy by creating a new forward transaction (`Snapshot 116`). It fixes the problem immediately while keeping the historic record of the mistake intact for auditing.

## 4. No-Primary-Key Data Quality Strategy

Traditional relational databases rely on primary keys to prevent duplicate records. However, checking every single incoming row against a primary key slows down data ingestion significantly when ingesting millions of machine learning annotations at a time.

To maintain high data quality without the performance hit of a primary key index, the pipeline handles deduplication downstream in the Silver layer (`20_silver.sql`). SQL window functions are used to find and filter out duplicate rows on the fly during the transformation step.

For example, the COCO annotation deduplication query uses the following logic:

```sql
CREATE TABLE silver.coco_annotations AS 
WITH standardized_raw AS (
    SELECT 
        TRIM(image_uri) AS image_uri, 
        CAST(image_id AS BIGINT) AS image_id, 
        LOWER(TRIM(category)) AS category, 
        CAST(bbox AS VARCHAR) AS bbox, 
        COALESCE(TRIM(caption), 'No description provided') AS caption 
    FROM raw.coco_annotations 
    WHERE image_uri IS NOT NULL
), 
ranked_annotations AS (
    SELECT *, 
        ROW_NUMBER() OVER(
            PARTITION BY image_id, category, bbox 
            ORDER BY image_id DESC
        ) as row_num 
    FROM standardized_raw    
)
SELECT image_uri, image_id, category, bbox, caption 
FROM ranked_annotations 
WHERE row_num = 1;
```

This query assigns a row number to every row that shares the same `image_id`, `category`, and `bbox`. Since all rows in a given partition share the same `image_id` by definition, the `ORDER BY image_id DESC` isn't picking the "newest" row — it's a tie-breaker that determines which physical copy survives when duplicates exist. Whichever row lands at `row_num = 1` is kept; everything else in that partition is a duplicate and gets removed by the final `WHERE row_num = 1`. What matters isn't which specific copy survives, only that exactly one does — this is what makes the dedup work without a primary key.

At the same time, functions like `TRIM`, `LOWER`, and `COALESCE` standardize spelling and fix empty text values.

## 5. Architectural Trade-offs: SQL Database Catalogs vs File-Only Metadata

One of the biggest decisions was using a unified, SQL-based catalog database file (`metadata.ducklake`) to track the lakehouse state instead of using decentralized metadata sidecar files (like individual JSON or text logs) scattered next to the data files in S3.

### Advantages

Using a real SQL database catalog means all metadata can be managed using standard SQL syntax. To look at transaction logs, compare table histories side-by-side, or calculate aggregate dataset metrics, basic `SELECT` and `JOIN` statements are all that's needed. The database engine handles sorting and indexing automatically, removing the need for custom Python parsing scripts just to check dataset health.

### Disadvantages

The downside to this approach is that the `metadata.ducklake` catalog file becomes a single point of failure. If an execution crash locks or corrupts this single catalog file, the entire data lakehouse breaks. Even if the underlying data Parquet shards inside the S3 bucket are perfectly safe and undamaged, no tools can read or find them because the central catalog dictionary is unreadable. File-only formats (like Iceberg or Delta) reduce this risk by keeping metadata headers attached to individual data partitions, sacrificing centralized SQL simplicity for better fault isolation.

## 6. Metadata Push-Down Optimization

When training computer vision models, a common bottleneck is transferring massive video files or high-resolution image folders over a network just to find a few specific training examples. This wastes network bandwidth and slows down model initialization.

The architecture solves this by using a metadata push-down optimization pattern during the unstructured ingestion pass (`visdrone_ingest.py`). While heavy video sequences are compressed into ZIP files and stored safely inside the S3 object storage bucket, the script parses out the lightweight bounding box annotations and builds a dense summary index in the catalog.

During the schema evolution step, a custom boolean column called `is_highly_congested` is computed. If an ML engineer wants to isolate high-density traffic scenes for a specific training run, they run a quick metadata query first:

```sql
SELECT clip_uri, fragment_id, start_frame, end_frame, n_objects 
FROM silver.visdrone_fragments 
WHERE is_highly_congested = TRUE 
ORDER BY n_objects DESC 
LIMIT 5;
```

Instead of downloading gigabytes of video files to look for busy scenes, DuckDB scans the tiny, highly compressed Parquet metadata records in milliseconds. The query engine filters out the unneeded rows instantly. Once the query identifies the exact top 5 high-density clip fragments, the ML data loaders read the specific `clip_uri` pointers and pull only those targeted video bundles from S3. This pattern minimizes network usage and keeps model training workflows fast.
