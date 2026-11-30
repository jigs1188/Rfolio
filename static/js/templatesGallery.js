/** Editorial Resume Template Gallery (matching Image #3) + Landing preview cards. */

import { $, api, state, toast } from "./api.js?v=5";
import { renderThumbnailCanvas } from "./pdfViewer.js?v=2";

let activeCategory = "All";
let olPage = 0;
let olTotalPages = 1;
let previewedTemplate = null;
const TINTS = ["blush", "sage", "lavender"];

const isSafeHttpUrl = (val) => typeof val === "string" && /^https?:\/\//i.test(val.trim());
const isSafeImageUrl = (val) => {
  if (typeof val !== "string") return false;
  const trimmed = val.trim().replace(/\s+/g, "");
  return /^https?:\/\//i.test(trimmed) || /^data:image\/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$/i.test(trimmed);
};

// Bounded async queue (max 3 concurrent) for upgrading community thumbnails to crisp PDF.js canvases
const thumbQueue = [];
let activeThumbWorkers = 0;
let thumbObserver = null;

function enqueuePdfThumbUpgrade(thumbEl, pdfUrl) {
  if (!thumbEl || !pdfUrl) return;
  const runJob = () => {
    if (!thumbEl.isConnected) return;
    activeThumbWorkers += 1;
    const canvas = document.createElement("canvas");
    renderThumbnailCanvas(pdfUrl, canvas)
      .then((ok) => {
        if (ok && thumbEl.isConnected) {
          thumbEl.textContent = "";
          thumbEl.appendChild(canvas);
        }
      })
      .finally(() => {
        activeThumbWorkers -= 1;
        if (thumbQueue.length) {
          const next = thumbQueue.shift();
          next();
        }
      });
  };
  const schedule = () => {
    if (activeThumbWorkers < 3) runJob();
    else thumbQueue.push(runJob);
  };
  if ("IntersectionObserver" in window) {
    if (!thumbObserver) {
      thumbObserver = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (entry.isIntersecting) {
              thumbObserver.unobserve(entry.target);
              const fn = entry.target._rfolioStartThumb;
              if (fn) {
                delete entry.target._rfolioStartThumb;
                fn();
              }
            }
          }
        },
        { rootMargin: "200px" }
      );
    }
    thumbEl._rfolioStartThumb = schedule;
    thumbObserver.observe(thumbEl);
  } else {
    schedule();
  }
}

function buildThumbNode(t, tint) {
  const wrap = document.createElement("div");
  wrap.className = `tpl-thumb ${tint}`;
  if (t.hasPreviewPdf) {
    const canvas = document.createElement("canvas");
    wrap.appendChild(canvas);
    renderThumbnailCanvas(`/api/templates/${encodeURIComponent(t.slug)}/pdf`, canvas);
  } else if (isSafeImageUrl(t.previewImage)) {
    const img = document.createElement("img");
    img.src = t.previewImage.trim().replace(/\s+/g, "");
    img.alt = t.name || "Resume template";
    wrap.appendChild(img);
  } else {
    const ph = document.createElement("span");
    ph.className = "muted-sm";
    ph.textContent = "LaTeX";
    wrap.appendChild(ph);
  }
  return wrap;
}

export function renderLandingTemplateCards(onSelectProject) {
  const host = $("landTemplateCards");
  if (!host) return;
  host.textContent = "";
  const picks = state.templates.slice(0, 3);
  picks.forEach((t, idx) => {
    const tint = TINTS[idx % TINTS.length];
    const card = document.createElement("div");
    card.className = "tpl-card";

    const info = document.createElement("div");
    info.className = "tpl-info";
    const titleEl = document.createElement("div");
    titleEl.className = "tpl-title";
    titleEl.textContent = t.name || "Template";
    const descEl = document.createElement("div");
    descEl.className = "tpl-desc";
    descEl.textContent = t.description || t.category || "LaTeX template";

    const actions = document.createElement("div");
    actions.className = "tpl-actions";
    const badge = document.createElement("span");
    badge.className = "badge-ats";
    badge.textContent = t.atsFriendly ? "ATS READY" : "MODERN CV";
    const useBtn = document.createElement("button");
    useBtn.className = "btn-link";
    useBtn.type = "button";
    useBtn.textContent = "Use template →";
    useBtn.addEventListener("click", () => applyCuratedTemplate(t, onSelectProject));

    actions.append(badge, useBtn);
    info.append(titleEl, descEl, actions);
    card.append(buildThumbNode(t, tint), info);
    host.appendChild(card);
  });
}

export function renderCuratedTemplates(onSelectProject) {
  const grid = $("curatedGrid");
  grid.textContent = "";
  const filtered = state.templates.filter(
    (t) => activeCategory === "All" || (t.category || "Software Engineer") === activeCategory
  );

  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "muted-sm";
    empty.textContent = "No templates in this category.";
    grid.appendChild(empty);
    return;
  }

  filtered.forEach((t, idx) => {
    const tint = TINTS[idx % TINTS.length];
    const card = document.createElement("div");
    card.className = "tpl-card";

    const info = document.createElement("div");
    info.className = "tpl-info";
    const titleEl = document.createElement("div");
    titleEl.className = "tpl-title";
    titleEl.textContent = t.name || "Template";
    const descEl = document.createElement("div");
    descEl.className = "tpl-desc";
    descEl.textContent = t.description || `Class: ${t.documentClass || "article"}`;

    const actions = document.createElement("div");
    actions.className = "tpl-actions";
    const badge = document.createElement("span");
    badge.className = "badge-ats";
    badge.textContent = t.atsFriendly ? "ATS READY" : "TWO-COLUMN";

    const btnGroup = document.createElement("div");
    btnGroup.style.cssText = "display:flex; gap:6px;";
    const prevBtn = document.createElement("button");
    prevBtn.className = "btn-outline btn-xs";
    prevBtn.type = "button";
    prevBtn.textContent = "Preview";
    prevBtn.addEventListener("click", () => {
      previewedTemplate = { kind: "curated", template: t };
      $("tplPreviewTitle").textContent = t.name;
      $("tplPreviewMeta").textContent = `${t.category || "Resume"} · ${t.atsFriendly ? "ATS-Ready" : "Visual Layout"}`;
      $("tplPreviewFrame").src = t.hasPreviewPdf
        ? `/api/templates/${encodeURIComponent(t.slug)}/pdf`
        : isSafeHttpUrl(t.pdfUrl) ? t.pdfUrl : "about:blank";
      $("tplPreviewModal").classList.add("open");
    });

    const applyBtn = document.createElement("button");
    applyBtn.className = "btn-ink btn-xs";
    applyBtn.type = "button";
    applyBtn.textContent = "Use";
    applyBtn.addEventListener("click", () => applyCuratedTemplate(t, onSelectProject));

    btnGroup.append(prevBtn, applyBtn);
    actions.append(badge, btnGroup);
    info.append(titleEl, descEl, actions);
    card.append(buildThumbNode(t, tint), info);
    grid.appendChild(card);
  });
}

async function applyCuratedTemplate(t, onSelectProject) {
  const res = await api("/api/projects", {
    method: "POST",
    body: JSON.stringify({ templateSlug: t.slug, name: t.name }),
  });
  $("tplPreviewModal").classList.remove("open");
  await onSelectProject(res.project.id);
  toast(`Applied template: ${t.name}`, "ok");
}

async function searchCommunity(page = 0, onSelectProject) {
  olPage = page;
  const q = $("olSearchInput").value.trim();
  $("olSearchMeta").textContent = "Searching 700+ Overleaf CV templates...";
  const grid = $("olGrid");
  grid.innerHTML = "";
  try {
    const data = await api(`/api/overleaf/search?q=${encodeURIComponent(q)}&page=${page}`);
    olTotalPages = data.nbPages || 1;
    $("olSearchMeta").textContent = `Showing ${data.items.length} of ${data.total} templates (Page ${data.page + 1} / ${olTotalPages})`;
    data.items.forEach((item, idx) => {
      const tint = TINTS[idx % TINTS.length];
      const card = document.createElement("div");
      card.className = "tpl-card";

      const thumb = document.createElement("div");
      thumb.className = `tpl-thumb ${tint}`;
      if (isSafeImageUrl(item.imageUrl)) {
        const img = document.createElement("img");
        img.src = item.imageUrl.trim().replace(/\s+/g, "");
        img.alt = item.title || "Resume template";
        img.loading = "lazy";
        thumb.appendChild(img);
      } else {
        const ph = document.createElement("span");
        ph.className = "muted-sm";
        ph.textContent = "LaTeX CV";
        thumb.appendChild(ph);
      }
      if (isSafeHttpUrl(item.pdfUrl)) {
        enqueuePdfThumbUpgrade(thumb, `/api/overleaf/pdf?url=${encodeURIComponent(item.pdfUrl)}`);
      }

      const info = document.createElement("div");
      info.className = "tpl-info";
      const titleEl = document.createElement("div");
      titleEl.className = "tpl-title";
      titleEl.textContent = item.title || "Untitled Template";
      const descEl = document.createElement("div");
      descEl.className = "tpl-desc";
      descEl.textContent = `By ${item.author || "Contributor"}`;

      const actions = document.createElement("div");
      actions.className = "tpl-actions";
      if (isSafeHttpUrl(item.pdfUrl)) {
        const prevBtn = document.createElement("button");
        prevBtn.className = "btn-outline btn-xs";
        prevBtn.type = "button";
        prevBtn.textContent = "Preview";
        prevBtn.addEventListener("click", () => {
          previewedTemplate = { kind: "online", item };
          $("tplPreviewTitle").textContent = item.title || "Resume Template";
          $("tplPreviewMeta").textContent = `By ${item.author || "Contributor"} · Community LaTeX CV`;
          $("tplPreviewFrame").src = `/api/overleaf/pdf?url=${encodeURIComponent(item.pdfUrl)}`;
          $("tplPreviewModal").classList.add("open");
        });
        actions.appendChild(prevBtn);
      }
      const importBtn = document.createElement("button");
      importBtn.className = "btn-ink btn-xs";
      importBtn.type = "button";
      importBtn.textContent = "Import & Use";
      actions.appendChild(importBtn);

      info.append(titleEl, descEl, actions);
      card.append(thumb, info);
      importBtn.addEventListener("click", async (e) => {
        e.target.disabled = true;
        e.target.textContent = "Importing...";
        try {
          const res = await api("/api/overleaf/import", {
            method: "POST",
            body: JSON.stringify({ url: item.url }),
          });
          await onSelectProject(res.project.id, res.compile);
          toast(`Imported ${res.project.name}`, "ok");
        } catch (err) {
          toast(err.message, "err");
          e.target.disabled = false;
          e.target.textContent = "Import & Use";
        }
      });
      grid.appendChild(card);
    });
  } catch (err) {
    $("olSearchMeta").textContent = "Search failed: " + err.message;
  }
}

export function initTemplatesGallery(onSelectProject) {
  document.querySelectorAll(".gal-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll(".gal-pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      $("curatedTemplatesSection").style.display = "block";
      $("communityTemplatesSection").style.display = "none";
      $("importUrlSection").style.display = "none";
      activeCategory = pill.dataset.cat;
      renderCuratedTemplates(onSelectProject);
    });
  });

  $("btnGalleryCommunity").addEventListener("click", () => {
    $("curatedTemplatesSection").style.display = "none";
    $("importUrlSection").style.display = "none";
    $("communityTemplatesSection").style.display = "flex";
    if (!$("olGrid").children.length) searchCommunity(0, onSelectProject);
  });

  $("btnGalleryImportUrl").addEventListener("click", () => {
    $("curatedTemplatesSection").style.display = "none";
    $("communityTemplatesSection").style.display = "none";
    $("importUrlSection").style.display = "flex";
  });

  $("btnOlSearch").addEventListener("click", () => searchCommunity(0, onSelectProject));
  $("olSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") searchCommunity(0, onSelectProject);
  });
  $("btnOlPrev").addEventListener("click", () => {
    if (olPage > 0) searchCommunity(olPage - 1, onSelectProject);
  });
  $("btnOlNext").addEventListener("click", () => {
    if (olPage + 1 < olTotalPages) searchCommunity(olPage + 1, onSelectProject);
  });

  $("btnOlImport").addEventListener("click", async () => {
    const url = $("olImportUrl").value.trim();
    if (!url) return;
    try {
      const res = await api("/api/overleaf/import", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      await onSelectProject(res.project.id, res.compile);
      toast(`Imported ${res.project.name}`, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnApplyPreviewedTpl").addEventListener("click", async () => {
    if (previewedTemplate?.kind === "curated") {
      await applyCuratedTemplate(previewedTemplate.template, onSelectProject);
    } else if (previewedTemplate?.kind === "online") {
      const btn = $("btnApplyPreviewedTpl");
      btn.disabled = true;
      btn.textContent = "Importing...";
      try {
        const res = await api("/api/overleaf/import", {
          method: "POST",
          body: JSON.stringify({ url: previewedTemplate.item.url }),
        });
        $("tplPreviewModal").classList.remove("open");
        await onSelectProject(res.project.id, res.compile);
        toast(`Imported ${res.project.name}`, "ok");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
        btn.textContent = "Use This Template";
      }
    }
  });
}
