import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

PROMPTS_DIR = BASE_DIR / "prompts"
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "output"
TEMP_DIR = BASE_DIR / "temp"
CACHE_DIR = BASE_DIR / "cache"

for directory in (PROMPTS_DIR, UPLOAD_DIR, OUTPUT_DIR, TEMP_DIR, CACHE_DIR):
    directory.mkdir(exist_ok=True)

API_KEY = os.getenv("OPENROUTER_API_KEY")
if not API_KEY:
    raise ValueError("OPENROUTER_API_KEY is missing.")

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
MODEL_NAME = os.getenv("MODEL_NAME", "qwen/qwen3-vl-235b-a22b-instruct")

CACHE_VERSION = "20"
TEMPERATURE = float(os.getenv("TEMPERATURE", 0))
# Diagram runs are voted on, so sampling them looks tempting. It was measured
# and it lost: the extra variety produced more misreadings than it filtered.
DIAGRAM_TEMPERATURE = float(os.getenv("DIAGRAM_TEMPERATURE", 0))
PREFERRED_PROVIDERS = ["Venice", "Alibaba", "Parasail", "Novita"]
DIAGRAM_REFINE_RUNS = max(1, int(os.getenv("DIAGRAM_REFINE_RUNS", 5)))
DPI = max(72, int(os.getenv("DPI", 200)))
MAX_WORKERS = max(1, int(os.getenv("MAX_WORKERS", 5)))
API_MAX_CONCURRENCY = max(1, int(os.getenv("API_MAX_CONCURRENCY", 5)))
REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", 120))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", 3))
JSON_RETRIES = int(os.getenv("JSON_RETRIES", 2))
EMPTY_PAGE_RETRIES = int(os.getenv("EMPTY_PAGE_RETRIES", 2))
MAX_CHAT_HISTORY_MESSAGES = max(
    0,
    int(os.getenv("MAX_CHAT_HISTORY_MESSAGES", 12)),
)
# Rendered pages, crops and uploads are kept this long so a recent analysis can
# still be inspected. Set to 0 to keep everything and clean up by hand.
WORKSPACE_RETENTION_DAYS = max(0, int(os.getenv("WORKSPACE_RETENTION_DAYS", 30)))
