"""State management for inbox batches and AI/user document proposals."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import INBOX_DIR, PROPOSALS_PATH


def _default_state() -> dict[str, Any]:
    return {"updated_at": datetime.now().isoformat(timespec="seconds"), "proposals": []}


def load_proposals_state() -> dict[str, Any]:
    if not PROPOSALS_PATH.exists():
        return _default_state()
    try:
        data = json.loads(PROPOSALS_PATH.read_text(encoding="utf-8"))
        if "proposals" not in data:
            data["proposals"] = []
        return data
    except Exception:
        return _default_state()


def save_proposals_state(state: dict[str, Any]) -> None:
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")
    PROPOSALS_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")


def list_inbox_batches() -> list[dict[str, Any]]:
    """Return metadata for all staged batches currently in inbox/."""
    batches: list[dict[str, Any]] = []
    if not INBOX_DIR.exists():
        return batches
    for bdir in sorted(INBOX_DIR.iterdir()):
        if not bdir.is_dir():
            continue
        jpgs = sorted(bdir.glob("*.jpg"))
        if not jpgs:
            continue
        meta_path = bdir / "batch_meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        meta_pages_by_name = {p["filename"]: p for p in meta.get("pages", [])}
        pages = []
        for idx, jpg in enumerate(jpgs, 1):
            info = meta_pages_by_name.get(jpg.name, {})
            pages.append(
                {
                    "batch_id": bdir.name,
                    "filename": jpg.name,
                    "physical_page": info.get("physical_page", idx),
                    "rotation": info.get("rotation", 0),
                    "size_bytes": jpg.stat().st_size,
                }
            )
        batches.append(
            {
                "batch_id": bdir.name,
                "created_at": meta.get("created_at", ""),
                "scanner": meta.get("scanner", "Unknown"),
                "mode": meta.get("mode", "unknown"),
                "blanks_dropped": meta.get("blanks_dropped", []),
                "pages": pages,
            }
        )
    return batches


def sync_inbox_proposals() -> dict[str, Any]:
    """Ensure proposals.json reflects actual files on disk in inbox/.

    - Prunes pages that no longer exist on disk.
    - Removes empty proposals.
    - Creates an unreviewed draft proposal for any new inbox pages not yet in proposals.json.
    """
    state = load_proposals_state()
    changed = False

    cleaned_proposals: list[dict[str, Any]] = []
    claimed_pages: set[tuple[str, str]] = set()

    for prop in state["proposals"]:
        valid_pages = []
        for p in prop.get("pages", []):
            fp = INBOX_DIR / p["batch_id"] / p["filename"]
            if fp.exists():
                valid_pages.append(p)
                claimed_pages.add((p["batch_id"], p["filename"]))
            else:
                changed = True
        if valid_pages:
            prop["pages"] = valid_pages
            cleaned_proposals.append(prop)
        else:
            changed = True

    # Find unclaimed inbox pages grouped by batch_id
    for batch in list_inbox_batches():
        unclaimed = [p for p in batch["pages"] if (p["batch_id"], p["filename"]) not in claimed_pages]
        if unclaimed:
            changed = True
            today = datetime.now().strftime("%Y-%m-%d")
            cleaned_proposals.append(
                {
                    "id": f"doc_{uuid.uuid4().hex[:8]}",
                    "status": "pending",
                    "reviewed_by_ai": False,
                    "title": f"Unreviewed Scan ({batch['batch_id']})",
                    "filename": f"{today}_Scanned_Document.pdf",
                    "folder": "",
                    "disposition": "UNREVIEWED",
                    "disposition_reason": "Ask Antigravity to 'review inbox' for smart grouping, naming, and shred/keep advice — or edit & approve manually.",
                    "summary": f"{len(unclaimed)} page(s) scanned via {batch['scanner']}.",
                    "pages": [
                        {
                            "batch_id": p["batch_id"],
                            "filename": p["filename"],
                            "physical_page": p["physical_page"],
                            "rotation": p.get("rotation", 0),
                        }
                        for p in unclaimed
                    ],
                }
            )

    state["proposals"] = cleaned_proposals
    if changed or not PROPOSALS_PATH.exists():
        save_proposals_state(state)
    return state


def get_proposal(proposal_id: str) -> tuple[dict[str, Any], int, dict[str, Any]]:
    state = sync_inbox_proposals()
    for idx, p in enumerate(state["proposals"]):
        if p["id"] == proposal_id:
            return state, idx, p
    raise KeyError(f"Proposal not found: {proposal_id}")


def update_proposal(proposal_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    state, idx, prop = get_proposal(proposal_id)
    allowed = {"title", "filename", "folder", "disposition", "disposition_reason", "summary"}
    for k, v in updates.items():
        if k in allowed and v is not None:
            prop[k] = v
    state["proposals"][idx] = prop
    save_proposals_state(state)
    return prop


def rotate_page(proposal_id: str, page_index: int, delta: int = 90) -> dict[str, Any]:
    state, idx, prop = get_proposal(proposal_id)
    pages = prop["pages"]
    if not (0 <= page_index < len(pages)):
        raise IndexError("Page index out of range")
    pages[page_index]["rotation"] = (int(pages[page_index].get("rotation", 0)) + delta) % 360
    state["proposals"][idx] = prop
    save_proposals_state(state)
    return prop


def delete_page(proposal_id: str, page_index: int) -> dict[str, Any]:
    state, idx, prop = get_proposal(proposal_id)
    pages = prop["pages"]
    if not (0 <= page_index < len(pages)):
        raise IndexError("Page index out of range")
    removed = pages.pop(page_index)
    fp = INBOX_DIR / removed["batch_id"] / removed["filename"]
    if fp.exists():
        fp.unlink()
    if not pages:
        state["proposals"].pop(idx)
    else:
        state["proposals"][idx] = prop
    save_proposals_state(state)
    return state


def split_proposal(proposal_id: str, split_at_index: int) -> dict[str, Any]:
    """Split a proposal into two at split_at_index (pages[:i] and pages[i:])."""
    state, idx, prop = get_proposal(proposal_id)
    pages = prop["pages"]
    if not (1 <= split_at_index < len(pages)):
        raise ValueError("split_at_index must be between 1 and len(pages)-1")

    first_pages = pages[:split_at_index]
    second_pages = pages[split_at_index:]
    prop["pages"] = first_pages

    base_stem = Path(prop.get("filename", "Scanned_Document.pdf")).stem
    new_prop = {
        "id": f"doc_{uuid.uuid4().hex[:8]}",
        "status": "pending",
        "reviewed_by_ai": prop.get("reviewed_by_ai", False),
        "title": f"{prop.get('title', 'Document')} (Part 2)",
        "filename": f"{base_stem}_part2.pdf",
        "folder": prop.get("folder", ""),
        "disposition": prop.get("disposition", "UNREVIEWED"),
        "disposition_reason": prop.get("disposition_reason", ""),
        "summary": f"Split from {prop.get('title', 'document')} ({len(second_pages)} page(s)).",
        "pages": second_pages,
    }
    state["proposals"][idx] = prop
    state["proposals"].insert(idx + 1, new_prop)
    save_proposals_state(state)
    return state


def merge_with_next(proposal_id: str) -> dict[str, Any]:
    """Merge proposal with the next proposal in the queue."""
    state, idx, prop = get_proposal(proposal_id)
    if idx + 1 >= len(state["proposals"]):
        raise ValueError("No next proposal to merge with.")
    nxt = state["proposals"].pop(idx + 1)
    prop["pages"].extend(nxt.get("pages", []))
    state["proposals"][idx] = prop
    save_proposals_state(state)
    return state


def discard_proposal(proposal_id: str) -> dict[str, Any]:
    """Delete a proposal and remove its staged page images from inbox/."""
    state, idx, prop = get_proposal(proposal_id)
    for p in prop.get("pages", []):
        fp = INBOX_DIR / p["batch_id"] / p["filename"]
        if fp.exists():
            fp.unlink()
    state["proposals"].pop(idx)
    save_proposals_state(state)
    return state


def restore_proposal_from_undo(proposal: dict[str, Any]) -> dict[str, Any]:
    """Re-insert an undone proposal at the top of the review queue."""
    state = sync_inbox_proposals()
    # Avoid duplicate IDs
    state["proposals"] = [p for p in state["proposals"] if p["id"] != proposal["id"]]
    state["proposals"].insert(0, proposal)
    save_proposals_state(state)
    return state
