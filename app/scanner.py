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

WIA_DPS_DOCUMENT_HANDLING_STATUS = 3087
WIA_DPS_DOCUMENT_HANDLING_SELECT = 3088
WIA_DPS_PAGES = 3096
WIA_IPA_DATATYPE = 4103
WIA_IPS_CUR_INTENT = 6146
WIA_IPS_XRES = 6147
WIA_IPS_YRES = 6148
WIA_IPS_XPOS = 6149
WIA_IPS_YPOS = 6150
WIA_IPS_XEXTENT = 6151
WIA_IPS_YEXTENT = 6152

FEEDER = 1
FLATBED = 2
DUPLEX = 4

DATATYPE_GRAYSCALE = 2
DATATYPE_COLOR = 3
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


def _get_prop(prop_collection: Any, prop_id: int) -> Any | None:
    try:
        for p in prop_collection:
            if p.PropertyID == prop_id:
                return p
    except Exception:
        pass
    return None


def _set_prop(prop_collection: Any, prop_id: int, value: Any) -> bool:
    """Safely set a WIA property by ID if present."""
    p = _get_prop(prop_collection, prop_id)
    if p is None:
        return False
    try:
        p.Value = value
        return True
    except Exception:
        return False


def _choose_supported_dpi(item: Any, requested_dpi: int) -> int:
    """Snap requested DPI to the closest value supported by the WIA driver."""
    p = _get_prop(item.Properties, WIA_IPS_XRES)
    if p is None:
        return requested_dpi
    try:
        if p.SubType == 2:  # List of discrete values (e.g. Epson XP-7100: [100, 300])
            vals = sorted(int(v) for v in p.SubTypeValues)
            if requested_dpi in vals:
                return requested_dpi
            # Prefer >= requested_dpi if available (so 200 -> 300 for sharp OCR)
            higher = [v for v in vals if v >= requested_dpi]
            return higher[0] if higher else vals[-1]
        if p.SubType == 1:  # Range
            return max(int(p.SubTypeMin), min(int(p.SubTypeMax), requested_dpi))
    except Exception:
        pass
    return requested_dpi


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
            dev_id = str(info.DeviceID)
            # Skip Windows' generic SWD\Escl* wrappers when native WIA drivers exist
            if dev_id.lower().startswith("swd\\escl"):
                continue
            name = ""
            try:
                name = str(info.Properties("Name").Value)
            except Exception:
                name = dev_id
            is_default = DEFAULT_SCANNER_HINT.lower() in name.lower()
            scanners.append(
                {
                    "id": dev_id,
                    "name": name,
                    "transport": "Epson WIA",
                    "default": is_default,
                }
            )
        if scanners and not any(s["default"] for s in scanners):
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

        scanner_name = str(target_info.Properties("Name").Value)

        # Configure document handling on device root
        # Note: Epson WIA 1.0 drivers require Pages=1 per Transfer() call in a loop
        include_flatbed_after = mode in ("adf_duplex_flatbed", "adf_simplex_flatbed")
        adf_mode = mode in ("adf_duplex", "adf_simplex", "adf_duplex_flatbed", "adf_simplex_flatbed")
        use_duplex = mode in ("adf_duplex", "adf_duplex_flatbed")

        def _configure_source(dev: Any, target_mode: str) -> Any:
            if target_mode == "adf_duplex":
                # Try FEEDER | DUPLEX first; many Epson WIA 1.0 drivers only accept FEEDER (1)
                if not _set_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FEEDER | DUPLEX):
                    print("[scan] Driver rejected FEEDER|DUPLEX (5); falling back to FEEDER simplex (1)", flush=True)
                    if not _set_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FEEDER):
                        raise RuntimeError("Scanner rejected ADF selection.")
                _set_prop(dev.Properties, WIA_DPS_PAGES, 1)
            elif target_mode == "adf_simplex":
                if not _set_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FEEDER):
                    raise RuntimeError("Scanner rejected ADF selection.")
                _set_prop(dev.Properties, WIA_DPS_PAGES, 1)
            else:
                _set_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT, FLATBED)
                _set_prop(dev.Properties, WIA_DPS_PAGES, 1)

            # Safety verification: never enter an ADF loop if driver is still on FLATBED
            if target_mode.startswith("adf"):
                sel_prop = _get_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_SELECT)
                if sel_prop is not None and not (int(sel_prop.Value) & FEEDER):
                    raise RuntimeError(f"Scanner did not switch to ADF (select={sel_prop.Value}).")

            it = _select_scan_item(dev, target_mode)
            actual = _choose_supported_dpi(it, int(dpi))

            if not _set_prop(it.Properties, WIA_IPA_DATATYPE, DATATYPE_COLOR if color else DATATYPE_GRAYSCALE):
                _set_prop(it.Properties, WIA_IPS_CUR_INTENT, INTENT_COLOR if color else INTENT_GRAYSCALE)

            _set_prop(it.Properties, WIA_IPS_XRES, actual)
            _set_prop(it.Properties, WIA_IPS_YRES, actual)
            _set_prop(it.Properties, WIA_IPS_XPOS, 0)
            _set_prop(it.Properties, WIA_IPS_YPOS, 0)
            px = _get_prop(it.Properties, WIA_IPS_XEXTENT)
            py = _get_prop(it.Properties, WIA_IPS_YEXTENT)
            if px is not None and px.SubType == 1:
                _set_prop(it.Properties, WIA_IPS_XEXTENT, int(px.SubTypeMax))
            if py is not None and py.SubType == 1:
                _set_prop(it.Properties, WIA_IPS_YEXTENT, int(py.SubTypeMax))
            return it, actual

        batch_id = f"batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        batch_dir = INBOX_DIR / batch_id
        batch_dir.mkdir(parents=True, exist_ok=True)

        pages_saved: list[dict[str, Any]] = []
        blanks_dropped: list[dict[str, Any]] = []
        physical_idx = 0
        actual_dpi = int(dpi)

        def _capture_from(target_mode: str, allow_empty: bool = False) -> None:
            nonlocal physical_idx, actual_dpi
            print(f"[scan] Connecting for {target_mode}...", flush=True)
            dev = target_info.Connect()
            it, actual_dpi = _configure_source(dev, target_mode)
            max_pages = 1 if target_mode == "flatbed" else 200
            scanned_here = 0

            while scanned_here < max_pages:
                if scanned_here > 0 and target_mode.startswith("adf"):
                    status_prop = _get_prop(dev.Properties, WIA_DPS_DOCUMENT_HANDLING_STATUS)
                    if status_prop is not None:
                        try:
                            if not (int(status_prop.Value) & FEEDER):
                                break
                        except Exception:
                            pass

                try:
                    wia_img = it.Transfer(WIA_FORMAT_BMP)
                except pywintypes.com_error as e:
                    hr = e.hresult
                    excep_code = e.excepinfo[5] if e.excepinfo and len(e.excepinfo) > 5 else None
                    if scanned_here > 0 and (hr in WIA_PAPER_EMPTY_CODES or excep_code in WIA_PAPER_EMPTY_CODES):
                        break
                    if scanned_here > 0:
                        break
                    if excep_code == -2145320957 or hr == -2145320957:
                        if allow_empty:
                            print(f"[scan] {target_mode}: feeder empty, continuing...", flush=True)
                            break
                        if not pages_saved:
                            batch_dir.rmdir()
                        raise RuntimeError("No paper detected in the Automatic Document Feeder (ADF).") from e
                    if allow_empty:
                        print(f"[scan] {target_mode}: skipped ({e})", flush=True)
                        break
                    if not pages_saved:
                        batch_dir.rmdir()
                    raise RuntimeError(f"Scanner error: {e}") from e

                scanned_here += 1
                physical_idx += 1
                raw_bytes = bytes(wia_img.FileData.BinaryData)
                pil_img = Image.open(io.BytesIO(raw_bytes))
                pil_img = ImageOps.exif_transpose(pil_img)
                if pil_img.mode not in ("RGB", "L"):
                    pil_img = pil_img.convert("RGB")

                blank, stats = is_blank_page(pil_img)
                if drop_blanks and blank:
                    print(f"[scan] Dropped blank page #{physical_idx} ({stats})", flush=True)
                    blanks_dropped.append({"physical_page": physical_idx, **stats})
                    continue

                filename = f"p{physical_idx:03d}.jpg"
                out_path = batch_dir / filename
                pil_img.save(out_path, format="JPEG", quality=max(DEFAULT_JPEG_QUALITY, 82), optimize=True)
                print(f"[scan] Saved {filename} from {target_mode} ({pil_img.width}x{pil_img.height})", flush=True)

                if target_mode == "flatbed":
                    try:
                        from .image_ops import auto_straighten_and_crop

                        res = auto_straighten_and_crop(out_path, force=False)
                        print(f"[scan] Flatbed auto-crop: {res}", flush=True)
                        with Image.open(out_path) as fixed:
                            pil_img = fixed.copy()
                    except Exception as ex:
                        print(f"[scan] Flatbed auto-crop error: {ex}", flush=True)

                pages_saved.append(
                    {
                        "filename": filename,
                        "physical_page": physical_idx,
                        "source": target_mode,
                        "width": pil_img.width,
                        "height": pil_img.height,
                        "size_bytes": out_path.stat().st_size,
                        "rotation": 0,
                    }
                )
            del it, dev

        if adf_mode:
            _capture_from("adf_duplex" if use_duplex else "adf_simplex", allow_empty=include_flatbed_after)
        if not adf_mode or include_flatbed_after:
            _capture_from("flatbed", allow_empty=False)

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


def scan_batch_isolated(
    device_id: str | None = None,
    mode: str = "adf_duplex",
    dpi: int = DEFAULT_DPI,
    color: bool = True,
    drop_blanks: bool = True,
) -> dict[str, Any]:
    """Run scan_batch in a clean subprocess so Epson WIA COM quirks can never crash the web server."""
    import subprocess
    import sys

    payload = json.dumps(
        {
            "device_id": device_id,
            "mode": mode,
            "dpi": dpi,
            "color": color,
            "drop_blanks": drop_blanks,
        }
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.scanner", payload],
        capture_output=True,
        text=True,
        timeout=300,
    )
    # Extract our JSON result line marked with __SCAN_RESULT__
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("__SCAN_RESULT__"):
            data = json.loads(line[len("__SCAN_RESULT__") :])
            if "error" in data:
                raise RuntimeError(data["error"])
            return data["meta"]
    err_detail = (proc.stderr or proc.stdout or f"Scanner process exited with code {proc.returncode}").strip()
    raise RuntimeError(err_detail[-400:])


if __name__ == "__main__":
    import sys

    try:
        args = json.loads(sys.argv[1])
        result_meta = scan_batch(**args)
        print("__SCAN_RESULT__" + json.dumps({"meta": result_meta}), flush=True)
    except Exception as exc:
        print("__SCAN_RESULT__" + json.dumps({"error": str(exc)}), flush=True)
        sys.exit(1)
