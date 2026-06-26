SELECT 'Processing silver layer: COCO' AS status;

DROP TABLE IF EXISTS silver.coco_annotations;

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
        ROW_NUMBER() OVER (
            PARTITION BY image_id, category, bbox
            ORDER BY image_id DESC
        ) AS row_num
    FROM standardized_raw
)
SELECT
    image_uri,
    image_id,
    category,
    bbox,
    caption
FROM ranked_annotations
WHERE row_num = 1; -- dedup: (image_id, category, bbox) treated as the uniqueness key


-- 2. VisDrone: raw -> silver
SELECT 'Processing silver layer: VisDrone' AS status;

DROP TABLE IF EXISTS silver.visdrone_fragments;

CREATE TABLE silver.visdrone_fragments AS
SELECT
    TRIM(clip_uri) AS clip_uri,
    TRIM(sequence) AS sequence, -- needed for version-control demo's self-join
    CAST(fragment_id AS INT) AS fragment_id,
    CAST(start_frame AS INT) AS start_frame,
    CAST(end_frame AS INT) AS end_frame,
    CAST(start_time AS DOUBLE) AS start_time,
    CAST(end_time AS DOUBLE) AS end_time,
    CAST(n_objects AS INT) AS n_objects,
    TRIM(category_summary) AS category_summary
FROM raw.visdrone_fragments;


-- 3. Schema evolution: add a congestion flag
SELECT 'Schema evolution: adding is_highly_congested' AS status;

ALTER TABLE silver.visdrone_fragments ADD COLUMN is_highly_congested BOOLEAN;

-- Threshold is the median n_objects across all fragments, not a fixed
-- constant -- real fragment sizes vary widely by sequence, so a flat
-- number either marks everything congested or nothing.
UPDATE silver.visdrone_fragments
SET is_highly_congested = (n_objects >= (SELECT MEDIAN(n_objects) FROM silver.visdrone_fragments));