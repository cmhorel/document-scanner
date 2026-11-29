"""Compressed searchable PDF builder (with optional Tesseract OCR) and OneDrive filer."""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image, ImageChops

from .config import (
    ARCHIVE_LOG_PATH,
    DEFAULT_JPEG_QUALITY,
    INBOX_DIR,
    STATE_DIR,
    find_tesseract,
    get_onedrive_root,
)

ARCHIVED_PAGES_DIR = STATE_DIR / "archived_pages"
ARCHIVED_PAGES_DIR.mkdir(parents=True, exist_ok=True)


def sanitize_filename(name: str) -> str:
    """Clean a proposed filename into a safe Windows .pdf filename."""
    name = name.strip().replace("\\", "_").replace("/", "_")
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", "_", name).strip("._")
    if not name:
        name = f"{datetime.now().strftime('%Y-%m-%d')}_Scanned_Document"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def sanitize_folder(folder: str) -> str:
    """Clean a relative destination folder path (prevents path traversal)."""
    parts = [p.strip() for p in folder.replace("\\", "/").split("/") if p.strip() and p.strip() not in (".", "..")]
    cleaned = [re.sub(r'[<>:"|?*\x00-\x1f]', "", p) for p in parts]
    return "/".join(c for c in cleaned if c)


def _is_effectively_grayscale(img: Image.Image) -> bool:
    """Return True if an RGB image has negligible color saturation (saves ~40% size)."""
    if img.mode == "L":
        return True
    thumb = img.convert("RGB")
    thumb.thumbnail((150, 150))
    r, g, b = thumb.split()
    diff_rg = ImageChops.difference(r, g)
    diff_rb = ImageChops.difference(r, b)
    max_diff = max(diff_rg.getextrema()[1], diff_rb.getextrema()[1])
    if max_diff < 18:
        return True
    # Check mean color difference
    hist_rg = diff_rg.histogram()
    hist_rb = diff_rb.histogram()
    total = sum(hist_rg) or 1
    mean_rg = sum(i * c for i, c in enumerate(hist_rg)) / total
    mean_rb = sum(i * c for i, c in enumerate(hist_rb)) / total
    return mean_rg < 3.5 and mean_rb < 3.5


def _prepare_page_jpeg(
    img_path: Path,
    rotation: int = 0,
    quality: int = DEFAULT_JPEG_QUALITY,
    max_dim: int = 2200,
) -> tuple[bytes, int, int]:
    """Rotate, auto-grayscale, resize if huge, and JPEG-compress a page."""
    with Image.open(img_path) as im:
        img = im.copy()
    if rotation % 360 != 0:
        # PIL rotates counter-clockwise; UI rotation is clockwise
        img = img.rotate(-(rotation % 360), expand=True)
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    if _is_effectively_grayscale(img):
        img = img.convert("L")
    elif img.mode != "RGB":
        img = img.convert("RGB")

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=False)
    return buf.getvalue(), img.width, img.height


def _ocr_jpeg_to_pdf_bytes(jpeg_bytes: bytes, tesseract_exe: str) -> bytes | None:
    """Use Tesseract CLI to wrap a JPEG directly in a searchable PDF (zero image re-encoding)."""
    with tempfile.TemporaryDirectory() as td:
        in_jpg = Path(td) / "page.jpg"
        out_base = Path(td) / "page_out"
        in_jpg.write_bytes(jpeg_bytes)
        proc = subprocess.run(
            [tesseract_exe, str(in_jpg), str(out_base), "pdf", "--dpi", "200"],
            capture_output=True,
            timeout=30,
        )
        out_pdf = out_base.with_suffix(".pdf")
        if proc.returncode == 0 and out_pdf.exists():
            return out_pdf.read_bytes()
    return None


def build_pdf(
    pages: list[dict[str, Any]],
    output_path: Path,
    enable_ocr: bool = True,
    quality: int = DEFAULT_JPEG_QUALITY,
) -> dict[str, Any]:
    """Build a compressed (and optionally OCR-searchable) PDF from staged pages."""
    tesseract_exe = find_tesseract() if enable_ocr else None
    ocr_used = False

    out_doc = fitz.open()
    for p in pages:
        img_path = INBOX_DIR / p["batch_id"] / p["filename"]
        if not img_path.exists():
            raise FileNotFoundError(f"Staged page missing: {img_path}")
        rotation = int(p.get("rotation", 0))
        jpeg_bytes, w, h = _prepare_page_jpeg(img_path, rotation=rotation, quality=quality)

        ocr_pdf_bytes = _ocr_jpeg_to_pdf_bytes(jpeg_bytes, tesseract_exe) if tesseract_exe else None
        if ocr_pdf_bytes:
            ocr_used = True
            page_doc = fitz.open(stream=ocr_pdf_bytes, filetype="pdf")
            out_doc.insert_pdf(page_doc)
            page_doc.close()
        else:
            # 200 DPI -> points (72 pt/in)
            pt_w = w * 72.0 / 200.0
            pt_h = h * 72.0 / 200.0
            page = out_doc.new_page(width=pt_w, height=pt_h)
            page.insert_image(fitz.Rect(0, 0, pt_w, pt_h), stream=jpeg_bytes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    out_doc.save(str(output_path), garbage=4, deflate=True)
    page_count = len(out_doc)
    out_doc.close()

    size_bytes = output_path.stat().st_size
    return {
        "path": str(output_path),
        "pages": page_count,
        "size_bytes": size_bytes,
        "size_kb": round(size_bytes / 1024, 1),
        "ocr_applied": ocr_used,
    }


def load_archive_log() -> list[dict[str, Any]]:
    if not ARCHIVE_LOG_PATH.exists():
        return []
    try:
        return json.loads(ARCHIVE_LOG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_archive_log(entries: list[dict[str, Any]]) -> None:
    ARCHIVE_LOG_PATH.write_text(json.dumps(entries, indent=2), encoding="utf-8")


def file_proposal(proposal: dict[str, Any], enable_ocr: bool = True) -> dict[str, Any]:
    """Build PDF, save into OneDrive, archive staged pages for undo, and log."""
    onedrive_root = get_onedrive_root()
    folder_rel = sanitize_folder(proposal.get("folder", ""))
    filename = sanitize_filename(proposal.get("filename", "Scanned_Document.pdf"))

    dest_dir = onedrive_root / folder_rel if folder_rel else onedrive_root
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / filename
    if dest_path.exists():
        stem = dest_path.stem
        idx = 2
        while dest_path.exists():
            dest_path = dest_dir / f"{stem}_{idx}.pdf"
            idx += 1

    pdf_info = build_pdf(proposal["pages"], dest_path, enable_ocr=enable_ocr)

    # Move staged page files into archived_pages/<id> so Undo is lossless
    archive_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{proposal['id']}"
    backup_dir = ARCHIVED_PAGES_DIR / archive_id
    backup_dir.mkdir(parents=True, exist_ok=True)

    backed_up_pages: list[dict[str, Any]] = []
    touched_batches: set[Path] = set()
    for p in proposal["pages"]:
        src = INBOX_DIR / p["batch_id"] / p["filename"]
        touched_batches.add(INBOX_DIR / p["batch_id"])
        if src.exists():
            dst = backup_dir / f"{p['batch_id']}__{p['filename']}"
            shutil.move(str(src), str(dst))
            backed_up_pages.append({**p, "backup_path": str(dst)})

    # Clean up batch dirs if no .jpg pages remain
    for bdir in touched_batches:
        if bdir.exists() and not any(bdir.glob("*.jpg")):
            meta = bdir / "batch_meta.json"
            if meta.exists():
                shutil.move(str(meta), str(backup_dir / f"{bdir.name}__batch_meta.json"))
            try:
                bdir.rmdir()
            except OSError:
                pass

    entry = {
        "archive_id": archive_id,
        "filed_at": datetime.now().isoformat(timespec="seconds"),
        "proposal": proposal,
        "backed_up_pages": backed_up_pages,
        "pdf": pdf_info,
        "folder": folder_rel,
        "filename": dest_path.name,
        "undone": False,
    }
    log = load_archive_log()
    log.insert(0, entry)
    save_archive_log(log)
    return entry


def undo_filing(archive_id: str) -> dict[str, Any]:
    """Undo a previously filed document: remove PDF from OneDrive and restore staged pages."""
    log = load_archive_log()
    entry = next((e for e in log if e["archive_id"] == archive_id and not e.get("undone")), None)
    if not entry:
        raise ValueError("Archive entry not found or already undone.")

    pdf_path = Path(entry["pdf"]["path"])
    if pdf_path.exists():
        pdf_path.unlink()

    for p in entry["backed_up_pages"]:
        backup = Path(p["backup_path"])
        restore_dir = INBOX_DIR / p["batch_id"]
        restore_dir.mkdir(parents=True, exist_ok=True)
        if backup.exists():
            shutil.move(str(backup), str(restore_dir / p["filename"]))

    entry["undone"] = True
    entry["undone_at"] = datetime.now().isoformat(timespec="seconds")
    save_archive_log(log)
    return entry
