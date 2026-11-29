# Document Scanner & Smart Filing Assistant

Fast local scanner + searchable OCR PDF builder + Approval UI built for tearing through a huge stack of physical documents into `OneDrive\Scanned Docs\`.

## Quick Start

```powershell
.\.venv\Scripts\python.exe run.py
```

Open **http://localhost:8765** in your browser.

## Daily Workflow (Shredding a Giant Stack)

1. **Scan a batch** (~15–30 sheets in your **Epson XP-7100** ADF):
   - Click **Scan ADF Duplex** (or **ADF Simplex** / **Flatbed**).
   - Blank backsides are automatically dropped, and pages are staged in `inbox/batch_YYYYMMDD_HHMMSS/`.
   - Leave the physical output stack in order next to your shredder.
2. **Ask Antigravity to review**:
   - Say **"review inbox"** in chat.
   - Antigravity inspects the staged scans + your live `OneDrive\Scanned Docs\` folders and writes `state/proposals.json` with:
     - Multi-page document grouping
     - `YYYY-MM-DD_Vendor_Description.pdf` filenames
     - Best matching OneDrive destination folder
     - Physical disposition verdict: **SHRED**, **KEEP TEMP** (6-yr CRA / warranty), or **KEEP PERMANENT**
3. **Approve & Shred**:
   - Click **↻ Refresh** in the UI.
   - Review each document (adjust folder/filename, rotate, split, or merge if needed) and hit **Approve & File** (`Ctrl+Enter`).
   - A compressed, Tesseract-OCR searchable PDF lands directly in OneDrive, and the banner tells you the exact physical page numbers to toss into the shredder or Keep binder.
   - Made a mistake? Click the **Filed** tab → **Undo**.
