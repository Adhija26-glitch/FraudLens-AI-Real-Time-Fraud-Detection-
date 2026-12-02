#!/usr/bin/env python3
"""Start FraudLens:  python run.py   (opens http://127.0.0.1:8000)"""
import os, sys, threading, time, webbrowser
from pathlib import Path
ROOT = Path(__file__).resolve().parent; sys.path.insert(0, str(ROOT))
need = [ROOT / "artifacts" / f for f in ("model.txt", "engine_snapshot.pkl.gz", "demo_events.parquet", "metrics.json")]
miss = [p.name for p in need if not p.exists()]
if miss:
    sys.exit(f"Missing artifacts {miss}. Run: python scripts/train.py --data <path to fraudlens_transactions.parquet>")
import uvicorn
from app.config import HOST, PORT
if os.getenv("FRAUDLENS_OPEN", "1") == "1":
    threading.Thread(target=lambda: (time.sleep(6), webbrowser.open(f"http://{HOST}:{PORT}")), daemon=True).start()
print(f"FraudLens starting on http://{HOST}:{PORT}  (first start takes ~10-20 s while models and state load)")
uvicorn.run("app.main:app", host=HOST, port=PORT, log_level="warning")
