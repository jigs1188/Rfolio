/** Real compiled PDF renderer: A4 scaling, text-aware SyncTeX double-click jump, pagination & fullscreen. */

import { $, api, state, toast } from "./api.js?v=5";

let pdfDoc = null;
let currentPage = 1;
let zoomMode = "fit"; // "fit" or numeric scale (e.g., 1.0, 1.25)
let lastPdfUrl = "";
let syncTexHandler = null;
let renderSeq = 0;
let activeLoadingTask = null;
const pageTextCache = {}; // pageNum -> { pageHeight, items: [{ str, x, yTop, w, h }] }

function ensurePdfJsWorker() {
  if (window.pdfjsLib && !window.pdfjsLib.GlobalWorkerOptions.workerSrc) {
    window.pdfjsLib.GlobalWorkerOptions.workerSrc =
      "https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js";
  }
}

export function setPdfLoading(isLoading) {
  $("pdfSkeleton").style.display = isLoading ? "block" : "none";
  if (isLoading) {
    $("pdfPagesContainer").style.display = "none";
    $("pdfEmptyState").style.display = "none";
  }
}

export function setCompileErrorBanner(show, summary = "") {
  const banner = $("pdfErrorBanner");
  banner.style.display = show ? "flex" : "none";
  if (summary) $("pdfErrorSummary").textContent = summary;
}

function getEffectiveScale(unscaledWidth = 612) {
  if (zoomMode !== "fit") return zoomMode;
  const stageWidth = Math.max(320, $("pdfStage").clientWidth - 48);
  return Math.min(1.8, stageWidth / unscaledWidth);
}

function updateControls() {
  const total = pdfDoc ? pdfDoc.numPages : 1;
  $("pageIndicator").textContent = `${currentPage} / ${total}`;
  $("btnPrevPage").disabled = !pdfDoc || currentPage <= 1;
  $("btnNextPage").disabled = !pdfDoc || currentPage >= total;
  $("zoomLabel").textContent = zoomMode === "fit" ? "Fit" : `${Math.round(zoomMode * 100)}%`;
}

function findClickedTextAt(pageNum, xPt, yPt) {
  const cached = pageTextCache[pageNum];
  if (!cached || !cached.items.length) return { clickedText: "", lineText: "" };

  // Find item under or nearest to (xPt, yPt)
  let best = null;
  let bestScore = Infinity;
  for (const it of cached.items) {
    if (!it.str.trim()) continue;
    const dx = xPt >= it.x && xPt <= it.x + it.w ? 0 : Math.min(Math.abs(xPt - it.x), Math.abs(xPt - (it.x + it.w)));
    const dy = yPt >= it.yTop && yPt <= it.yTop + it.h ? 0 : Math.min(Math.abs(yPt - it.yTop), Math.abs(yPt - (it.yTop + it.h)));
    const score = dy * 6 + dx;
    if (score < bestScore) {
      bestScore = score;
      best = it;
    }
  }
  if (!best || bestScore > 60) return { clickedText: "", lineText: "" };

  // Collect all text items on the same horizontal visual line for context
  const rowItems = cached.items
    .filter((it) => it.str.trim() && Math.abs(it.yTop - best.yTop) <= Math.max(6, best.h * 0.7))
    .sort((a, b) => a.x - b.x);
  const lineText = rowItems.map((it) => it.str).join(" ").replace(/\s+/g, " ").trim();
  return { clickedText: best.str.trim(), lineText };
}

async function handleCanvasDblClick(e, pageNum, scale, card) {
  if (!state.project) return;
  const rect = card.getBoundingClientRect();
  const xPt = (e.clientX - rect.left) / scale;
  const yPt = (e.clientY - rect.top) / scale;
  const { clickedText, lineText } = findClickedTextAt(pageNum, xPt, yPt);

  const ripple = document.createElement("span");
  ripple.className = "synctex-ripple";
  ripple.style.left = `${e.clientX - rect.left}px`;
  ripple.style.top = `${e.clientY - rect.top}px`;
  card.appendChild(ripple);
  setTimeout(() => ripple.remove(), 650);

  try {
    const res = await api(`/api/projects/${state.project.id}/synctex`, {
      method: "POST",
      body: JSON.stringify({ page: pageNum, xPt, yPt, clickedText, lineText }),
    });
    if (res.match && syncTexHandler) {
      syncTexHandler(res.match.file, res.match.line);
    } else {
      toast("Could not locate that text in LaTeX source.", "info");
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function renderAllPages(seq = ++renderSeq) {
  const container = $("pdfPagesContainer");
  container.textContent = "";
  if (!pdfDoc) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  for (let pageNum = 1; pageNum <= pdfDoc.numPages; pageNum++) {
    if (seq !== renderSeq) return;
    const page = await pdfDoc.getPage(pageNum);
    if (seq !== renderSeq) return;
    const unscaled = page.getViewport({ scale: 1.0 });
    const scale = getEffectiveScale(unscaled.width);
    const viewport = page.getViewport({ scale });

    // Cache unscaled PDF-point text boxes for accurate double-click matching
    if (!pageTextCache[pageNum]) {
      const tc = await page.getTextContent();
      if (seq !== renderSeq) return;
      const items = tc.items.map((it) => {
        const tx = it.transform; // [a, b, c, d, x, y_bottom]
        const h = Math.max(8, Math.hypot(tx[2], tx[3]) || it.height || 10);
        const yTop = unscaled.height - tx[5] - h;
        return { str: it.str || "", x: tx[4], yTop, w: it.width || 10, h };
      });
      pageTextCache[pageNum] = { pageHeight: unscaled.height, items };
    }

    if (seq !== renderSeq) return;
    const card = document.createElement("div");
    card.className = "pdf-page-card";
    card.dataset.page = String(pageNum);

    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${Math.floor(viewport.width)}px`;
    canvas.style.height = `${Math.floor(viewport.height)}px`;

    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    card.appendChild(canvas);
    card.addEventListener("dblclick", (e) => handleCanvasDblClick(e, pageNum, scale, card));
    container.appendChild(card);

    await page.render({ canvasContext: ctx, viewport }).promise;
    if (seq !== renderSeq) return;
  }
  updateControls();
}

export async function renderPdfFromUrl(url) {
  const seq = ++renderSeq;
  if (activeLoadingTask) {
    try {
      activeLoadingTask.destroy();
    } catch {
      /* ignore */
    }
    activeLoadingTask = null;
  }
  setPdfLoading(false);
  Object.keys(pageTextCache).forEach((k) => delete pageTextCache[k]);
  if (!url) {
    pdfDoc = null;
    $("pdfPagesContainer").textContent = "";
    $("pdfPagesContainer").style.display = "none";
    $("pdfIframeFallback").style.display = "none";
    $("pdfEmptyState").style.display = "block";
    updateControls();
    return;
  }

  lastPdfUrl = url;
  ensurePdfJsWorker();
  $("pdfEmptyState").style.display = "none";

  if (!window.pdfjsLib) {
    $("pdfPagesContainer").style.display = "none";
    $("pdfIframeFallback").style.display = "block";
    $("pdfIframeFallback").src = url;
    return;
  }

  try {
    $("pdfIframeFallback").style.display = "none";
    $("pdfPagesContainer").style.display = "flex";
    const loadingTask = window.pdfjsLib.getDocument({ url });
    activeLoadingTask = loadingTask;
    const loadedDoc = await loadingTask.promise;
    if (seq !== renderSeq) {
      try {
        loadedDoc.destroy?.();
      } catch {
        /* ignore */
      }
      return;
    }
    pdfDoc = loadedDoc;
    activeLoadingTask = null;
    currentPage = Math.min(currentPage, pdfDoc.numPages) || 1;
    await renderAllPages(seq);
  } catch {
    if (seq !== renderSeq) return;
    $("pdfPagesContainer").style.display = "none";
    $("pdfIframeFallback").style.display = "block";
    $("pdfIframeFallback").src = url;
  }
}

export function initPdfControls({ onSyncTexJump } = {}) {
  syncTexHandler = onSyncTexJump || null;

  $("btnPrevPage").addEventListener("click", () => {
    if (!pdfDoc || currentPage <= 1) return;
    currentPage -= 1;
    const card = document.querySelector(`.pdf-page-card[data-page="${currentPage}"]`);
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    updateControls();
  });

  $("btnNextPage").addEventListener("click", () => {
    if (!pdfDoc || currentPage >= pdfDoc.numPages) return;
    currentPage += 1;
    const card = document.querySelector(`.pdf-page-card[data-page="${currentPage}"]`);
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    updateControls();
  });

  $("btnZoomIn").addEventListener("click", () => {
    const base = zoomMode === "fit" ? getEffectiveScale() : zoomMode;
    zoomMode = Math.min(3.0, +(base + 0.15).toFixed(2));
    renderAllPages();
  });

  $("btnZoomOut").addEventListener("click", () => {
    const base = zoomMode === "fit" ? getEffectiveScale() : zoomMode;
    zoomMode = Math.max(0.4, +(base - 0.15).toFixed(2));
    renderAllPages();
  });

  $("btnZoomFit").addEventListener("click", () => {
    zoomMode = zoomMode === "fit" ? 1.0 : "fit";
    renderAllPages();
  });

  $("btnFullscreenPdf").addEventListener("click", () => {
    $("pdfPane").classList.toggle("fullscreen");
    if (lastPdfUrl) setTimeout(() => renderAllPages(), 80);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("pdfPane").classList.contains("fullscreen")) {
      $("pdfPane").classList.remove("fullscreen");
      setTimeout(() => renderAllPages(), 80);
    }
  });
}

export async function renderThumbnailCanvas(pdfUrl, canvas) {
  ensurePdfJsWorker();
  if (!window.pdfjsLib) return false;
  try {
    const doc = await window.pdfjsLib.getDocument({ url: pdfUrl }).promise;
    const page = await doc.getPage(1);
    const vp1 = page.getViewport({ scale: 1.0 });
    const scale = 320 / vp1.width;
    const viewport = page.getViewport({ scale });
    canvas.width = Math.floor(viewport.width);
    canvas.height = Math.floor(viewport.height);
    const ctx = canvas.getContext("2d");
    await page.render({ canvasContext: ctx, viewport }).promise;
    return true;
  } catch {
    return false;
  }
}
