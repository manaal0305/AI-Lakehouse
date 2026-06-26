# AI Lakehouse: DuckLake over RustFS

A versioned medallion lakehouse (raw / silver / gold) built with DuckLake
over a self-hosted RustFS S3 layer, populated with real COCO (images) and
VisDrone (video) data, with a round-trip to the Hugging Face Hub.

See `RESULTS.md` for evidence of each deliverable (real output from actual
runs, including snapshot IDs and the live Hugging Face dataset URL).

## Prerequisites

- Docker and Docker Compose
- A Hugging Face account with a write-access token (for the Week 3 push)
- ~2GB free disk space for the VisDrone dataset

## 1. Download VisDrone2019-VID-val

This dataset is not bundled in the repo (it's a 1.49GB+ third-party
research dataset, too large for GitHub and not ours to redistribute).

1. Go to the [VisDrone-Dataset GitHub](https://github.com/VisDrone/VisDrone-Dataset)
2. Find **Task 2: Object Detection in Videos**, valset download link
3. Download and unzip it
4. Place the unzipped folder at the project root, so the structure looks
   like:

   ```
   project/
     VisDrone2019-VID-val/
       annotations/
         uav0000086_00000_v.txt
         ...
       sequences/
         uav0000086_00000_v/
           0000001.jpg
           ...
   ```

## 2. Set up environment variables

Create a `.env` file at the project root:

```
HF_TOKEN=hf_your_write_access_token_here
```

Get a token at https://huggingface.co/settings/tokens (needs **write**
access for the Week 3 push). Never commit this file -- it's already in
`.gitignore`.

## 3. Start the stack

```bash
docker compose up -d
```

Verify the VisDrone mount resolved correctly:

```bash
docker compose exec lab ls /data/visdrone-raw/VisDrone2019-VID-val/sequences
```

You should see 7 `uav...` sequence folders. If this is empty, the host
path in `docker-compose.yml` doesn't match where you placed the dataset.

Create the RustFS bucket (only needed once, before the first ingestion
run -- later runs create it automatically if missing):

- Console: http://localhost:9001 (default credentials: `rustfsadmin` / `rustfsadmin`)
- Or it will be created automatically the first time `rebuild.sh` runs

## 4. Run the pipeline

```bash
docker compose exec lab bash
./rebuild.sh
```

This runs the full pipeline from an empty bucket: raw ingestion (COCO +
VisDrone) -> silver transforms and schema evolution -> gold feature
tables -> sanity checks. Takes a few minutes, most of it spent on the
COCO/VisDrone reads.

## 5. Run the version control demonstration

```bash
python3 notebooks/version_control_demo.py
```

Demonstrates: a deliberate data corruption, a snapshot comparison between
the healthy and corrupted states, a time-travel query back to the healthy
snapshot, and a rollback.

## 6. Push the gold table to Hugging Face

```bash
python3 notebooks/hf_push.py
```

Pushes `gold.visdrone_priority_inference` to a public dataset repo under
your Hugging Face account. Requires `HF_TOKEN` to be set (step 2).

## Project structure

```
docker-compose.yml      RustFS + Python lab container
rebuild.sh              full pipeline, runnable from an empty bucket
sql/
  00_attach.sql         S3 secret + DuckLake ATTACH
  10_raw.sql            raw-layer landing notes + sanity checks
                        (actual raw CREATE TABLEs run from Python --
                        see notebooks/coco_ingest.py and visdrone_ingest.py)
  20_silver.sql         raw -> silver transforms, dedup, schema evolution
  30_gold.sql           silver -> gold feature tables, evaluation queries
notebooks/
  coco_ingest.py        COCO raw ingestion (streamed from Hugging Face)
  visdrone_ingest.py     VisDrone raw ingestion (real annotations + frames)
  version_control_demo.py   snapshots, time travel, comparison, rollback
  hf_push.py             pushes the gold table back to the Hub
RESULTS.md              evidence: real output from actual runs
```

## Notes

- COCO images and VisDrone video frames are never stored inside DuckLake
  tables. Tables hold only URIs pointing at objects in RustFS, plus
  annotations/metadata, per the project's design (see `RESULTS.md` and the
  report for the reasoning).
- The VisDrone congestion threshold (`is_highly_congested` in
  `silver.visdrone_fragments`) is calibrated from the data itself (median
  `n_objects` across all fragments), not a fixed constant -- real fragment
  sizes vary too widely by sequence for a flat number to mean anything.