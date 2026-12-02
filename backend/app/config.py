"""Single source of configuration for PAPER2PRODUCT.

Every path, default and policy constant used by the API, services and the
vetted experiment lives here. Environment variables override the defaults so
tests and Docker can redirect storage without code changes.
"""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent

DATA_DIR = Path(os.environ.get("PAPER2PRODUCT_DATA_DIR", BACKEND_DIR / "data"))
PAPERS_DIR = DATA_DIR / "papers"
UPLOAD_DIR = PAPERS_DIR / "uploads"
DATABASE_PATH = DATA_DIR / "paper2product.sqlite3"
RUNS_DIR = Path(
    os.environ.get(
        "PAPER2PRODUCT_RUNS_DIR", BACKEND_DIR / "experiments" / "lenet_mnist" / "runs"
    )
)
STATIC_DIR = BACKEND_DIR / "app" / "static"
REQUIREMENTS_PATH = PROJECT_ROOT / "requirements.txt"

MAX_PDF_BYTES = 50 * 1024 * 1024

CORS_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "PAPER2PRODUCT_CORS_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000",
    ).split(",")
    if origin.strip()
]

# The only code the API will ever execute: this vetted module, as a subprocess.
VETTED_ENTRYPOINT = "experiments.lenet_mnist.run"

# Planned configuration for a full reproduction attempt (M1 baseline).
FULL_RUN = {
    "epochs": 5,
    "batch_size": 64,
    "learning_rate": 0.001,
    "optimizer": "Adam",
    "device": "auto",
    "max_train_samples": None,
    "max_test_samples": None,
    "seed": 42,
}
# Optional short run for a time-boxed demo. It trains on real data but uses a
# subset, so the comparator records it as a dataset setup difference.
QUICK_RUN = {
    **FULL_RUN,
    "epochs": 1,
    "max_train_samples": 6000,
    "max_test_samples": 2000,
}
RUN_TIMEOUT_SECONDS = 3 * 60 * 60

# Comparison policy (M6). Rates are fractions; gaps are absolute error-rate gaps.
REPRODUCED_MAX_GAP = 0.005  # 0.5 percentage points
PARTIAL_MAX_GAP = 0.02  # 2 percentage points
SCORE_WEIGHTS = {"metric": 0.60, "setup": 0.25, "evidence": 0.15}
# Evidence-quality score buckets used to label the confidence of a verdict.
CONFIDENCE_BUCKETS = (("high", 0.80), ("medium", 0.50))

# Extraction confidence recorded for each extraction mode (M4).
RULE_BASED_CONFIDENCE = 0.35
LLM_CONFIDENCE = 0.75
