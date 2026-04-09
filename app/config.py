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

# Defaults
DEFAULT_USER = "user_001"
DEFAULT_LANGUAGE = "zh-Hans"
