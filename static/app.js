let appStatus = { onedrive_root: "", categories: [], tesseract_available: false };
let proposals = [];
let historyItems = [];
let selectedId = null;
let selectedPageIdx = 0;
let activeTab = "queue";
let imgCacheBust = Date.now();

function showToast(msg, type = "") {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = `toast show ${type}`;
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { el.className = "toast"; }, 4000);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function dispMeta(disp) {
  switch (disp) {
    case "SHRED":
      return { icon: "🗑️", label: "SHRED AFTER FILING", short: "SHRED" };
    case "KEEP_TEMP":
      return { icon: "📦", label: "KEEP PHYSICAL (TEMP)", short: "KEEP TEMP" };
    case "KEEP_PERMANENT":
      return { icon: "🔒", label: "KEEP PERMANENT ORIGINAL", short: "KEEP PERM" };
    default:
      return { icon: "✨", label: "UNREVIEWED", short: "UNREVIEWED" };
  }
}

function formatPhysicalRange(pages) {
  if (!pages || !pages.length) return "";
  const nums = pages.map(p => p.physical_page).filter(Boolean);
  if (!nums.length) return `${pages.length} page(s)`;
  const min = Math.min(...nums), max = Math.max(...nums);
  const batch = pages[0].batch_id;
  return min === max ? `${batch} • Physical Page #${min}` : `${batch} • Physical Pages #${min}–#${max}`;
}

async function loadStatus() {
  appStatus = await api("/api/status");
  const pill = document.getElementById("ocrPill");
  if (appStatus.tesseract_available) {
    pill.textContent = "OCR: Tesseract ✓";
    pill.className = "pill ok";
  } else {
    pill.textContent = "OCR: Unavailable";
    pill.className = "pill warn";
  }
  const dl = document.getElementById("folderList");
  dl.innerHTML = appStatus.categories.map(c => `<option value="${c}"></option>`).join("");
}

async function loadScanners() {
  const sel = document.getElementById("scannerSelect");
  const data = await api("/api/scanners");
  if (!data.scanners || !data.scanners.length) {
    sel.innerHTML = `<option value="">No WIA scanner detected</option>`;
    return;
  }
  sel.innerHTML = data.scanners.map(s =>
    `<option value="${s.id}" ${s.default ? "selected" : ""}>${s.name} (${s.transport})</option>`
  ).join("");
}

async function refreshAll() {
  const [pData, hData] = await Promise.all([api("/api/proposals"), api("/api/history")]);
  proposals = pData.proposals || [];
  historyItems = hData.history || [];

  document.getElementById("queueCount").textContent = proposals.length;
  document.getElementById("historyCount").textContent = historyItems.filter(h => !h.undone).length;

  if (!proposals.find(p => p.id === selectedId)) {
    selectedId = proposals.length ? proposals[0].id : null;
    selectedPageIdx = 0;
  }
  renderQueue();
  renderHistory();
  renderCurrent();
}

function switchTab(tab) {
  activeTab = tab;
  document.getElementById("tabQueue").classList.toggle("active", tab === "queue");
  document.getElementById("tabHistory").classList.toggle("active", tab === "history");
  document.getElementById("queueList").style.display = tab === "queue" ? "flex" : "none";
  document.getElementById("historyList").style.display = tab === "history" ? "flex" : "none";
}

function renderQueue() {
  const el = document.getElementById("queueList");
  if (!proposals.length) {
    el.innerHTML = `<div style="color:var(--muted);padding:16px;text-align:center;font-size:12px;">No pending documents.</div>`;
    return;
  }
  el.innerHTML = proposals.map(p => {
    const dm = dispMeta(p.disposition);
    const cls = p.id === selectedId ? "q-card selected" : "q-card";
    return `
      <div class="${cls}" onclick="selectProposal('${p.id}')">
        <div class="q-card-top">
          <span class="badge badge-${p.disposition || 'UNREVIEWED'}">${dm.icon} ${dm.short}</span>
          <span style="font-size:11px;color:var(--muted);">${p.pages.length}p</span>
        </div>
        <div class="q-title" title="${escapeHtml(p.filename)}">${escapeHtml(p.title || p.filename)}</div>
        <div class="q-meta">${escapeHtml(p.folder || "(choose folder)")}</div>
      </div>
    `;
  }).join("");
}

function renderHistory() {
  const el = document.getElementById("historyList");
  if (!historyItems.length) {
    el.innerHTML = `<div style="color:var(--muted);padding:16px;text-align:center;font-size:12px;">Nothing filed yet.</div>`;
    return;
  }
  el.innerHTML = historyItems.map(h => `
    <div class="q-card" style="cursor:default;opacity:${h.undone ? 0.5 : 1}">
      <div class="q-card-top">
        <span style="font-size:11px;color:var(--muted);">${h.pdf.size_kb} KB • ${h.pdf.pages}p ${h.pdf.ocr_applied ? "• OCR✓" : ""}</span>
        ${h.undone
          ? `<span style="font-size:11px;color:var(--muted);">Undone</span>`
          : `<button style="padding:2px 7px;font-size:11px;" onclick="undoFiled('${h.archive_id}')">Undo</button>`
        }
      </div>
      <div class="q-title" title="${escapeHtml(h.filename)}">${escapeHtml(h.filename)}</div>
      <div class="q-meta">${escapeHtml(h.folder || "Scanned Docs")}</div>
    </div>
  `).join("");
}

function selectProposal(id) {
  selectedId = id;
  selectedPageIdx = 0;
  renderQueue();
  renderCurrent();
}

function selectPage(idx) {
  selectedPageIdx = idx;
  renderCurrent();
}

function getCurrent() {
  return proposals.find(p => p.id === selectedId) || null;
}

function renderCurrent() {
  const prop = getCurrent();
  const stage = document.getElementById("viewerStage");
  const thumbs = document.getElementById("thumbsBar");
  const insp = document.getElementById("inspector");
  const pageInfo = document.getElementById("pageInfo");

  const hasProp = Boolean(prop && prop.pages && prop.pages.length);
  document.getElementById("btnAutoCrop").disabled = !hasProp;
  document.getElementById("btnRotL").disabled = !hasProp;
  document.getElementById("btnRotR").disabled = !hasProp;
  document.getElementById("btnDelPage").disabled = !hasProp;
  document.getElementById("btnSplit").disabled = !hasProp || selectedPageIdx === 0;

  if (!hasProp) {
    pageInfo.textContent = "No document selected";
    stage.innerHTML = `
      <div class="empty-state">
        <h2>Inbox is clear!</h2>
        <p>Load a stack into your <strong>Epson XP-7100</strong> and click <strong>Scan ADF Duplex</strong>, or drop existing files with <strong>Import Files</strong>.</p>
        <p style="font-size:12px;">Once scanned, tell Antigravity <code>review inbox</code> and hit <strong>↻ Refresh</strong> for smart grouping, naming, and Shred/Keep verdicts.</p>
      </div>`;
    thumbs.innerHTML = "";
    insp.innerHTML = `<div class="empty-state" style="padding:12px;"><p>Select a document from the queue to review, edit, and file to OneDrive.</p></div>`;
    return;
  }

  if (selectedPageIdx >= prop.pages.length) selectedPageIdx = prop.pages.length - 1;
  const page = prop.pages[selectedPageIdx];
  const imgUrl = `/api/image/${encodeURIComponent(page.batch_id)}/${encodeURIComponent(page.filename)}?v=${imgCacheBust}`;
  const rot = page.rotation || 0;

  pageInfo.textContent = `Page ${selectedPageIdx + 1} of ${prop.pages.length}  •  Physical #${page.physical_page}  (${page.batch_id})`;
  stage.innerHTML = `<img src="${imgUrl}" style="transform:rotate(${rot}deg)" alt="Page preview" />`;

  thumbs.innerHTML = prop.pages.map((p, i) => {
    const u = `/api/image/${encodeURIComponent(p.batch_id)}/${encodeURIComponent(p.filename)}?v=${imgCacheBust}`;
    return `
      <div class="thumb ${i === selectedPageIdx ? "active" : ""}" onclick="selectPage(${i})">
        <img src="${u}" style="transform:rotate(${p.rotation || 0}deg)" />
        <div class="thumb-label">P${i + 1} (#${p.physical_page})</div>
      </div>
    `;
  }).join("");

  const dm = dispMeta(prop.disposition);
  const idx = proposals.findIndex(p => p.id === prop.id);
  const canMergeNext = idx >= 0 && idx + 1 < proposals.length;

  insp.innerHTML = `
    <div class="disp-banner ${prop.disposition || 'UNREVIEWED'}">
      <div class="disp-title">${dm.icon} ${dm.label}</div>
      <div class="disp-phys">${escapeHtml(formatPhysicalRange(prop.pages))}</div>
      <div class="disp-reason">${escapeHtml(prop.disposition_reason || "")}</div>
    </div>

    ${prop.summary ? `<div style="font-size:12px;color:var(--muted);line-height:1.45;">${escapeHtml(prop.summary)}</div>` : ""}

    <div class="field">
      <label>Destination Folder (inside OneDrive\\Scanned Docs)</label>
      <input type="text" id="fldFolder" list="folderList" value="${escapeAttr(prop.folder || "")}" placeholder="e.g. Taxes/2025 or Property & Home/Sundre Acreage" oninput="updatePathPreview()" />
    </div>

    <div class="field">
      <label>Filename (.pdf)</label>
      <textarea id="fldFilename" rows="2" placeholder="YYYY-MM-DD_Vendor_Description.pdf" oninput="updatePathPreview()">${escapeHtml(prop.filename || "")}</textarea>
    </div>

    <div class="field">
      <label>Physical Disposition</label>
      <select id="fldDisp">
        <option value="SHRED" ${prop.disposition === "SHRED" ? "selected" : ""}>🗑️ SHRED after filing</option>
        <option value="KEEP_TEMP" ${prop.disposition === "KEEP_TEMP" ? "selected" : ""}>📦 KEEP TEMP (tax / warranty)</option>
        <option value="KEEP_PERMANENT" ${prop.disposition === "KEEP_PERMANENT" ? "selected" : ""}>🔒 KEEP PERMANENT original</option>
        <option value="UNREVIEWED" ${!prop.disposition || prop.disposition === "UNREVIEWED" ? "selected" : ""}>✨ UNREVIEWED</option>
      </select>
    </div>

    <div class="path-preview" id="pathPreview"></div>

    <label class="chk" style="margin-top:2px;">
      <input type="checkbox" id="fldOcr" ${appStatus.tesseract_available ? "checked" : "disabled"} />
      Embed searchable OCR text layer (Tesseract)
    </label>

    <div class="actions-stack">
      <button class="primary btn-approve" id="btnApprove" onclick="approveCurrent()">✓ Approve &amp; File to OneDrive</button>
      <div class="actions-row">
        <button onclick="mergeNext()" ${canMergeNext ? "" : "disabled"}>⤵ Merge w/ Next</button>
        <button class="danger" onclick="discardCurrent()">Discard Doc</button>
      </div>
    </div>
  `;
  updatePathPreview();
}

function updatePathPreview() {
  const el = document.getElementById("pathPreview");
  if (!el) return;
  const folder = (document.getElementById("fldFolder")?.value || "").trim().replace(/\//g, "\\");
  let fname = (document.getElementById("fldFilename")?.value || "Scanned_Document.pdf").trim().replace(/\r?\n/g, "");
  if (fname && !fname.toLowerCase().endsWith(".pdf")) fname += ".pdf";
  const base = appStatus.onedrive_root || "OneDrive\\Scanned Docs";
  el.innerHTML = folder
    ? `<span>${escapeHtml(base)}\\</span><span class="p-folder">${escapeHtml(folder)}\\</span><br/><span class="p-file">${escapeHtml(fname)}</span>`
    : `<span>${escapeHtml(base)}\\</span><br/><span class="p-file">${escapeHtml(fname)}</span>`;
}

async function autoCropCurrent() {
  const prop = getCurrent();
  if (!prop) return;
  const btn = document.getElementById("btnAutoCrop");
  btn.disabled = true;
  showToast("Auto-straightening & cropping…");
  try {
    const res = await api(`/api/proposals/${prop.id}/auto-crop`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_index: selectedPageIdx }),
    });
    imgCacheBust = Date.now();
    const r = res.result || {};
    showToast(r.modified ? `Straightened (${r.deskew_deg}°, flip ${r.orient_flip_deg}°) & cropped!` : (r.reason || "No change needed"), "ok");
    await refreshAll();
  } catch (e) {
    showToast(e.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function triggerScan(mode) {
  const btns = ["btnScanDuplex", "btnScanSimplex", "btnScanFlatbed", "btnScanCombo"].map(id => document.getElementById(id));
  btns.forEach(b => b.disabled = true);
  showToast(`Scanning (${mode})… please wait`, "");
  try {
    const res = await api("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        device_id: document.getElementById("scannerSelect").value || null,
        mode,
        dpi: parseInt(document.getElementById("dpiSelect").value, 10),
        color: document.getElementById("colorChk").checked,
        drop_blanks: document.getElementById("blankChk").checked,
      }),
    });
    const b = res.batch;
    const dropped = (b.blanks_dropped || []).length;
    showToast(`Scanned ${b.pages.length} page(s)${dropped ? ` (${dropped} blank dropped)` : ""}!`, "ok");
    await refreshAll();
  } catch (e) {
    showToast(e.message, "err");
  } finally {
    btns.forEach(b => b.disabled = false);
  }
}

document.getElementById("importInput").addEventListener("change", async (ev) => {
  const files = ev.target.files;
  if (!files || !files.length) return;
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  showToast(`Importing ${files.length} file(s)…`);
  try {
    const res = await api("/api/import", { method: "POST", body: fd });
    showToast(`Imported ${res.batch.pages.length} page(s)!`, "ok");
    await refreshAll();
  } catch (e) {
    showToast(e.message, "err");
  } finally {
    ev.target.value = "";
  }
});

async function rotateCurrent(delta) {
  const prop = getCurrent();
  if (!prop) return;
  await api(`/api/proposals/${prop.id}/rotate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ page_index: selectedPageIdx, delta }),
  });
  await refreshAll();
}

async function deleteCurrentPage() {
  const prop = getCurrent();
  if (!prop) return;
  await api(`/api/proposals/${prop.id}/pages/${selectedPageIdx}`, { method: "DELETE" });
  showToast("Page deleted", "ok");
  await refreshAll();
}

async function splitCurrent() {
  const prop = getCurrent();
  if (!prop || selectedPageIdx === 0) return;
  await api(`/api/proposals/${prop.id}/split`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ split_at_index: selectedPageIdx }),
  });
  showToast("Split into two documents", "ok");
  await refreshAll();
}

async function mergeNext() {
  const prop = getCurrent();
  if (!prop) return;
  await api(`/api/proposals/${prop.id}/merge-next`, { method: "POST" });
  showToast("Merged with next document", "ok");
  await refreshAll();
}

async function discardCurrent() {
  const prop = getCurrent();
  if (!prop) return;
  if (!confirm(`Discard "${prop.title || prop.filename}" and delete its ${prop.pages.length} staged page(s)?`)) return;
  await api(`/api/proposals/${prop.id}`, { method: "DELETE" });
  showToast("Document discarded", "ok");
  await refreshAll();
}

async function approveCurrent() {
  const prop = getCurrent();
  if (!prop) return;
  const btn = document.getElementById("btnApprove");
  btn.disabled = true;
  btn.textContent = "Building PDF & Filing…";
  try {
    const res = await api(`/api/proposals/${prop.id}/approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: document.getElementById("fldFolder").value,
        filename: document.getElementById("fldFilename").value.replace(/\r?\n/g, "").trim(),
        disposition: document.getElementById("fldDisp").value,
        enable_ocr: document.getElementById("fldOcr").checked,
      }),
    });
    const pdf = res.filed.pdf;
    showToast(`Filed ${res.filed.filename} (${pdf.size_kb} KB${pdf.ocr_applied ? ", OCR ✓" : ""})`, "ok");
    await refreshAll();
  } catch (e) {
    showToast(e.message, "err");
    btn.disabled = false;
    btn.textContent = "✓ Approve & File to OneDrive";
  }
}

async function undoFiled(archiveId) {
  try {
    await api(`/api/history/${archiveId}/undo`, { method: "POST" });
    showToast("Undone — PDF removed & restored to Review Queue", "ok");
    switchTab("queue");
    await refreshAll();
  } catch (e) {
    showToast(e.message, "err");
  }
}

// Keyboard shortcuts (Ctrl+Enter = Approve, Left/Right arrows = change page)
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey && e.key === "Enter") {
    e.preventDefault();
    approveCurrent();
  } else if (document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "SELECT") {
    const prop = getCurrent();
    if (!prop) return;
    if (e.key === "ArrowRight" && selectedPageIdx + 1 < prop.pages.length) {
      selectPage(selectedPageIdx + 1);
    } else if (e.key === "ArrowLeft" && selectedPageIdx > 0) {
      selectPage(selectedPageIdx - 1);
    } else if (e.key.toLowerCase() === "r") {
      rotateCurrent(90);
    } else if (e.key.toLowerCase() === "l") {
      rotateCurrent(-90);
    }
  }
});

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function escapeAttr(s) { return escapeHtml(s); }

(async () => {
  await Promise.all([loadStatus(), loadScanners()]);
  await refreshAll();
})();
