"""Where things live on disk. Everything stays inside the project folder."""
import os
from pathlib import Path

# Standard HTTPS downloads: the newer transfer service is blocked on some networks.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("CAPTIONER_DATA", ROOT / "data"))
MODELS_DIR = Path(os.environ.get("CAPTIONER_MODELS", ROOT / "models"))
SAMPLE_RATE = 16000
