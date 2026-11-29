"""
Safe, reversible OneDrive folder consolidation script.

Default mode is DRY-RUN (prints every planned move, touches nothing).
Run with `--apply` to execute moves and write a rollback log.
Run with `--rollback <logfile.json>` to reverse a previous run.

Designed for OneDrive Files On-Demand: uses NTFS rename/move within the same
OneDrive volume so cloud-only placeholders move without hydrating/downloading.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ONEDRIVE = Path(r"c:\Users\charl\OneDrive")
SD = ONEDRIVE / "Scanned Docs"
LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"


def build_moves() -> list[tuple[Path, Path, str]]:
    """Return list of (src, dst, category_note) moves."""
    moves: list[tuple[Path, Path, str]] = []

    def add(src_rel: str, dst_rel: str, note: str = "") -> None:
        src = ONEDRIVE / src_rel
        dst = SD / dst_rel
        if src.exists():
            moves.append((src, dst, note))

    # ── 1. Banking & Credit ──────────────────────────────────────────────────
    add("Financial/Budget", "Banking & Credit/Budget", "Merge Financial/Budget")
    add("Financial/Statements", "Banking & Credit/Statements", "Merge Financial/Statements")
    add("Scanned Docs/Banking", "Banking & Credit/Banking", "Consolidate Banking")
    add("Scanned Docs/Credit Statements", "Banking & Credit/Credit Cards & Loans", "Consolidate Credit Statements")

    # Deduplicate Credit Fraud folder before moving Credit Reports
    add(
        "Scanned Docs/Credit Reports  & Identity Security/Credit Fraud 2017 CH",
        "_Duplicates_And_Junk_Review/Credit Fraud 2017 CH (subset duplicate of 2017 Credit Fraud 2017 CH)",
        "Duplicate subset -> review folder",
    )
    add(
        "Scanned Docs/Credit Reports  & Identity Security",
        "Banking & Credit/Credit Reports & Identity Security",
        "Consolidate Credit Reports",
    )

    # ── 2. Business - Charles & Sons ─────────────────────────────────────────
    add("Financial/CHARLES & SONS 764457545", "Business - Charles & Sons/CHARLES & SONS 764457545", "Merge Business docs")
    add("Scanned Docs/Charles & Sons", "Business - Charles & Sons/Filings", "Merge Business filings")

    # ── 3. Career & Credentials ──────────────────────────────────────────────
    add("Scanned Docs/Jobs", "Career & Credentials/Jobs", "Consolidate Jobs")
    add("Resumes/Charles", "Career & Credentials/Resumes/Charles", "Consolidate Charles resumes")
    add("Resumes/Sarah", "Career & Credentials/Resumes/Sarah", "Consolidate Sarah resumes")
    add("Sarah_resume.docx", "Career & Credentials/Resumes/Sarah/Sarah_resume.docx", "Move stray Sarah resume")
    add("Home Projects/Engineering", "Career & Credentials/Engineering & Early Career", "Move misplaced career/resume docs")
    add("Scanned Docs/APEGA/2026", "Career & Credentials/APEGA/2026", "Merge APEGA 2026")
    add("Scanned Docs/Memberships/APEGA", "Career & Credentials/APEGA/Archive", "Merge Memberships/APEGA")
    add("Work/SCTE Docsis Engineering Professional.odt", "Career & Credentials/Certifications/SCTE Docsis Engineering Professional.odt", "Merge Work certs")
    add("Work/Updated Certificate - SCTE.pdf", "Career & Credentials/Certifications/Updated Certificate - SCTE.pdf", "Merge Work certs")
    add("Scanned Docs/Education", "Career & Credentials/Education/Certifications & Courses", "Consolidate Education")
    add("Scanned Docs/University", "Career & Credentials/Education/University", "Consolidate University")

    # ── 4. Family & School ───────────────────────────────────────────────────
    add("Scanned Docs/Child Care", "Family & School/Child Care", "Consolidate Family")
    add("Scanned Docs/School", "Family & School/School", "Consolidate Family")
    add("Scanned Docs/Jaxxson", "Family & School/Jaxxson", "Consolidate Family")

    # ── 5. Identification & Legal ────────────────────────────────────────────
    add("Scanned Docs/Identification", "Identification & Legal/Identification", "Consolidate IDs")
    add("Scanned Docs/Will", "Identification & Legal/Will", "Consolidate Legal")
    add("Scanned Docs/County&City Correspondence/Guns", "Identification & Legal/Firearms (PAL)", "Move PAL/Guns out of County")
    add("Scanned Docs/Statistics Canada", "Identification & Legal/Government Correspondence/Statistics Canada", "Consolidate Gov")
    add(
        "Privacy-Breach-Notification-Form-under-PIPA-April-2024.docx",
        "Identification & Legal/Government Correspondence/Privacy-Breach-Notification-Form-under-PIPA-April-2024.docx",
        "Move stray root docx",
    )

    # ── 6. Insurance ─────────────────────────────────────────────────────────
    add("Financial/Life Insurance/Shaw - Sun Life - 2017", "Insurance/Life/Shaw - Sun Life - 2017", "Merge Financial/Life Insurance")
    add("Scanned Docs/Insurance/Insurance (LIFE)", "Insurance/Life", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance(AUTO)", "Insurance/Auto", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance(HOME)", "Insurance/Home", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance(CI)", "Insurance/Critical Illness", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance(MEDICAL)", "Insurance/Medical & Benefits", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance(WELLNESS)", "Insurance/Wellness", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/Insurance Applications", "Insurance/Applications", "Clean Insurance subfolder name")
    add("Scanned Docs/Insurance/CAA (AMA)", "Vehicles/CAA (AMA)", "Move roadside membership to Vehicles")
    # Note: Insurance/Claims and Insurance/Horel invoice.pdf stay in Insurance/

    # ── 7. Investments & Retirement ──────────────────────────────────────────
    add("Scanned Docs/Investments", "Investments & Retirement/Investments", "Consolidate Investments")
    add("Scanned Docs/Retirement", "Investments & Retirement/Retirement", "Consolidate Retirement")
    add("Financial/Retirement", "Investments & Retirement/Retirement Planning (from Financial)", "Merge Financial/Retirement")
    add("Financial/Solium Info.pdf", "Investments & Retirement/Solium Info.pdf", "Merge Financial/Solium Info.pdf")

    # ── 8. Medical & Pets ────────────────────────────────────────────────────
    add("Scanned Docs/Medical/Medical Expenses", "Medical & Pets/Medical Expenses", "Consolidate Medical")
    add("Scanned Docs/Medical/Medical Records CH", "Medical & Pets/CH", "Consolidate Medical")
    add("Scanned Docs/Medical/Medical Records SH", "Medical & Pets/SH", "Consolidate Medical")
    add("Scanned Docs/Medical/Medical Records JH", "Medical & Pets/JH", "Consolidate Medical")
    add("Scanned Docs/Medical/Medical Records MH", "Medical & Pets/MH", "Consolidate Medical")
    add("Scanned Docs/Medical/Vet Records Nico Horel", "Medical & Pets/Pets/Nico", "Consolidate Pets")
    add("Scanned Docs/Medical/Vet Records Tippy", "Medical & Pets/Pets/Tippy", "Consolidate Pets")
    add(
        "Scanned Docs/County&City Correspondence/New folder/2014_andon_Nico_License_Info.pdf",
        "Medical & Pets/Pets/Nico/2014_andon_Nico_License_Info.pdf",
        "Rescue Nico license from New folder",
    )

    # ── 9. Property & Home ───────────────────────────────────────────────────
    # 9a. Sundre Acreage (current home)
    add("Scanned Docs/Home Purchase/Sundre_Acreage", "Property & Home/Sundre Acreage/Purchase & Mortgage", "Group Sundre docs")
    add("Scanned Docs/County&City Correspondence/MountainViewCounty", "Property & Home/Sundre Acreage/County (Mountain View)", "Group Sundre docs")
    add("Scanned Docs/Building Plans", "Property & Home/Sundre Acreage/Building Plans", "Group Sundre docs")
    add("Scanned Docs/Fire Department", "Property & Home/Sundre Acreage/Fire Department", "Group Sundre docs")
    add("Home Projects/Moulding Calculations", "Property & Home/Sundre Acreage/Repairs & Projects/Moulding Calculations", "Move Home Projects calc")

    sundre_repairs = [
        "2020-12-08-Duct_Cleaning",
        "2020_RetainingWall",
        "2020_telus",
        "2023_epic_roofing",
        "2024 Deck Painting",
        "2024 Greener Homes",
        "2024 Greenhouse",
        "2025 Rim Joists",
        "20250224_160924227_iOS - Copy.heic",
        "20250224_160924227_iOS.heic",
        "20250226_203246227_iOS - Copy.heic",
        "20250226_203246227_iOS.heic",
        "20250301_222503407_iOS - Copy.heic",
        "20250301_222503407_iOS.heic",
    ]
    for item in sundre_repairs:
        add(f"Scanned Docs/Home Repairs/{item}", f"Property & Home/Sundre Acreage/Repairs & Projects/{item}", "Sundre repair/project")

    # 9b. Archive - 5635 Temple Drive NE (sold 2020)
    add("Scanned Docs/Home Purchase/5635 Temple Drive NE", "Property & Home/Archive - 5635 Temple/Purchase & Mortgage", "Group Temple docs")
    add("Scanned Docs/Home Purchase/SELL_5635 Temple Drive NE", "Property & Home/Archive - 5635 Temple/Sale", "Group Temple docs")
    add("Scanned Docs/County&City Correspondence/5635_Temple_Drive", "Property & Home/Archive - 5635 Temple/City Correspondence", "Group Temple docs")

    # Exact duplicate folder -> review folder
    add(
        "Scanned Docs/Home Repairs/ECOLINE NOV 2016",
        "_Duplicates_And_Junk_Review/ECOLINE NOV 2016 (exact duplicate of 2016_Windows)",
        "Exact duplicate -> review folder",
    )
    temple_repairs = [
        "2014_Sewer",
        "2016 Paint",
        "2016_Windows",
        "2017 Casing and Baseboard",
        "2017 Flooring",
        "2018 Casing",
        "2019_Windows",
    ]
    for item in temple_repairs:
        add(f"Scanned Docs/Home Repairs/{item}", f"Property & Home/Archive - 5635 Temple/Repairs/{item}", "Temple repair")

    # 9c. Utilities & Telecom
    add("Scanned Docs/Foothills Natural Gas", "Property & Home/Utilities & Telecom/Foothills Natural Gas", "Consolidate Utilities")
    add("Scanned Docs/Internet-TV Bills", "Property & Home/Utilities & Telecom/Internet & TV", "Consolidate Utilities")
    add("Scanned Docs/Cell Phone", "Property & Home/Utilities & Telecom/Cell Phone", "Consolidate Utilities")

    # ── 10. Receipts & Warranties ────────────────────────────────────────────
    add("Scanned Docs/Receipts", "Receipts & Warranties/By Vendor (Legacy)", "Keep existing vendor receipts intact")
    add("Scanned Docs/Memberships/Calgary Co-Op", "Receipts & Warranties/Memberships/Calgary Co-Op", "Consolidate Memberships")

    # ── 11. Taxes ────────────────────────────────────────────────────────────
    # Scanned Docs/Taxes stays in place; merge CRA (EI) under it
    add("Scanned Docs/CRA (EI)", "Taxes/CRA (EI)", "Consolidate CRA docs")

    # ── 12. Vehicles ─────────────────────────────────────────────────────────
    add("Scanned Docs/Vehicle Purchases/2023 Rav4", "Vehicles/2023 Toyota RAV4/Purchase", "Group RAV4 docs")
    add("Scanned Docs/Vehicle Repairs/Toyota Rav4", "Vehicles/2023 Toyota RAV4/Repairs", "Group RAV4 repairs")
    add("Scanned Docs/Vehicle Registry & Penalties/2025-09-06_Rear_ended", "Vehicles/2023 Toyota RAV4/2025-09-06_Rear_ended", "Group RAV4 incident")

    # Move loose RAV4 repair PDFs from Vehicle Repairs root into 2023 Toyota RAV4/Repairs
    vr_dir = SD / "Vehicle Repairs"
    if vr_dir.exists():
        for fp in sorted(vr_dir.iterdir()):
            if fp.is_file():
                if "rav4" in fp.name.lower():
                    add(f"Scanned Docs/Vehicle Repairs/{fp.name}", f"Vehicles/2023 Toyota RAV4/Repairs/{fp.name}", "Group RAV4 repair file")
                else:
                    add(f"Scanned Docs/Vehicle Repairs/{fp.name}", f"Vehicles/Sold Vehicles/Legacy Repairs/{fp.name}", "Older vehicle repair file")

    for old_car in ["1994 GMC K1500", "2005 Dodge", "2006 Sebring", "2007 Focus", "2009 Forester"]:
        add(f"Scanned Docs/Vehicle Purchases/{old_car}", f"Vehicles/Sold Vehicles/{old_car}", "Archive sold vehicle")

    add("Scanned Docs/Vehicle Registry & Penalties/Registry", "Vehicles/Registry & Tickets/Registry", "Consolidate Registry")
    add("Scanned Docs/Vehicle Registry & Penalties/Motor Vehicle Tickets", "Vehicles/Registry & Tickets/Motor Vehicle Tickets", "Consolidate Tickets")
    add("Scanned Docs/Vehicle Registry & Penalties/C-train Tickets", "Vehicles/Registry & Tickets/C-train Tickets", "Consolidate Tickets")
    add("Scanned Docs/Vehicle Registry & Penalties/Accident (Pedestrian(2009))", "Vehicles/Registry & Tickets/Accident (Pedestrian(2009))", "Consolidate Accidents")
    add("Scanned Docs/Vehicle Registry & Penalties/2017-05-22 S Horel License renewal.png", "Vehicles/Registry & Tickets/2017-05-22 S Horel License renewal.png", "Consolidate Registry")

    # ── 13. Unsorted / Stray Files for Review ────────────────────────────────
    add("Scanned Docs/20210830_031357238_iOS.png", "_Unsorted_To_Review/20210830_031357238_iOS.png", "Stray root scan")
    add("Home Projects/Pictures/Documents", "_Unsorted_To_Review/Old_Documents_Dump", "Misplaced Documents backup")

    return moves


def move_path(src: Path, dst: Path, skipped: list[dict]) -> list[dict]:
    """Move src to dst atomically via os.rename (never copy+rmtree on OneDrive).

    If dst is an existing dir and src is a dir, or if renaming a dir fails due to
    a locked file inside, recurse and rename children individually.
    """
    records: list[dict] = []
    if not src.exists():
        return records
    dst.parent.mkdir(parents=True, exist_ok=True)

    if src.is_dir():
        if not dst.exists():
            try:
                os.rename(src, dst)
                return [{"src": str(src), "dst": str(dst)}]
            except PermissionError:
                # Fall through to recursive per-child rename
                dst.mkdir(parents=True, exist_ok=True)
        for child in sorted(src.iterdir()):
            if child.name.startswith(".~lock."):
                continue
            records.extend(move_path(child, dst / child.name, skipped))
        try:
            src.rmdir()
        except OSError:
            pass
        return records

    # src is a file
    final_dst = dst
    if final_dst.exists():
        # If same name and same byte size already at destination, skip copying/renaming
        if final_dst.stat().st_size == src.stat().st_size:
            skipped.append({"src": str(src), "dst": str(final_dst), "reason": "already exists at destination (same size)"})
            return records
        stem = dst.stem
        suffix = dst.suffix
        idx = 1
        while final_dst.exists():
            final_dst = dst.with_name(f"{stem}_dup{idx}{suffix}")
            idx += 1
    try:
        os.rename(src, final_dst)
        records.append({"src": str(src), "dst": str(final_dst)})
    except PermissionError as e:
        skipped.append({"src": str(src), "dst": str(final_dst), "reason": f"locked/in-use: {e}"})
    return records


def prune_empty_dirs(candidates: list[Path]) -> list[str]:
    """Remove directories that are completely empty (no files anywhere inside)."""
    removed: list[str] = []
    for base in candidates:
        if not base.exists() or not base.is_dir():
            continue
        for dp, dns, fns in os.walk(base, topdown=False):
            p = Path(dp)
            try:
                if not any(p.iterdir()):
                    p.rmdir()
                    removed.append(str(p))
            except OSError:
                pass
    return removed


def do_rollback(log_path: Path) -> None:
    data = json.loads(log_path.read_text(encoding="utf-8"))
    moves = data.get("moves", [])
    print(f"Rolling back {len(moves)} moves from {log_path}...")
    for rec in reversed(moves):
        src = Path(rec["src"])
        dst = Path(rec["dst"])
        if dst.exists():
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(src))
            print(f"  RESTORED: {dst} -> {src}")
        else:
            print(f"  WARNING (missing): {dst}")
    print("Rollback complete.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Consolidate OneDrive document folders safely.")
    parser.add_argument("--apply", action="store_true", help="Actually perform the moves (default is dry-run).")
    parser.add_argument("--rollback", type=Path, help="Rollback using a previous migration log JSON.")
    args = parser.parse_args()

    if args.rollback:
        do_rollback(args.rollback)
        return 0

    moves = build_moves()
    print(f"Planned operations: {len(moves)}")
    for i, (src, dst, note) in enumerate(moves, 1):
        rel_src = src.relative_to(ONEDRIVE)
        rel_dst = dst.relative_to(ONEDRIVE)
        print(f"  {i:2d}. {rel_src}  ==>  {rel_dst}   [{note}]")

    if not args.apply:
        print("\nDRY-RUN ONLY. No files were moved. Re-run with --apply to execute.")
        return 0

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = LOGS_DIR / f"migration_log_{ts}.json"

    executed: list[dict] = []
    skipped: list[dict] = []
    for src, dst, note in moves:
        recs = move_path(src, dst, skipped)
        for r in recs:
            r["note"] = note
        executed.extend(recs)

    # Prune empty legacy folders
    prune_targets = [
        ONEDRIVE / "Financial",
        ONEDRIVE / "Work",
        ONEDRIVE / "Resumes",
        SD / "APEGA",
        SD / "County&City Correspondence",
        SD / "Home Purchase",
        SD / "Home Repairs",
        SD / "Medical",
        SD / "Memberships",
        SD / "Vehicle Purchases",
        SD / "Vehicle Registry & Penalties",
        SD / "Vehicle Repairs",
    ]
    removed_empty = prune_empty_dirs(prune_targets)

    log_file.write_text(
        json.dumps(
            {
                "timestamp": ts,
                "moves": executed,
                "skipped": skipped,
                "removed_empty_dirs": removed_empty,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nDONE! Executed {len(executed)} moves, skipped {len(skipped)}, pruned {len(removed_empty)} empty folders.")
    if skipped:
        print("Skipped items:")
        for s in skipped:
            print(f"  - {s['src']} ({s['reason']})")
    print(f"Rollback log saved to: {log_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
