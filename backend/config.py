# ══════════════════════════════════════════════════════════════════════════════
# FILE: backend/config.py
# PURPOSE: Central environment variables, logging setup, and CORS configuration.
# ══════════════════════════════════════════════════════════════════════════════

import os
import logging
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

_SECURE_COOKIES: bool = os.environ.get("SECURE_COOKIES", "true").lower() != "false"

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("vitalsync")

# CORS Origin Configuration
_ALWAYS_ALLOWED: list[str] = [
    "https://sleep-monitoring-frontend.vercel.app",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:8002",
]

_env_origins_raw = os.environ.get("CORS_ORIGINS", "")
_env_origins: list[str] = [
    o.strip() for o in _env_origins_raw.split(",") if o.strip()
] if _env_origins_raw.strip() else []

_allowed_origins: list[str] = list({
    o for o in (_ALWAYS_ALLOWED + _env_origins)
    if o and o != "*"
})
