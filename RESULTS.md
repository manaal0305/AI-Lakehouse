# Results & Evidence

Real output from actual runs of this project, so the main deliverables are
visible without re-running the whole pipeline (which needs the VisDrone
dataset downloaded manually first — see README.md).

## 1. Raw layer (Week 1)

**COCO** — 20 images streamed from `detection-datasets/coco` (val split).
Categories resolved to real names from the dataset's ClassLabel feature,
not left as numeric IDs:

```
   image_id   image_uri                                    category
   139        s3://lakehouse/assets/coco/images/139.jpg     potted plant
   139        s3://lakehouse/assets/coco/images/139.jpg     tv
   139        s3://lakehouse/assets/coco/images/139.jpg     chair
```

**VisDrone** — all 7 sequences from VisDrone2019-VID-val, real per-frame
annotations parsed and aggregated per fragment. Category 0 ("ignored
regions") is dropped before any counts are computed:

```
sequence              frames   raw_annotation_rows   real_detections
uav0000086_00000_v    464      23877                  23097
uav0000117_02622_v    349      18463                  17279
uav0000137_00458_v    233      24361                  24088
uav0000182_00000_v    363      18441                  17672
uav0000268_05773_v    978      13578                  13578
uav0000305_00000_v    184      6391                   6391
uav0000339_00001_v    275      13016                  12028
```

13 fragments built across the 7 sequences, with `n_objects` counts that
actually vary instead of sitting at one placeholder value:

```
sequence              fragment_id   n_objects   category_summary
uav0000137_00458_v    1             24088       car:6574, people:5507, ...
uav0000182_00000_v    1             14603       motor:4944, car:4902, ...
uav0000086_00000_v    1             13412       pedestrian:8510, ...
uav0000268_05773_v    3             4142        car:2688, van:397, ...
```

## 2. Version control (Week 2)

**Schema evolution** — `silver.visdrone_fragments` got a new column,
`is_highly_congested`, set as `n_objects >= MEDIAN(n_objects)` across all
13 fragments. Median came out to 6391, splitting the table 7/6:

```
   is_highly_congested   count   min(n_objects)   max(n_objects)
   True                  7       6391             24088
   False                 6       1175             4809
```

**Snapshots, time travel, comparison, rollback** — run end to end with
`notebooks/version_control_demo.py`:

- Snapshot 114: healthy state, real `n_objects` values intact
- Snapshot 115: corrupted state, `UPDATE silver.visdrone_fragments SET n_objects = -999`
- Snapshot 116: rollback, `CREATE OR REPLACE TABLE ... AT (VERSION => 114)`

Comparison query, same fragment rows at both snapshots:

```
   fragment_id   n_objects_at_good_snapshot   n_objects_at_corrupted_snapshot
   1             13412                        -999
   2             9685                         -999
   1             12836                        -999
   2             4443                         -999
   1             24088                        -999
```

Time travel back to snapshot 114 returns the real values, even though the
table's current state at that point was -999 across the board:

```
   fragment_id   n_objects
   1             13412
   2             9685
   1             12836
```

After rollback, the table's `n_objects` values match the pre-corruption
state exactly. All three snapshots (114, 115, 116) stay visible in
`ducklake_snapshots('lake')` — rolling back doesn't erase the corrupted
snapshot, it just adds a new one on top of it.

## 3. Fragment and metadata queries (Week 2)

**VisDrone fragment push-down** — pulls only the congested fragments by
metadata, no video bytes ever touched:

```sql
SELECT clip_uri, fragment_id, start_frame, end_frame, n_objects
FROM silver.visdrone_fragments
WHERE is_highly_congested = TRUE
ORDER BY n_objects DESC
LIMIT 5;
```

**COCO crowded scenes** — real person-detection counts per image:

```sql
SELECT image_id, image_uri, COUNT(*) AS total_person_detections
FROM silver.coco_annotations
WHERE category = 'person'
GROUP BY image_id, image_uri
HAVING COUNT(*) >= 2;
```

## 4. Hugging Face round-trip (Week 3)

`gold.visdrone_priority_inference` (the 7 congested fragments) pushed
live to the Hub:

**https://huggingface.co/datasets/ManaalMud/visdrone_gold_features**

## 5. Reproducibility

`./rebuild.sh` runs the full pipeline end to end — ingestion, silver,
gold, sanity checks — and snapshot IDs keep climbing across runs, since
every script run adds new snapshots on top of whatever was already
there. Latest rebuild landed in the 99-114 range; the version-control
demo above picked up right where that left off (114-116).
