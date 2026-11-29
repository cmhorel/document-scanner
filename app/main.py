"""FastAPI server for the Document Scanner & Approval UI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import DEFAULT_DPI, INBOX_DIR, STATIC_DIR, find_tesseract, load_taxonomy
from .pdf_builder import file_proposal, load_archive_log, undo_filing
from .scanner import import_files_to_batch, list_scanners, scan_batch_isolated
from .store import (
    delete_page,
    discard_proposal,
    get_proposal,
    merge_with_next,
    restore_proposal_from_undo,
    rotate_page,
    split_proposal,
    sync_inbox_proposals,
    update_proposal,
)

app = FastAPI(title="Document Scanner & Smart Filing UI")

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ScanRequest(BaseModel):
    device_id: str | None = None
    mode: str = "adf_duplex"  # adf_duplex | adf_simplex | flatbed
    dpi: int = DEFAULT_DPI
    color: bool = True
    drop_blanks: bool = True


class ProposalUpdate(BaseModel):
    title: str | None = None
    filename: str | None = None
    folder: str | None = None
    disposition: str | None = None
    disposition_reason: str | None = None
    summary: str | None = None


class ApproveRequest(BaseModel):
    filename: str | None = None
    folder: str | None = None
    disposition: str | None = None
    enable_ocr: bool = True


class RotateRequest(BaseModel):
    page_index: int
    delta: int = 90


class SplitRequest(BaseModel):
    split_at_index: int


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    idx_file = STATIC_DIR / "index.html"
    if not idx_file.exists():
        return HTMLResponse("<h1>UI not built yet</h1>")
    return HTMLResponse(idx_file.read_text(encoding="utf-8"))


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    tax = load_taxonomy()
    tess = find_tesseract()
    return {
        "onedrive_root": tax["onedrive_root"],
        "onedrive_exists": Path(tax["onedrive_root"]).exists(),
        "tesseract_available": tess is not None,
        "tesseract_path": tess,
        "categories": tax["categories"],
        "naming_convention": tax.get("naming_convention", ""),
    }


@app.get("/api/scanners")
def api_scanners() -> dict[str, Any]:
    try:
        return {"scanners": list_scanners()}
    except Exception as e:
        return {"scanners": [], "error": str(e)}


@app.post("/api/scan")
def api_scan(req: ScanRequest) -> dict[str, Any]:
    try:
        meta = scan_batch_isolated(
            device_id=req.device_id,
            mode=req.mode,
            dpi=req.dpi,
            color=req.color,
            drop_blanks=req.drop_blanks,
        )
        state = sync_inbox_proposals()
        return {"batch": meta, "state": state}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/import")
async def api_import(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No files uploaded.")
    payload: list[tuple[str, bytes]] = []
    for f in files:
        payload.append((f.filename or "upload.jpg", await f.read()))
    try:
        meta = import_files_to_batch(payload)
        state = sync_inbox_proposals()
        return {"batch": meta, "state": state}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/proposals")
def api_proposals() -> dict[str, Any]:
    return sync_inbox_proposals()


@app.patch("/api/proposals/{proposal_id}")
def api_update_proposal(proposal_id: str, req: ProposalUpdate) -> dict[str, Any]:
    try:
        prop = update_proposal(proposal_id, req.model_dump(exclude_none=True))
        return {"proposal": prop}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/proposals/{proposal_id}/rotate")
def api_rotate(proposal_id: str, req: RotateRequest) -> dict[str, Any]:
    try:
        prop = rotate_page(proposal_id, req.page_index, req.delta)
        return {"proposal": prop}
    except (KeyError, IndexError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/proposals/{proposal_id}/auto-crop")
def api_auto_crop(proposal_id: str, req: RotateRequest) -> dict[str, Any]:
    try:
        from .image_ops import auto_straighten_and_crop

        _, _, prop = get_proposal(proposal_id)
        p = prop["pages"][req.page_index]
        img_path = INBOX_DIR / p["batch_id"] / p["filename"]
        res = auto_straighten_and_crop(img_path, force=True)
        # Reset any manual rotation since auto-crop orients upright
        if res.get("modified"):
            p["rotation"] = 0
            update_proposal(proposal_id, {})
        return {"result": res, "proposal": prop}
    except (KeyError, IndexError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/proposals/{proposal_id}/pages/{page_index}")
def api_delete_page(proposal_id: str, page_index: int) -> dict[str, Any]:
    try:
        state = delete_page(proposal_id, page_index)
        return {"state": state}
    except (KeyError, IndexError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/proposals/{proposal_id}/split")
def api_split(proposal_id: str, req: SplitRequest) -> dict[str, Any]:
    try:
        state = split_proposal(proposal_id, req.split_at_index)
        return {"state": state}
    except (KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/proposals/{proposal_id}/merge-next")
def api_merge_next(proposal_id: str) -> dict[str, Any]:
    try:
        state = merge_with_next(proposal_id)
        return {"state": state}
    except (KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/proposals/{proposal_id}")
def api_discard(proposal_id: str) -> dict[str, Any]:
    try:
        state = discard_proposal(proposal_id)
        return {"state": state}
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/proposals/{proposal_id}/approve")
def api_approve(proposal_id: str, req: ApproveRequest) -> dict[str, Any]:
    try:
        # Apply any final edits from the UI before filing
        updates = {}
        if req.filename is not None:
            updates["filename"] = req.filename
        if req.folder is not None:
            updates["folder"] = req.folder
        if req.disposition is not None:
            updates["disposition"] = req.disposition
        if updates:
            update_proposal(proposal_id, updates)

        _, _, prop = get_proposal(proposal_id)
        entry = file_proposal(prop, enable_ocr=req.enable_ocr)
        state = sync_inbox_proposals()
        return {"filed": entry, "state": state}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/history")
def api_history() -> dict[str, Any]:
    return {"history": load_archive_log()[:50]}


@app.post("/api/history/{archive_id}/undo")
def api_undo(archive_id: str) -> dict[str, Any]:
    try:
        entry = undo_filing(archive_id)
        state = restore_proposal_from_undo(entry["proposal"])
        return {"undone": entry, "state": state}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/api/image/{batch_id}/{filename}")
def api_image(batch_id: str, filename: str) -> FileResponse:
    # Prevent path traversal
    safe_batch = Path(batch_id).name
    safe_file = Path(filename).name
    fp = INBOX_DIR / safe_batch / safe_file
    if not fp.exists():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(fp, media_type="image/jpeg")
