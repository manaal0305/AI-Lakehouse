"""
VisDrone-VID raw ingestion: real sequences, real annotations, real fragment
stats.

Source: VisDrone2019-VID-val (official VisDrone-Dataset Task 2 valset)
Expected on-disk layout (downloaded manually from
https://github.com/VisDrone/VisDrone-Dataset, Task 2 valset):

    VisDrone2019-VID-val/
        annotations/
            uav0000086_00000_v.txt
            ...
        sequences/
            uav0000086_00000_v/
                0000001.jpg
                ...

Annotation format (no header), one row per detection:
    frame_index, target_id, bbox_left, bbox_top, bbox_width, bbox_height,
    score, object_category, truncation, occlusion

object_category mapping:
    0 = ignored regions (not a real object -- excluded from all stats)
    1 = pedestrian        2 = people           3 = bicycle
    4 = car               5 = van              6 = truck
    7 = tricycle          8 = awning-tricycle  9 = bus
    10 = motor

This script:
  1. Reads each sequence's annotation file.
  2. Drops category 0 (ignored regions) before computing any statistics.
  3. Splits each sequence into fixed-size frame fragments (default 300).
  4. Zips the real JPG frames belonging to each fragment and uploads the
     zip as a single object to RustFS.
  5. Computes n_objects per fragment as a count of real detection rows
     whose frame_index falls in that fragment's range.
  6. Writes the fragment index to Parquet, then lands it in the raw layer.
"""

import os
import io
import zipfile
import duckdb
import pandas as pd
import boto3

VISDRONE_ROOT = os.getenv("VISDRONE_ROOT", "/data/visdrone-raw/VisDrone2019-VID-val")
SEQUENCES_DIR = os.path.join(VISDRONE_ROOT, "sequences")
ANNOTATIONS_DIR = os.path.join(VISDRONE_ROOT, "annotations")

FRAGMENT_SIZE = int(os.getenv("VISDRONE_FRAGMENT_SIZE", "300"))
ASSUMED_FPS = 30.0

BUCKET_NAME = "lakehouse"

ANNOTATION_COLUMNS = [
    "frame_index", "target_id", "bbox_left", "bbox_top",
    "bbox_width", "bbox_height", "score", "object_category",
    "truncation", "occlusion",
]

CATEGORY_NAMES = {
    0: "ignored_region", 1: "pedestrian", 2: "people", 3: "bicycle",
    4: "car", 5: "van", 6: "truck", 7: "tricycle",
    8: "awning_tricycle", 9: "bus", 10: "motor",
}

print("Step 1: Discovering VisDrone-VID sequences...")
if not os.path.isdir(SEQUENCES_DIR):
    raise FileNotFoundError(
        f"Expected VisDrone sequences at {SEQUENCES_DIR}. "
        f"Mount the unzipped VisDrone2019-VID-val folder into the container "
        f"(see docker-compose.yml volumes) and/or set VISDRONE_ROOT."
    )

sequences = sorted(
    d for d in os.listdir(SEQUENCES_DIR)
    if os.path.isdir(os.path.join(SEQUENCES_DIR, d))
)
print(f"  Found {len(sequences)} sequences: {sequences}")

print("Step 2: Connecting to RustFS...")
s3_client = boto3.client(
    "s3",
    endpoint_url=os.getenv("S3_ENDPOINT", "http://rustfs:9000"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "rustfsadmin"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "rustfsadmin"),
    region_name="us-east-1",
)

existing_buckets = [b["Name"] for b in s3_client.list_buckets().get("Buckets", [])]
if BUCKET_NAME not in existing_buckets:
    s3_client.create_bucket(Bucket=BUCKET_NAME)
print(f"  Verified/created bucket '{BUCKET_NAME}'.")

print("Step 3: Parsing annotations and building fragments...")
fragment_rows = []

for seq in sequences:
    seq_frame_dir = os.path.join(SEQUENCES_DIR, seq)
    ann_path = os.path.join(ANNOTATIONS_DIR, f"{seq}.txt")

    if not os.path.isfile(ann_path):
        print(f"  No annotation file for {seq}, skipping.")
        continue

    frame_files = sorted(
        f for f in os.listdir(seq_frame_dir) if f.lower().endswith(".jpg")
    )
    n_frames = len(frame_files)
    if n_frames == 0:
        print(f"  No frames found for {seq}, skipping.")
        continue

    ann = pd.read_csv(ann_path, header=None, names=ANNOTATION_COLUMNS)
    real_detections = ann[ann["object_category"] != 0]

    print(f"  {seq}: {n_frames} frames, {len(ann)} raw rows, "
          f"{len(real_detections)} real detections after dropping ignored regions")

    n_fragments = (n_frames + FRAGMENT_SIZE - 1) // FRAGMENT_SIZE

    for frag_id in range(1, n_fragments + 1):
        start_frame = (frag_id - 1) * FRAGMENT_SIZE + 1
        end_frame = min(frag_id * FRAGMENT_SIZE, n_frames)

        frag_detections = real_detections[
            (real_detections["frame_index"] >= start_frame)
            & (real_detections["frame_index"] <= end_frame)
        ]
        n_objects = int(len(frag_detections))

        category_counts = frag_detections["object_category"].value_counts().to_dict()
        top_categories = sorted(category_counts.items(), key=lambda kv: kv[1], reverse=True)
        category_summary = ", ".join(
            f"{CATEGORY_NAMES.get(cat, cat)}:{cnt}" for cat, cnt in top_categories
        )

        start_time = (start_frame - 1) / ASSUMED_FPS
        end_time = end_frame / ASSUMED_FPS

        # Zip the real frame files belonging to this fragment.
        zip_buffer = io.BytesIO()
        frag_frame_files = frame_files[start_frame - 1:end_frame]
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in frag_frame_files:
                zf.write(os.path.join(seq_frame_dir, fname), arcname=fname)
        zip_bytes = zip_buffer.getvalue()

        s3_key = f"assets/visdrone/clips/{seq}/fragment_{frag_id:03d}.zip"
        clip_uri = f"s3://{BUCKET_NAME}/{s3_key}"

        s3_client.put_object(
            Bucket=BUCKET_NAME,
            Key=s3_key,
            Body=zip_bytes,
            ContentType="application/zip",
        )

        fragment_rows.append({
            "clip_uri": clip_uri,
            "sequence": seq,
            "fragment_id": int(frag_id),
            "start_frame": int(start_frame),
            "end_frame": int(end_frame),
            "start_time": float(start_time),
            "end_time": float(end_time),
            "n_objects": n_objects,
            "category_summary": category_summary,
        })

print(f"  Built {len(fragment_rows)} fragments across {len(sequences)} sequences.")

print("Step 4: Staging fragment index to local Parquet...")
fragments_df = pd.DataFrame(fragment_rows)
local_parquet_path = "/data/local/visdrone_raw_tmp.parquet"
fragments_df.to_parquet(local_parquet_path, index=False)

print("Step 5: Landing fragment index in the raw layer...")
con = duckdb.connect()
con.execute(open("sql/00_attach.sql").read())
con.execute("DROP TABLE IF EXISTS raw.visdrone_fragments;")
con.execute(f"""
    CREATE TABLE raw.visdrone_fragments AS
    SELECT * FROM read_parquet('{local_parquet_path}');
""")

print("Step 6: Verifying snapshot and sample rows...")
print("\nDuckLake snapshots:")
print(con.sql("FROM ducklake_snapshots('lake')"))

print("\nFragment index (top 10 by n_objects):")
print(con.sql("""
    SELECT sequence, fragment_id, start_frame, end_frame, n_objects, category_summary
    FROM raw.visdrone_fragments
    ORDER BY n_objects DESC
    LIMIT 10
"""))

print("\nVisDrone raw ingestion complete.")