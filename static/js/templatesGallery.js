/** Editorial Resume Template Gallery (matching Image #3) + Landing preview cards. */

import { $, api, state, toast } from "./api.js";
import { renderThumbnailCanvas } from "./pdfViewer.js";

let activeCategory = "All";
let olPage = 0;
let olTotalPages = 1;
let previewedTemplate = null;
const TINTS = ["blush", "sage", "lavender"];

export function renderLandingTemplateCards(onSelectProject) {
  const host = $("landTemplateCards");
  if (!host) return;
  host.innerHTML = "";
  const picks = state.templates.slice(0, 3);
  picks.forEach((t, idx) => {
    const tint = TINTS[idx % TINTS.length];
    const card = document.createElement("div");
    card.className = "tpl-card";
    card.innerHTML = `
      <div class="tpl-thumb ${tint}">
        ${t.hasPreviewPdf ? `<canvas></canvas>` : t.previewImage ? `<img src="${t.previewImage}" alt="${t.name}">` : ""}
      </div>
      <div class="tpl-info">
        <div class="tpl-title">${t.name}</div>
        <div class="tpl-desc">${t.description || t.category || "LaTeX template"}</div>
        <div class="tpl-actions">
          <span class="badge-ats">${t.atsFriendly ? "ATS READY" : "MODERN CV"}</span>
          <button class="btn-link" type="button">Use template →</button>
        </div>
      </div>
    `;
    const canvas = card.querySelector("canvas");
    if (canvas && t.hasPreviewPdf) renderThumbnailCanvas(`/api/templates/${t.slug}/pdf`, canvas);
    card.querySelector("button").addEventListener("click", () => applyCuratedTemplate(t, onSelectProject));
    host.appendChild(card);
  });
}

export function renderCuratedTemplates(onSelectProject) {
  const grid = $("curatedGrid");
  grid.innerHTML = "";
  const filtered = state.templates.filter(
    (t) => activeCategory === "All" || (t.category || "Software Engineer") === activeCategory
  );

  if (!filtered.length) {
    grid.innerHTML = `<div class="muted-sm">No templates in this category.</div>`;
    return;
  }

  filtered.forEach((t, idx) => {
    const tint = TINTS[idx % TINTS.length];
    const card = document.createElement("div");
    card.className = "tpl-card";
    card.innerHTML = `
      <div class="tpl-thumb ${tint}">
        ${t.hasPreviewPdf ? `<canvas></canvas>` : t.previewImage ? `<img src="${t.previewImage}" alt="${t.name}">` : `<span class="muted-sm">LaTeX</span>`}
      </div>
      <div class="tpl-info">
        <div class="tpl-title">${t.name}</div>
        <div class="tpl-desc">${t.description || `Class: ${t.documentClass || "article"}`}</div>
        <div class="tpl-actions">
          <span class="badge-ats">${t.atsFriendly ? "ATS READY" : "TWO-COLUMN"}</span>
          <div style="display:flex; gap:6px;">
            <button class="btn-outline btn-xs" data-act="preview" type="button">Preview</button>
            <button class="btn-ink btn-xs" data-act="apply" type="button">Use</button>
          </div>
        </div>
      </div>
    `;

    const canvas = card.querySelector("canvas");
    if (canvas && t.hasPreviewPdf) {
      renderThumbnailCanvas(`/api/templates/${t.slug}/pdf`, canvas);
    }

    card.querySelector('[data-act="preview"]').addEventListener("click", () => {
      previewedTemplate = { kind: "curated", template: t };
      $("tplPreviewTitle").textContent = t.name;
      $("tplPreviewMeta").textContent = `${t.category || "Resume"} · ${t.atsFriendly ? "ATS-Ready" : "Visual Layout"}`;
      $("tplPreviewFrame").src = t.hasPreviewPdf ? `/api/templates/${t.slug}/pdf` : t.pdfUrl || "";
      $("tplPreviewModal").classList.add("open");
    });

    card.querySelector('[data-act="apply"]').addEventListener("click", () => applyCuratedTemplate(t, onSelectProject));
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
      card.innerHTML = `
        <div class="tpl-thumb ${tint}">${item.imageUrl ? `<img src="${item.imageUrl}" alt="${item.title}">` : `<span class="muted-sm">LaTeX CV</span>`}</div>
        <div class="tpl-info">
          <div class="tpl-title">${item.title}</div>
          <div class="tpl-desc">By ${item.author}</div>
          <div class="tpl-actions">
            <a class="btn-outline btn-xs" href="${item.pdfUrl}" target="_blank">Preview</a>
            <button class="btn-ink btn-xs" type="button">Import &amp; Use</button>
          </div>
        </div>
      `;
      card.querySelector("button").addEventListener("click", async (e) => {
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
    }
  });
}
