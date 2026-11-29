"""Windows WIA scanner interface, blank-page detector, and inbox batch creator."""

from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, ImageStat

from .config import (
    BLANK_PAGE_DARK_PIXEL_RATIO,
    BLANK_PAGE_STD_THRESHOLD,
    DEFAULT_DPI,
    DEFAULT_JPEG_QUALITY,
    DEFAULT_SCANNER_HINT,
    INBOX_DIR,
)

# WIA constants
WIA_FORMAT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"
WIA_FORMAT_JPEG = "{B96B3CAE-0728-11D3-9D7B-0000F81EF32E}"
WIA_FORMAT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"

WIA_DPS_DOCUMENT_HANDLING_SELECT = 3088
WIA_DPS_PAGES = 3096
WIA_IPS_CUR_INTENT = 6146
WIA_IPS_XRES = 6147
WIA_IPS_YRES = 6148

FEEDER = 1
FLATBED = 2
DUPLEX = 4

INTENT_COLOR = 1
INTENT_GRAYSCALE = 2

# Common WIA "no more paper / end of feeder" COM HRESULTs
WIA_PAPER_EMPTY_CODES = {
    -2145320957,  # 0x80210003 WIA_ERROR_PAPER_EMPTY
    -2145320954,  # 0x80210006 WIA_ERROR_BUSY / end
    -2145320953,  # 0x80210007 WIA_ERROR_WARMING_UP
    -2145320947,  # 0x8021000D WIA_ERROR_NO_MORE_ITEMS
}


def is_blank_page(img: Image.Image) -> tuple[bool, dict[str, float]]:
    """Detect blank pages while ignoring scanner border shadows (5% margin crop)."""
    gray = img.convert("L")
    w, h = gray.size
    mx, my = int(w * 0.05), int(h * 0.05)
    cropped = gray.crop((mx, my, max(mx + 1, w - mx), max(my + 1, h - my)))
    # Downscale for speed
    cropped.thumbnail((400, 600))
    stat = ImageStat.Stat(cropped)
    stddev = float(stat.stddev[0])
    hist = cropped.histogram()
    total = sum(hist) or 1
    dark_pixels = sum(hist[:200])
    dark_ratio = dark_pixels / total
    blank = stddev < BLANK_PAGE_STD_THRESHOLD and dark_ratio < BLANK_PAGE_DARK_PIXEL_RATIO
    return blank, {"stddev": round(stddev, 2), "dark_ratio": round(dark_ratio, 5)}


def _set_prop(prop_collection: Any, prop_id: int, value: Any) -> bool:
    """Safely set a WIA property by ID if present."""
    try:
        for p in prop_collection:
            if p.PropertyID == prop_id:
                p.Value = value
                return True
    except Exception:
        pass
    return False


def list_scanners() -> list[dict[str, Any]]:
    """List available Windows WIA scanners."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        dm = win32com.client.Dispatch("WIA.DeviceManager")
        scanners: list[dict[str, Any]] = []
        for info in dm.DeviceInfos:
            if info.Type != 1:  # 1 = ScannerDeviceType
                continue
            name = ""
            try:
                name = str(info.Properties("Name").Value)
            except Exception:
                name = str(info.DeviceID)
            is_usb = "usb" in str(info.DeviceID).lower() or "esclusb" in str(info.DeviceID).lower()
            is_default = DEFAULT_SCANNER_HINT.lower() in name.lower()
            scanners.append(
                {
                    "id": str(info.DeviceID),
                    "name": name,
                    "transport": "USB" if is_usb else "WIA/Network",
                    "default": is_default and is_usb,
                }
            )
        # Ensure at least one default if hint matched non-USB
        if scanners and not any(s["default"] for s in scanners):
            for s in scanners:
                if DEFAULT_SCANNER_HINT.lower() in s["name"].lower():
                    s["default"] = True
                    break
            else:
                scanners[0]["default"] = True
        return scanners
    finally:
        pythoncom.CoUninitialize()


def _select_scan_item(device: Any, mode: str) -> Any:
    """Pick the best WIA item for flatbed vs feeder."""
    want_feeder = mode.startswith("adf")
    items = list(device.Items)
    if len(items) > 1:
        for it in items:
            try:
                name = str(it.Properties("Item Name").Value).lower()
            except Exception:
                name = ""
            if want_feeder and ("feeder" in name or "adf" in name):
                return it
            if not want_feeder and ("flatbed" in name or "platen" in name):
                return it
    return items[0]


def scan_batch(
    device_id: str | None = None,
    mode: str = "adf_duplex",
    dpi: int = DEFAULT_DPI,
    color: bool = True,
    drop_blanks: bool = True,
) -> dict[str, Any]:
    """Scan one or more pages from a WIA scanner into a new inbox batch folder."""
    import pythoncom
    import pywintypes
    import win32com.client

    pythoncom.CoInitialize()
    try:
        dm = win32com.client.Dispatch("WIA.DeviceManager")
        target_info = None
        if device_id:
            for info in dm.DeviceInfos:
                if str(info.DeviceID) == device_id:
                    target_info = info
                    break
        if target_info is None:
            scanners = list_scanners()
            if not scanners:
                raise RuntimeError("No WIA scanners found. Check USB cable and printer power.")
            default_id = next((s["id"] for s in scanners if s["default"]), scanners[0]["id"])
            for info in dm.DeviceInfos:
                if str(info.DeviceID) == default_id:
                    target_info = info
                    break

        if target_info is None:
            raise RuntimeError("Selected scanner is no longer connected.")

        device = target_info.Connect()
        scanner_name = str(target_info.Properties("Name").Value)

        # Configure document handling on device root
        if mode == "adf_duplex":
            _set_prop(device.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FEEDER | DUPLEX)
            _set_prop(device.Properties, WIA_DPS_PAGES, 0)  # 0 = all pages in feeder
        elif mode == "adf_simplex":
            _set_prop(device.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FEEDER)
            _set_prop(device.Properties, WIA_DPS_PAGES, 0)
        else:
            _set_prop(device.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FLATBED)
            _set_prop(device.Properties, WIA_DPS_PAGES, 1)

        item = _select_scan_item(device, mode)
        _set_prop(item.Properties, WIA_IPS_CUR_INTENT, INTENT_COLOR if color else INTENT_GRAYSCALE)
        _set_prop(item.Properties, WIA_IPS_XRES, int(dpi))
        _set_prop(item.Properties, WIA_IPS_YRES, int(dpi))

        batch_id = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        batch_dir = INBOX_DIR / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)

        pages_saved: list[dict[str, Any]] = []
        blanks_dropped: list[dict[str, Any]] = []
        physical_idx = 0
        max_pages = 1 if mode == "flatbed" else 200

        while physical_idx < max_pages:
            try:
                wia_img = item.Transfer(WIA_FORMAT_BMP)
            except pywintypes.com_error as e:
                hr = e.hresult
                excep_code = e.excepinfo[5] if e.excepinfo and len(e.excepinfo) > 5 else None
                if physical_idx > 0 and (hr in WIA_PAPER_EMPTY_CODES or excep_code in WIA_PAPER_EMPTY_CODES):
                    break
                if physical_idx > 0:
                    # Many Epson WIA drivers raise a generic COM error when ADF empties
                    break
                if excep_code == -2145320957 or hr == -2145320957:
                    if not pages_saved:
                        batch_dir.rmdir()
                    raise RuntimeError("No paper detected in the Automatic Document Feeder (ADF).") from e
                if not pages_saved:
                    batch_dir.rmdir()
                raise RuntimeError(f"Scanner error: {e}") from e

            physical_idx += 1
            raw_bytes = bytes(wia_img.FileData.BinaryData)
            pil_img = Image.open(io.BytesIO(raw_bytes))
            pil_img = ImageOps.exif_transpose(pil_img)
            if pil_img.mode not in ("RGB", "L"):
                pil_img = pil_img.convert("RGB")

            blank, stats = is_blank_page(pil_img)
            if drop_blanks and blank:
                blanks_dropped.append({"physical_page": physical_idx, **stats})
                continue

            filename = f"p{physical_idx:03d}.jpg"
            out_path = batch_dir / filename
            pil_img.save(out_path, format="JPEG", quality=max(DEFAULT_JPEG_QUALITY, 82), optimize=True)
            pages_saved.append(
                {
                    "filename": filename,
                    "physical_page": physical_idx,
                    "width": pil_img.width,
                    "height": pil_img.height,
                    "size_bytes": out_path.stat().st_size,
                    "rotation": 0,
                }
            )

        if not pages_saved:
            try:
                batch_dir.rmdir()
            except OSError:
                pass
            raise RuntimeError("Scan completed but all pages were blank or no pages were captured.")

        meta = {
            "batch_id": batch_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "scanner": scanner_name,
            "mode": mode,
            "dpi": dpi,
            "color": color,
            "pages": pages_saved,
            "blanks_dropped": blanks_dropped,
        }
        (batch_dir / "batch_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return meta
    finally:
        pythoncom.CoUninitialize()


def import_files_to_batch(files: list[tuple[str, bytes]], label: str = "import") -> dict[str, Any]:
    """Import uploaded images or PDFs into a staged inbox batch."""
    import pymupdf as fitz

    batch_id = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{label}"
    batch_dir = INBOX_DIR / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)

    pages_saved: list[dict[str, Any]] = []
    idx = 0

    for orig_name, content in files:
        suffix = Path(orig_name).suffix.lower()
        if suffix == ".pdf":
            doc = fitz.open(stream=content, filetype="pdf")
            for page in doc:
                idx += 1
                pix = page.get_pixmap(dpi=DEFAULT_DPI)
                pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                filename = f"p{idx:03d}.jpg"
                out_path = batch_dir / filename
                pil_img.save(out_path, format="JPEG", quality=82, optimize=True)
                pages_saved.append(
                    {
                        "filename": filename,
                        "physical_page": idx,
                        "source_file": orig_name,
                        "width": pil_img.width,
                        "height": pil_img.height,
                        "size_bytes": out_path.stat().st_size,
                        "rotation": 0,
                    }
                )
            doc.close()
        else:
            idx += 1
            pil_img = Image.open(io.BytesIO(content))
            pil_img = ImageOps.exif_transpose(pil_img)
            if pil_img.mode not in ("RGB", "L"):
                pil_img = pil_img.convert("RGB")
            filename = f"p{idx:03d}.jpg"
            out_path = batch_dir / filename
            pil_img.save(out_path, format="JPEG", quality=82, optimize=True)
            pages_saved.append(
                {
                    "filename": filename,
                    "physical_page": idx,
                    "source_file": orig_name,
                    "width": pil_img.width,
                    "height": pil_img.height,
                    "size_bytes": out_path.stat().st_size,
                    "rotation": 0,
                }
            )

    meta = {
        "batch_id": batch_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "scanner": "File Import",
        "mode": "import",
        "dpi": DEFAULT_DPI,
        "color": True,
        "pages": pages_saved,
        "blanks_dropped": [],
    }
    (batch_dir / "batch_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta
