"""Settings from environment variables. See .env.example."""

import json
import os
import pathlib


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


ROOT = pathlib.Path(__file__).parent
PUBLIC_URL = env("PUBLIC_URL", "http://localhost:8000").rstrip("/")  # may end with a folder, for example https://example.com/office
PORT = int(env("PORT", "8000"))
COMPANY = env("COMPANY", "Cobblewick Interiors")
CURRENCY = env("CURRENCY", "USD")  # used when a document shows no currency
DATABASE_URL = env("DATABASE_URL")

# Reading
MODEL = env("MODEL", "claude-haiku-5-5")
EFFORT = env("EFFORT", "low")
PRICE = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2, 10), "claude-opus-5-5": (4, 20)}  # dollars per million tokens, December 2026
DAILY_BUDGET_USD = float(env("DAILY_BUDGET_USD", "2"))
WORKERS = int(env("WORKERS", "2"))
REVIEW_ALL = env("REVIEW_ALL") == "1"  # 1: a person looks at every document, also when all checks pass
MAX_MB = int(env("MAX_MB", "15"))
MAX_PAGES = int(env("MAX_PAGES", "20"))
CV_KEEP_DAYS = int(env("CV_KEEP_DAYS", "180"))

# Where documents come from. Empty means: not connected.
IMAP_HOST = env("IMAP_HOST")
IMAP_PORT = int(env("IMAP_PORT", "993"))
IMAP_USER = env("IMAP_USER")
IMAP_PASSWORD = env("IMAP_PASSWORD")
IMAP_FOLDER = env("IMAP_FOLDER", "INBOX")
IMAP_PLAIN = env("IMAP_PLAIN") == "1"  # only for tests
GOOGLE_KEY_FILE = env("GOOGLE_KEY_FILE")
DRIVE_FOLDER_ID = env("DRIVE_FOLDER_ID")
GOOGLE_API = env("GOOGLE_API", "https://www.googleapis.com")
CHECK_MINUTES = float(env("CHECK_MINUTES", "5"))

# Where results go
SHEET_ID = env("SHEET_ID")
SHEETS_API = env("SHEETS_API", "https://sheets.googleapis.com")
TELEGRAM_TOKEN = env("TELEGRAM_TOKEN")
TELEGRAM_CHAT = env("TELEGRAM_CHAT")
TELEGRAM_API = env("TELEGRAM_API", "https://api.telegram.org")

# Public demo: every visitor gets a private office that is deleted after a few hours
DEMO = env("DEMO") == "1"
DEMO_READS_PER_HOUR = int(env("DEMO_READS_PER_HOUR", "6"))
DEMO_HOURS = int(env("DEMO_HOURS", "3"))

# Spending categories: the account of each one in QuickBooks, and what belongs to it
CATEGORIES: dict[str, dict[str, str]] = json.loads(pathlib.Path(env("CATEGORIES_FILE", str(ROOT / "categories.json"))).read_text(encoding="utf-8"))
