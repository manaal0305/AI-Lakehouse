import os
import duckdb
import datasets
from huggingface_hub import HfApi

print("Step 1: Reading the gold layer from DuckLake...")
con = duckdb.connect()
con.execute(open("sql/00_attach.sql").read())

gold_df = con.execute("SELECT * FROM gold.visdrone_priority_inference;").df()
print("  Pre-push sample:")
print(gold_df.head(3))

print("\nStep 2: Converting to a Hugging Face Dataset...")
hf_dataset = datasets.Dataset.from_pandas(gold_df)

print("\nStep 3: Pushing to the Hugging Face Hub...")
hf_token = os.getenv("HF_TOKEN")

if not hf_token:
    print("Error: HF_TOKEN is not set. Add it to .env before running this script.")
else:
    try:
        api = HfApi(token=hf_token)
        username = api.whoami()["name"]
        repo_id = f"{username}/visdrone_gold_features"
        print(f"  Target repository: {repo_id}")

        hf_dataset.push_to_hub(repo_id=repo_id, token=hf_token, private=False)

        print("\nSuccess. Dataset is live at:")
        print(f"  https://huggingface.co/datasets/{repo_id}")

    except Exception as e:
        print(f"Failed to push dataset: {e}")