"""Step 0: download the Parquet files from Hugging Face (run once).

The token is read from the HF_TOKEN environment variable
(PowerShell: setx HF_TOKEN "your_token", then reopen the terminal).
"""

import os
import time

os.environ["HF_HUB_DISABLE_XET"] = "1"        # plain HTTP, more robust to interruptions
os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = "60"

from huggingface_hub import hf_hub_download

from config import RAW_DIR, PARQUET_FILES

for name in PARQUET_FILES:
    filename = f"{name}.parquet"
    for attempt in range(1, 21):
        try:
            print(f"{filename}: attempt {attempt}", flush=True)
            hf_hub_download(repo_id="SII-WANGZJ/Polymarket_data", filename=filename,
                            repo_type="dataset", local_dir=str(RAW_DIR),
                            token=os.environ.get("HF_TOKEN"))
            print(f"{filename} downloaded", flush=True)
            break
        except Exception as e:
            print("Error:", e, flush=True)
            time.sleep(30)
