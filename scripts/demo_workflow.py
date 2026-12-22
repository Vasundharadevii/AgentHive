"""End-to-end demo through the HTTP API (backend must be running).
Usage:  python scripts/demo_workflow.py [--approve]"""

import sys
import time
from pathlib import Path

import requests

API = "http://127.0.0.1:8000/api"
TASK = ("Research the latest developments in the AI industry, analyze the uploaded dataset, identify important "
        "trends, compare the findings and prepare a professional business report.")
DATASET = Path(__file__).resolve().parents[1] / "sample_data" / "ai_industry_2020_2025.csv"


def wait(wid: str, wanted: set[str]) -> str:
    for _ in range(600):
        status = requests.get(f"{API}/workflows/{wid}", timeout=10).json()["workflow"]["status"]
        if status in wanted:
            return status
        time.sleep(1)
    raise SystemExit("timed out")


print("health:", requests.get(f"{API}/health", timeout=10).json())
with open(DATASET, "rb") as fh:
    wid = requests.post(f"{API}/workflows", data={"request": TASK},
                        files={"file": (DATASET.name, fh, "text/csv")}, timeout=60).json()["workflow_id"]
print("workflow:", wid)
print("status:", wait(wid, {"awaiting_approval", "failed"}))
for event in requests.get(f"{API}/workflows/{wid}/agents", timeout=10).json()["events"]:
    print(f"  {event['ts'][11:19]} {event['agent']:<15} {event['event_type']:<18} {event['task'] or ''}")
if "--approve" in sys.argv:
    requests.post(f"{API}/workflows/{wid}/approval", json={"decision": "approve"}, timeout=10)
    print("status:", wait(wid, {"completed", "failed"}))
    out = Path(f"agenthive_report_{wid}.pdf")
    out.write_bytes(requests.get(f"{API}/workflows/{wid}/report/download", params={"format": "pdf"}, timeout=60).content)
    print("report saved to", out.resolve())
