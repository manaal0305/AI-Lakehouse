import os
import io
import duckdb
import datasets
import boto3

print("Step 1: Loading COCO subset...")
# load_dataset(..., split="train") with no streaming downloads the entire
# train split (~19GB across ~40 shards) before any .select()/.take() runs.
# Use the smaller "val" split and stream it so only N examples are pulled.
N_IMAGES = int(os.getenv("COCO_N_IMAGES", "20"))
ds_stream = datasets.load_dataset("detection-datasets/coco", split="val", streaming=True)
ds_subset = list(ds_stream.take(N_IMAGES))
print(f"  Pulled {len(ds_subset)} images via streaming.")

# The 'objects.category' field is a numeric ClassLabel ID (e.g. 58, 62),
# not a string like "bowl". HF datasets with a ClassLabel feature carry the
# int->name mapping in the dataset's own feature metadata, so resolve it
# from there rather than hardcoding a category table that might not match
# this dataset repo's label ordering. The exact nesting of objects.category
# varies by dataset, so walk down through .feature until something with
# int2str is found.
category_names_by_id = None
try:
    node = ds_stream.features["objects"]["category"]
    while hasattr(node, "feature") and not hasattr(node, "int2str"):
        node = node.feature
    if hasattr(node, "int2str"):
        category_names_by_id = {i: node.int2str(i) for i in range(node.num_classes)}
        print(f"  Resolved {len(category_names_by_id)} category names from ClassLabel feature.")
    else:
        raise TypeError(f"no ClassLabel found, ended on {type(node)}")
except Exception as e:
    print(f"  Warning: could not resolve category names ({e}). "
          f"Falling back to raw numeric IDs -- queries filtering on category "
          f"names (e.g. category = 'person') will not match anything until "
          f"this is fixed. Inspect ds_stream.features['objects'] manually.")

print("Step 2: Connecting to RustFS...")
s3_client = boto3.client(
    's3',
    endpoint_url=os.getenv("S3_ENDPOINT", "http://rustfs:9000"),
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "rustfsadmin"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "rustfsadmin"),
    region_name="us-east-1"
)
bucket_name = "lakehouse"

try:
    s3_client.create_bucket(Bucket=bucket_name)
    print(f"  Verified/created bucket '{bucket_name}'.")
except Exception:
    pass

print("Step 3: Extracting images to RustFS and building annotation rows...")
annotations_rows = []
rows_with_real_annotations = 0
rows_fell_back_to_unknown = 0

for idx, item in enumerate(ds_subset):
    image_id = item.get('image_id', idx)
    img_obj = item['image']

    img_byte_arr = io.BytesIO()
    img_obj.save(img_byte_arr, format='JPEG')
    img_bytes = img_byte_arr.getvalue()

    s3_key = f"assets/coco/images/{image_id}.jpg"
    image_uri = f"s3://{bucket_name}/{s3_key}"

    s3_client.put_object(
        Bucket=bucket_name,
        Key=s3_key,
        Body=img_bytes,
        ContentType="image/jpeg"
    )

    # If the dataset's schema doesn't expose 'objects' the way expected,
    # every row falls into the 'unknown' branch below. Count and report
    # this so a schema mismatch is visible, not silent.
    if 'objects' in item and item['objects'] and item['objects'].get('category'):
        obj_data = item['objects']
        rows_with_real_annotations += 1
        for c_id, bbox in zip(obj_data.get('category', []), obj_data.get('bbox', [])):
            if category_names_by_id is not None and c_id in category_names_by_id:
                c_name = category_names_by_id[c_id]
            else:
                c_name = str(c_id)
            annotations_rows.append({
                "image_uri": image_uri,
                "image_id": int(image_id),
                "category": c_name,
                "bbox": str(bbox),
                "caption": f"A photo containing a {c_name}"
            })
    else:
        rows_fell_back_to_unknown += 1
        annotations_rows.append({
            "image_uri": image_uri,
            "image_id": int(image_id),
            "category": "unknown",
            "bbox": "[]",
            "caption": "A raw COCO evaluation image"
        })

print(f"  {rows_with_real_annotations} images had real annotation data, "
      f"{rows_fell_back_to_unknown} fell back to 'unknown'.")
if rows_with_real_annotations == 0:
    print("  Warning: every image fell back to 'unknown' -- the 'objects' "
          "field structure likely doesn't match what this script expects. "
          "Check ds_subset[0]['objects'] before trusting downstream results.")

print("Step 4: Staging metadata to local Parquet...")
metadata_dataset = datasets.Dataset.from_list(annotations_rows)
local_parquet_path = "/data/local/coco_raw_tmp.parquet"
metadata_dataset.to_parquet(local_parquet_path)

print("Step 5: Landing metadata in the raw layer...")
con = duckdb.connect()
con.execute(open("sql/00_attach.sql").read())
con.execute("DROP TABLE IF EXISTS raw.coco_annotations;")
con.execute(f"""
    CREATE TABLE raw.coco_annotations AS
    SELECT * FROM read_parquet('{local_parquet_path}');
""")

print("Step 6: Verifying snapshot and sample rows...")
print("\nDuckLake snapshots:")
print(con.sql("FROM ducklake_snapshots('lake')"))

print("\nSample registered rows:")
print(con.sql("SELECT image_id, image_uri, category FROM raw.coco_annotations LIMIT 5"))

print("\nCOCO raw ingestion complete.")