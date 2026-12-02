"""Central configuration. Everything runs locally; Kafka / Ollama are optional."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"
WEB = ROOT / "web"
DB_PATH = Path(os.getenv("FRAUDLENS_DB", ROOT / "fraudlens.db"))

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "")          # e.g. localhost:9092 (optional)
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")  # optional local LLaMA 3
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))

# Cost model used to pick thresholds (INR). Editable in the UI.
COST = dict(fn_handling=200.0, fp_block=1000.0, step_up=15.0, step_up_catch=0.70, step_up_abandon=0.05,
            step_up_abandon_value=500.0, block_handling=25.0)
STEP_UP_FRAUD_STOP = 0.70      # simulated: share of fraud that fails/abandons a step-up challenge
STEP_UP_GENUINE_PASS = 0.97    # simulated: share of genuine customers who pass the challenge
MODEL_VERSION = "fraudlens-lgbm-v1"
