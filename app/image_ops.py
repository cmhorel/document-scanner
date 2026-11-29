"""Image cleanup helpers: auto-deskew, auto-orient (0/180 via OCR), and tight auto-crop."""

from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from .config import find_tesseract


def _ocr_confidence(img: Image.Image, tesseract_exe: str) -> float:
    """Return total confidence score of recognized words (higher = right-side up)."""
    thumb = img.copy()
    thumb.thumbnail((1200, 1200))
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "orient.jpg"
        thumb.save(p, format="JPEG", quality=85)
        proc = subprocess.run(
            [tesseract_exe, str(p), "stdout", "--psm", "6", "tsv"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return 0.0
        score = 0.0
        for line in proc.stdout.splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) >= 12:
                text = cols[11].strip()
                try:
                    conf = float(cols[10])
                except ValueError:
                    continue
                if conf > 40 and len(text) >= 2 and any(c.isalnum() for c in text):
                    score += conf * len(text)
        return score


def auto_straighten_and_crop(img_path: Path, force: bool = True) -> dict:
    """Detect a tilted/misoriented receipt or doc on a flatbed, straighten, orient upright, and crop.

    When force=False (automatic mode on flatbed), only crops if content is a smaller
    region (< 65% of flatbed area) or noticeably tilted (> 3 degrees).
    """
    with Image.open(img_path) as im:
        orig = im.convert("RGB")

    w, h = orig.size
    # Work on a downscaled grayscale copy for fast geometry detection
    scale = min(1.0, 900.0 / max(w, h))
    small_w, small_h = max(1, int(w * scale)), max(1, int(h * scale))
    gray = np.asarray(orig.resize((small_w, small_h), Image.Resampling.BILINEAR).convert("L"))

    # Mask out 2% outer border (scanner lid edge shadows)
    mx, my = max(2, int(small_w * 0.02)), max(2, int(small_h * 0.02))
    inner = np.zeros_like(gray, dtype=bool)
    inner[my : small_h - my, mx : small_w - mx] = True

    # Dark text/ink mask (< 185) for accurate angle via PCA
    ink_mask = inner & (gray < 185)
    # Paper/content mask (< 238) for bounding box
    content_mask = inner & (gray < 238)

    ys, xs = np.nonzero(ink_mask)
    if len(xs) < 150:
        ys, xs = np.nonzero(content_mask)
    if len(xs) < 100:
        return {"modified": False, "reason": "No clear foreground detected"}

    # Check coverage if not forced
    cy, cx = np.nonzero(content_mask)
    bbox_area = ((cx.max() - cx.min()) * (cy.max() - cy.min())) if len(cx) else 0
    coverage = bbox_area / float(small_w * small_h)

    # PCA on foreground coordinates to find principal (long) axis
    pts = np.column_stack([xs.astype(np.float64), ys.astype(np.float64)])
    mean = pts.mean(axis=0)
    centered = pts - mean
    cov = np.cov(centered, rowvar=False)
    eigvals, eigvecs = np.linalg.eigh(cov)
    # Largest eigenvalue's eigenvector = long axis (dx, dy)
    major = eigvecs[:, 1]
    dx, dy = float(major[0]), float(major[1])
    # Angle of major axis relative to vertical (0, 1)
    # In image coords (x right, y down), rotating CCW by theta maps (dx, dy) -> (dx cos t + dy sin t, -dx sin t + dy cos t)
    # We want major axis aligned with vertical (x'=0): dx cos t + dy sin t = 0 -> tan t = -dx / dy
    angle_deg = math.degrees(math.atan2(-dx, dy))
    # Normalize to [-90, 90]
    while angle_deg > 90:
        angle_deg -= 180
    while angle_deg < -90:
        angle_deg += 180

    if not force and coverage > 0.65 and abs(angle_deg) < 3.0:
        return {"modified": False, "reason": "Full-page upright scan; skipped auto-crop"}

    # Trim 2% outer border BEFORE rotating so black scanner-lid edges don't rotate into the frame
    bx, by = max(4, int(w * 0.02)), max(4, int(h * 0.02))
    trimmed = orig.crop((bx, by, w - bx, h - by))

    # Rotate full-res image around center with white background
    # PIL rotate(angle) rotates CCW by angle degrees
    rotated = trimmed.rotate(angle_deg, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(255, 255, 255))

    # Re-detect tight bounding box around ink/text on rotated image (immune to off-white lid shading)
    rw, rh = rotated.size
    rscale = min(1.0, 900.0 / max(rw, rh))
    rgray = np.asarray(
        rotated.resize((max(1, int(rw * rscale)), max(1, int(rh * rscale))), Image.Resampling.BILINEAR).convert("L")
    )
    rmask = rgray < 190
    rys, rxs = np.nonzero(rmask)
    if len(rxs) < 100:
        rmask = rgray < 225
        rys, rxs = np.nonzero(rmask)

    if len(rxs) > 50:
        # Percentiles ignore stray dust specks on the glass
        x0 = int(np.percentile(rxs, 0.2) / rscale)
        x1 = int(np.percentile(rxs, 99.8) / rscale)
        y0 = int(np.percentile(rys, 0.2) / rscale)
        y1 = int(np.percentile(rys, 99.8) / rscale)
        # Generous paper margin around text block
        pad_x = max(80, int((x1 - x0) * 0.14))
        pad_y = max(100, int((y1 - y0) * 0.10))
        x0 = max(0, x0 - pad_x)
        y0 = max(0, y0 - pad_y)
        x1 = min(rw, x1 + pad_x)
        y1 = min(rh, y1 + pad_y)
        cropped = rotated.crop((x0, y0, x1, y1))
    else:
        cropped = rotated

    # Orientation check: 0 vs 180 (and 90/270 if receipt is nearly square) using Tesseract
    flipped_deg = 0
    tess = find_tesseract()
    if tess:
        c0 = _ocr_confidence(cropped, tess)
        c180 = _ocr_confidence(cropped.rotate(180, expand=True), tess)
        best_deg, best_score = (180, c180) if c180 > c0 * 1.15 else (0, c0)
        # If nearly square, also test 90 / 270
        aspect = max(cropped.size) / max(1, min(cropped.size))
        if aspect < 1.35:
            c90 = _ocr_confidence(cropped.rotate(90, expand=True), tess)
            c270 = _ocr_confidence(cropped.rotate(270, expand=True), tess)
            if c90 > best_score * 1.15:
                best_deg, best_score = 90, c90
            if c270 > best_score * 1.15:
                best_deg, best_score = 270, c270
        if best_deg != 0:
            cropped = cropped.rotate(best_deg, expand=True)
            flipped_deg = best_deg

    cropped.save(img_path, format="JPEG", quality=84, optimize=True)
    return {
        "modified": True,
        "deskew_deg": round(angle_deg, 2),
        "orient_flip_deg": flipped_deg,
        "old_size": [w, h],
        "new_size": [cropped.width, cropped.height],
    }
