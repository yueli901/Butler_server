"""Configuration for the Butler agent workflow server."""

import os
from pathlib import Path

# Paths (relative to main_server/)
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROMPTS_DIR = BASE_DIR / "prompts"
REQUESTS_DIR = BASE_DIR / "runtime" / "requests"

# LLM config
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("BUTLER_MODEL", "gpt-4.1")
OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"

# Docker sandbox
DOCKER_IMAGE = "inventory-sandbox"

# Loop limits
MAX_RETRIES_PER_STEP = 2
MAX_LOOP_ITERATIONS = 20

# Email (for verification codes and password reset)
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "") or os.environ.get("SMTP_USER", "butler@example.com")

# Defaults
DEFAULT_USER = "user_001"
DEFAULT_LANGUAGE = "zh-Hans"
