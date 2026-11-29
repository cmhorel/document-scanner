"""Configuration and taxonomy loader for Document Scanner."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
INBOX_DIR = BASE_DIR / "inbox"
STATE_DIR = BASE_DIR / "state"
STATIC_DIR = BASE_DIR / "static"

TAXONOMY_PATH = CONFIG_DIR / "taxonomy.json"
PROPOSALS_PATH = STATE_DIR / "proposals.json"
ARCHIVE_LOG_PATH = STATE_DIR / "archive_log.json"

DEFAULT_ONEDRIVE_ROOT = Path(r"c:\Users\charl\OneDrive\Scanned Docs")

# Scanning & compression defaults (tuned for crisp text + small file sizes)
DEFAULT_DPI = 200
DEFAULT_JPEG_QUALITY = 78
DEFAULT_SCANNER_HINT = "XP-7100"
BLANK_PAGE_STD_THRESHOLD = 6.5  # Lower = stricter blank detection (grayscale std dev)
BLANK_PAGE_DARK_PIXEL_RATIO = 0.0025  # < 0.25% dark pixels -> blank page

# Ensure runtime directories exist
INBOX_DIR.mkdir(parents=True, exist_ok=True)
STATE_DIR.mkdir(parents=True, exist_ok=True)


def find_tesseract() -> str | None:
    """Locate tesseract.exe if installed."""
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path.home() / r"AppData\Local\Programs\Tesseract-OCR\tesseract.exe",
    ):
        if candidate.exists():
            return str(candidate)
    return None


def load_taxonomy() -> dict:
    """Load taxonomy.json and refresh live folders from OneDrive if available."""
    data = {
        "onedrive_root": str(DEFAULT_ONEDRIVE_ROOT),
        "naming_convention": "YYYY-MM-DD_VendorOrEntity_ShortDescription.pdf",
        "jurisdiction": "Canada/Alberta",
        "categories": [],
    }
    if TAXONOMY_PATH.exists():
        try:
            data.update(json.loads(TAXONOMY_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass

    root = Path(data["onedrive_root"])
    if root.exists():
        live_folders: list[str] = []
        for p in sorted(root.iterdir()):
            if not p.is_dir() or p.name.startswith("_"):
                continue
            live_folders.append(p.name)
            for c in sorted(p.iterdir()):
                if c.is_dir():
                    live_folders.append(f"{p.name}/{c.name}")
        if live_folders:
            data["categories"] = live_folders
    return data


def get_onedrive_root() -> Path:
    return Path(load_taxonomy()["onedrive_root"])
