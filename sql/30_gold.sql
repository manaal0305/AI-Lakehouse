SELECT 'Building gold layer' AS status;

DROP TABLE IF EXISTS gold.coco_training_set;
CREATE TABLE gold.coco_training_set AS
SELECT
    image_uri,
    caption,
    CASE WHEN (image_id % 5 = 0) THEN 'validation' ELSE 'train' END AS split_assignment
FROM silver.coco_annotations;

DROP TABLE IF EXISTS gold.coco_crowded_scenes;
CREATE TABLE gold.coco_crowded_scenes AS
SELECT
    image_id,
    image_uri,
    COUNT(*) AS total_person_detections
FROM silver.coco_annotations
WHERE category = 'person'
GROUP BY image_id, image_uri
HAVING COUNT(*) >= 2;

DROP TABLE IF EXISTS gold.visdrone_priority_inference;
CREATE TABLE gold.visdrone_priority_inference AS
SELECT
    clip_uri,
    sequence,
    fragment_id,
    start_frame,
    end_frame,
    n_objects,
    category_summary
FROM silver.visdrone_fragments
WHERE is_highly_congested = TRUE;


-- 2. Evaluation queries
SELECT 'Running evaluation queries' AS status;

SELECT 'Query A: COCO object density per image' AS query_marker;
SELECT image_uri, COUNT(*) AS object_density
FROM silver.coco_annotations
GROUP BY image_uri
ORDER BY object_density DESC
LIMIT 5;

SELECT 'Query B: VisDrone congested fragments (metadata-only push-down)' AS query_marker;
SELECT clip_uri, fragment_id, start_frame, end_frame, n_objects
FROM silver.visdrone_fragments
WHERE is_highly_congested = TRUE
ORDER BY n_objects DESC
LIMIT 5;