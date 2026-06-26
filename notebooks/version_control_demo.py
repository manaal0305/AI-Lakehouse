import duckdb

print("Step 1: Identifying the current stable snapshot...")
con = duckdb.connect()
con.execute(open("sql/00_attach.sql").read())

snapshots_df = con.execute("FROM ducklake_snapshots('lake') ORDER BY snapshot_id DESC;").df()
current_snapshot_id = int(snapshots_df.iloc[0]['snapshot_id'])
print(f"  Current healthy snapshot ID: {current_snapshot_id}")

print("\nStep 2: Simulating a broken transform...")
con.execute("UPDATE silver.visdrone_fragments SET n_objects = -999;")

corrupted_sample = con.execute("SELECT fragment_id, n_objects FROM silver.visdrone_fragments LIMIT 3").df()
print("  Corrupted sample:")
print(corrupted_sample)

# Capture the snapshot ID created by this corrupting UPDATE -- this is the
# "bad" snapshot compared against the "good" one below. Without this, only
# one historical state would be visible, not an actual snapshot comparison.
snapshots_after_corruption = con.execute(
    "FROM ducklake_snapshots('lake') ORDER BY snapshot_id DESC;"
).df()
corrupted_snapshot_id = int(snapshots_after_corruption.iloc[0]['snapshot_id'])
print(f"  Corrupted snapshot ID: {corrupted_snapshot_id}")

print("\nStep 2b: Comparing the good snapshot against the corrupted snapshot...")
comparison_query = f"""
    SELECT
        good.fragment_id,
        good.n_objects AS n_objects_at_good_snapshot,
        bad.n_objects  AS n_objects_at_corrupted_snapshot
    FROM (SELECT * FROM silver.visdrone_fragments AT (VERSION => {current_snapshot_id})) AS good
    JOIN (SELECT * FROM silver.visdrone_fragments AT (VERSION => {corrupted_snapshot_id})) AS bad
        ON good.fragment_id = bad.fragment_id
       AND good.sequence = bad.sequence
    LIMIT 5;
"""
comparison_df = con.execute(comparison_query).df()
print(f"  Snapshot {current_snapshot_id} (good) vs snapshot {corrupted_snapshot_id} (corrupted):")
print(comparison_df)

print("\nStep 3: Time travel query...")
time_travel_query = f"""
    SELECT fragment_id, n_objects
    FROM silver.visdrone_fragments AT (VERSION => {current_snapshot_id})
    LIMIT 3;
"""
restored_view_sample = con.execute(time_travel_query).df()
print(f"  View at snapshot {current_snapshot_id}:")
print(restored_view_sample)

print("\nStep 4: Rolling back to the known-good snapshot...")
con.execute(f"""
    CREATE OR REPLACE TABLE silver.visdrone_fragments AS
    SELECT * FROM silver.visdrone_fragments AT (VERSION => {current_snapshot_id});
""")

final_verification = con.execute("SELECT fragment_id, n_objects FROM silver.visdrone_fragments LIMIT 3").df()
print("  Table state after rollback:")
print(final_verification)

print("\nVersion control demonstration complete.")