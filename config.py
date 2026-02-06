"""
Configuration settings for the Knowledge Capture system.

Centralizes all configurable values so they're easy to find and change.
Uses environment variables where possible for sensitive values like API keys.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# --- API Keys ---
# The Anthropic API key is required for AI processing (segmentation, extraction, Q&A).
# Set it in a .env file or as an environment variable.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# --- File Storage ---
# Where uploaded media files are saved on disk.
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")

# Which file extensions users are allowed to upload.
ALLOWED_EXTENSIONS = {"mp4", "mp3", "wav", "m4a", "webm"}

# Which file extensions are allowed for form/document uploads (PDF only).
ALLOWED_FORM_EXTENSIONS = {"pdf"}

# Maximum upload size: 500 MB (should cover most demonstration recordings).
MAX_CONTENT_LENGTH = 500 * 1024 * 1024

# --- Database ---
# SQLite database file path. Created automatically on first run.
DATABASE_PATH = os.path.join(os.path.dirname(__file__), "knowledge.db")

# --- AI Model Settings ---
# Which Claude model to use for processing. Sonnet is a good balance of
# speed and quality for a prototype.
CLAUDE_MODEL = "claude-sonnet-4-20250514"

# Whisper model size. "base" is fast and good enough for clear speech.
# Options: tiny, base, small, medium, large
WHISPER_MODEL = "base"
