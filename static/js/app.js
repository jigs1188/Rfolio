/** Main app orchestrator: Landing page, Folio Workspace, Google/Local Context Auth, Model Switcher & Boot. */

import {
  $,
  api,
  DEFAULT_BASE_URLS,
  DEFAULT_MODELS,
  PROVIDER_LABELS,
  RECOMMENDED_NVIDIA_MODELS,
  state,
  toast,
} from "./api.js?v=5";
import {
  initCopilot,
  loadProjectConversations,
  renderSidebarSessions,
  syncContextToAccount,
  updateContextSummary,
} from "./copilot.js?v=8";
import {
  applyCompileResult,
  compileNow,
  initEditor,
  jumpToLine,
  redoEditor,
  selectFile,
  setEditorViewMode,
  setSaveState,
  undoEditor,
} from "./editor.js?v=8";
import { initPdfControls, renderPdfFromUrl } from "./pdfViewer.js?v=2";
import {
  initTemplatesGallery,
  renderCuratedTemplates,
  renderLandingTemplateCards,
} from "./templatesGallery.js?v=7";

function showTopView(viewName) {
  const isLanding = viewName === "landing";
  $("view-landing").style.display = isLanding ? "block" : "none";
  $("view-workspace").style.display = isLanding ? "none" : "flex";
  localStorage.setItem("rfolio_last_view", viewName);
  if (!isLanding && state.project?.hasPdf && !$("pdfPagesContainer").children.length) {
    renderPdfFromUrl(`/api/projects/${state.project.id}/pdf?t=${Date.now()}`);
  }
}

function switchWorkspacePanel(panelName) {
  localStorage.setItem("rfolio_last_panel", panelName);
  document.querySelectorAll(".sb-item[data-panel]").forEach((b) => {
    b.classList.toggle("active", b.dataset.panel === panelName);
  });
  document.querySelectorAll(".center-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${panelName}`);
  });
  if (panelName === "templates") {
    renderCuratedTemplates(selectAndOpenProject);
  } else if (panelName === "resumes") {
    renderMyResumes();
  }
}

function renderProjectSelect() {
  const sel = $("projectSelect");
  sel.innerHTML = "";
  for (const p of state.projects) {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = p.name;
    if (state.project && state.project.id === p.id) opt.selected = true;
    sel.appendChild(opt);
  }
}

function renderMyResumes() {
  const grid = $("myResumesGrid");
  if (!grid) return;
  grid.innerHTML = "";
  for (const p of state.projects) {
    const card = document.createElement("div");
    card.className = "resume-item-card";

    const title = document.createElement("strong");
    title.style.cssText = "font-family:var(--serif); font-size:20px; font-weight:400;";
    title.textContent = p.name || "Untitled Resume";

    const upd = document.createElement("span");
    upd.className = "muted-sm";
    upd.textContent = `Updated ${new Date((p.updatedAt || Date.now() / 1000) * 1000).toLocaleString()}`;

    const actions = document.createElement("div");
    actions.style.cssText = "display:flex; gap:6px; margin-top:8px;";

    const openBtn = document.createElement("button");
    openBtn.className = "btn-ink btn-xs";
    openBtn.type = "button";
    openBtn.textContent = "Open";
    openBtn.addEventListener("click", () => selectAndOpenProject(p.id));

    const safePid = encodeURIComponent(p.id);
    const pdfLink = document.createElement("a");
    pdfLink.className = "btn-outline btn-xs";
    pdfLink.href = `/api/projects/${safePid}/pdf`;
    pdfLink.target = "_blank";
    pdfLink.rel = "noopener";
    pdfLink.textContent = "PDF";

    const zipLink = document.createElement("a");
    zipLink.className = "btn-outline btn-xs";
    zipLink.href = `/api/projects/${safePid}/export`;
    zipLink.setAttribute("download", "");
    zipLink.textContent = "ZIP";

    const delBtn = document.createElement("button");
    delBtn.className = "btn-outline btn-xs";
    delBtn.type = "button";
    delBtn.style.marginLeft = "auto";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      if (!confirm(`Delete "${p.name}"?`)) return;
      await api(`/api/projects/${p.id}`, { method: "DELETE" });
      await refreshProjects();
      renderMyResumes();
      if (state.project?.id === p.id && state.projects.length) {
        await loadProject(state.projects[0].id);
      }
      toast("Deleted resume", "ok");
    });

    actions.append(openBtn, pdfLink, zipLink, delBtn);
    card.append(title, upd, actions);
    grid.appendChild(card);
  }
}

async function refreshProjects() {
  const pdata = await api("/api/projects");
  state.projects = pdata.projects || [];
  renderProjectSelect();
  renderSidebarSessions();
}

async function selectAndOpenProject(pid, preCompileRes = null) {
  showTopView("workspace");
  switchWorkspacePanel("editor");
  await loadProject(pid, preCompileRes);
}

async function loadProject(pid, preCompileRes = null) {
  localStorage.setItem("rfolio_active_project", pid);
  await refreshProjects();
  const data = await api(`/api/projects/${pid}`);
  state.project = data.project;
  const files = Object.keys(state.project.files);
  const main = files.includes(state.project.mainFile) ? state.project.mainFile : files[0];
  state.openTabs = main ? [main] : [];
  $("btnExportPdf").href = `/api/projects/${pid}/pdf`;
  $("btnExportZip").href = `/api/projects/${pid}/export`;
  renderProjectSelect();
  if (main) selectFile(main);
  setSaveState(true);
  loadProjectConversations();

  if (preCompileRes) {
    applyCompileResult(preCompileRes);
  } else if (state.project.hasPdf) {
    renderPdfFromUrl(`/api/projects/${pid}/pdf?t=${Date.now()}`);
    $("compileStatusBadge").textContent = "Last compiled just now · 0 errors";
  } else {
    renderPdfFromUrl("");
    compileNow();
  }
}

function getModelChoicesFor(provider) {
  const cached = state.fetchedModels[provider] || [];
  if (cached.length) return cached;
  if (provider === "nvidia") return RECOMMENDED_NVIDIA_MODELS;
  if (provider === "gemini") return ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"];
  if (provider === "openai") return ["gpt-4o", "gpt-4.1", "gpt-4o-mini", "o3-mini"];
  if (provider === "anthropic") return ["claude-sonnet-4-20250514", "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022"];
  return [DEFAULT_MODELS[provider] || "llama3.1"];
}

function populateSettingsModelSelect(provider, selectedModel) {
  const sel = $("cfgModelSelect");
  const customInput = $("cfgModelCustom");
  const choices = getModelChoicesFor(provider);
  sel.innerHTML = "";

  for (const m of choices) {
    const opt = document.createElement("option");
    opt.value = m;
    const isBest = provider === "nvidia" && (m === "poolside/laguna-xs-2.1" || m === "nvidia/nemotron-3.5-bolt-e4b");
    opt.textContent = isBest ? `${m} (Fast & Verified)` : m;
    sel.appendChild(opt);
  }
  const customOpt = document.createElement("option");
  customOpt.value = "__custom";
  customOpt.textContent = "Custom model ID...";
  sel.appendChild(customOpt);

  if (choices.includes(selectedModel)) {
    sel.value = selectedModel;
    customInput.style.display = "none";
  } else if (selectedModel) {
    sel.value = "__custom";
    customInput.value = selectedModel;
    customInput.style.display = "block";
  } else {
    sel.value = choices[0] || "__custom";
    customInput.style.display = sel.value === "__custom" ? "block" : "none";
  }
}

function renderModelPopover() {
  const list = $("popoverModelList");
  list.innerHTML = "";
  const choices = getModelChoicesFor(state.llm.provider);
  for (const m of choices) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `popover-item ${m === state.llm.model ? "active" : ""}`;
    const isBest = state.llm.provider === "nvidia" && m === "poolside/laguna-xs-2.1";
    const span = document.createElement("span");
    span.style.cssText = "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;";
    span.textContent = m;
    btn.appendChild(span);
    if (isBest) {
      const badge = document.createElement("span");
      badge.className = "badge-ats";
      badge.textContent = "Best";
      btn.appendChild(badge);
    }
    btn.addEventListener("click", () => {
      state.llm.model = m;
      localStorage.setItem("resume_studio_llm", JSON.stringify(state.llm));
      syncLlmUi();
      $("modelPopover").classList.remove("open");
      toast(`Switched model to ${m}`, "ok");
    });
    list.appendChild(btn);
  }
}

async function fetchModelsFor(provider, apiKey = "", baseUrl = "") {
  const res = await api("/api/ai/models", {
    method: "POST",
    body: JSON.stringify({ provider, apiKey, baseUrl }),
  });
  state.fetchedModels[provider] = res.models || [];
  return state.fetchedModels[provider];
}

function syncLlmUi() {
  $("cfgProvider").value = state.llm.provider;
  $("cfgApiKey").value = state.llm.apiKey || "";
  $("cfgBaseUrl").value = state.llm.baseUrl || DEFAULT_BASE_URLS[state.llm.provider] || "";
  $("cfgAutoFallback").checked = state.llm.autoFallback !== false;
  $("cfgBaseUrlRow").style.display = ["nvidia", "custom", "ollama", "openai", "anthropic"].includes(state.llm.provider)
    ? "block"
    : "none";
  populateSettingsModelSelect(state.llm.provider, state.llm.model);

  const label = PROVIDER_LABELS[state.llm.provider] || state.llm.provider;
  const shortModel = (state.llm.model || "").split("/").pop();
  $("activeModelLabel").textContent = `${label} · ${shortModel}`;
}

function syncUserUi() {
  const u = state.user;
  if (u) {
    const initials = (u.name || "U")
      .split(" ")
      .map((s) => s[0])
      .join("")
      .slice(0, 2)
      .toUpperCase();
    const avatarEl = $("userAvatar");
    avatarEl.textContent = "";
    if (u.picture && /^https:\/\//i.test(u.picture)) {
      const img = document.createElement("img");
      img.src = u.picture;
      img.alt = u.name || "User";
      avatarEl.appendChild(img);
    } else {
      avatarEl.textContent = initials;
    }
    $("userNameLabel").textContent = u.name;
    $("userSubLabel").textContent = u.provider === "google" ? `Google · ${u.email}` : u.email || "Local profile · Synced";
    $("wsNameLabel").textContent = `${u.name.split(" ")[0]}'s workspace`;
    $("syncCardTitle").textContent = "Your context is synced.";
    $("syncCardDesc").textContent = "Resume, JD, and settings save automatically.";
    $("btnSidebarAuth").textContent = "Manage sync";
    $("btnLandAuth").textContent = `${u.name.split(" ")[0]} · Open Studio`;
    $("btnAuthLogout").style.display = "inline-flex";

    // Restore saved account context if current fields are empty
    const ctx = u.context || {};
    if (ctx.profileText && !$("profileInput").value.trim()) $("profileInput").value = ctx.profileText;
    if (ctx.jdText && !$("jdInput").value.trim()) $("jdInput").value = ctx.jdText;
    if (ctx.uploadedResumeName && !state.uploadedResume && ctx.profileText) {
      state.uploadedResume = { filename: ctx.uploadedResumeName, charCount: ctx.profileText.length };
      $("btnAskResume").style.display = "inline-flex";
    }
    updateContextSummary();
  } else {
    $("userAvatar").textContent = "RF";
    $("userNameLabel").textContent = "Guest Workspace";
    $("userSubLabel").textContent = "Local session · Click to sign in";
    $("wsNameLabel").textContent = "Personal workspace";
    $("syncCardTitle").textContent = "Save your context across sessions.";
    $("syncCardDesc").textContent = "Keep your uploaded resume, JD, and edits backed up with Google login.";
    $("btnSidebarAuth").textContent = "Sign in with Google";
    $("btnLandAuth").textContent = "Sign in with Google";
    $("btnAuthLogout").style.display = "none";
  }
}

function initGoogleSignInButton() {
  const wrap = $("gSignInContainer");
  if (!wrap) return;
  wrap.textContent = "";
  const cfgRow = $("googleConfigRow");
  const hint = $("googleSetupHint");
  const isLocal = ["localhost", "127.0.0.1"].includes(window.location.hostname);

  if (!state.googleClientId) {
    if (cfgRow) cfgRow.style.display = isLocal ? "flex" : "none";
    if (hint) {
      hint.textContent = isLocal
        ? "Enter your Google Cloud OAuth Client ID below to test Sign in with Google on localhost, or use quick profile sync."
        : "Google Sign-In activates automatically once GOOGLE_CLIENT_ID is set in your server Environment Variables.";
    }
    return;
  }

  if (cfgRow) cfgRow.style.display = "none";
  if (hint) hint.textContent = "Sign in with Google to sync your resumes, uploaded profile, and job descriptions across sessions.";
  $("inputGoogleClientId").value = state.googleClientId;

  const renderBtn = () => {
    if (!window.google?.accounts?.id) return;
    window.google.accounts.id.initialize({
      client_id: state.googleClientId,
      callback: async (response) => {
        try {
          const res = await api("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential: response.credential }),
          });
          state.user = res.user;
          await syncContextToAccount();
          await refreshProjects();
          if (state.projects.length && !state.projects.some((p) => p.id === state.project?.id)) {
            await loadProject(state.projects[0].id);
          }
          syncUserUi();
          $("authModal").classList.remove("open");
          toast(`Signed in with Google as ${state.user.name}`, "ok");
        } catch (err) {
          toast(err.message, "err");
        }
      },
    });
    window.google.accounts.id.renderButton(wrap, { theme: "outline", size: "large", width: 320 });
  };

  if (window.google?.accounts?.id) {
    renderBtn();
  } else {
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client";
    s.async = true;
    s.onload = renderBtn;
    document.head.appendChild(s);
  }
}

function bindEvents() {
  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => $(btn.dataset.close).classList.remove("open"));
  });

  // Landing page CTAs
  const enterStudio = () => showTopView("workspace");
  $("btnLandStart").addEventListener("click", enterStudio);
  $("btnHeroStart").addEventListener("click", enterStudio);
  $("btnHeroFloatApply").addEventListener("click", enterStudio);
  $("btnDarkTry").addEventListener("click", enterStudio);
  $("btnSyncLocal").addEventListener("click", enterStudio);
  $("btnFooterStart").addEventListener("click", enterStudio);
  $("btnHeroTemplates").addEventListener("click", () => {
    document.getElementById("templates-showcase").scrollIntoView({ behavior: "smooth" });
  });
  $("btnLandAllTemplates").addEventListener("click", () => {
    showTopView("workspace");
    switchWorkspacePanel("templates");
  });
  $("btnBackLanding").addEventListener("click", () => {
    if (window.location.pathname.startsWith("/studio")) {
      window.location.href = "/?home=1";
      return;
    }
    showTopView("landing");
  });
  $("btnExportPdf")?.addEventListener("click", () => {
    window.rfolioTrack?.("pdf_export", { template: state.project?.templateSlug || "custom" });
  });

  // Auth triggers
  const openAuth = () => {
    initGoogleSignInButton();
    $("authModal").classList.add("open");
  };
  $("btnLandAuth").addEventListener("click", () => (state.user ? enterStudio() : openAuth()));
  $("btnSyncGoogle").addEventListener("click", openAuth);
  $("btnSidebarAuth").addEventListener("click", openAuth);
  $("btnUserMenu").addEventListener("click", openAuth);
  $("btnWorkspacePill").addEventListener("click", () => switchWorkspacePanel("resumes"));

  $("btnSaveGoogleClientId").addEventListener("click", async () => {
    const cid = $("inputGoogleClientId").value.trim();
    const res = await api("/api/auth/config", { method: "POST", body: JSON.stringify({ googleClientId: cid }) });
    state.googleClientId = res.googleClientId || "";
    initGoogleSignInButton();
    toast(cid ? "Google OAuth Client ID enabled" : "Cleared Google Client ID", "ok");
  });

  $("btnAuthLocalSave").addEventListener("click", async () => {
    const name = $("authLocalName").value.trim();
    const email = $("authLocalEmail").value.trim();
    if (!name && !email) {
      toast("Enter your name or email", "err");
      return;
    }
    try {
      const res = await api("/api/auth/local", { method: "POST", body: JSON.stringify({ name, email }) });
      state.user = res.user;
      await syncContextToAccount();
      syncUserUi();
      $("authModal").classList.remove("open");
      toast(`Context synced for ${state.user.name}`, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btnAuthLogout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST", body: JSON.stringify({}) });
    state.user = null;
    syncUserUi();
    $("authModal").classList.remove("open");
    toast("Signed out");
  });

  // Left sidebar panel navigation
  document.querySelectorAll(".sb-item[data-panel]").forEach((btn) => {
    btn.addEventListener("click", () => switchWorkspacePanel(btn.dataset.panel));
  });
  $("navAiStudio").addEventListener("click", () => {
    switchWorkspacePanel("editor");
    $("aiInstruction").focus();
  });
  $("navLatexFiles").addEventListener("click", () => {
    switchWorkspacePanel("editor");
    setEditorViewMode("split");
  });
  $("btnNewResumeFromTemplates").addEventListener("click", () => switchWorkspacePanel("templates"));

  // Project select & rename & undo/redo
  $("projectSelect").addEventListener("change", (e) => loadProject(e.target.value));
  $("btnRenameProject").addEventListener("click", async () => {
    if (!state.project) return;
    const name = prompt("Rename resume:", state.project.name);
    if (!name || !name.trim()) return;
    const res = await api(`/api/projects/${state.project.id}`, {
      method: "PUT",
      body: JSON.stringify({ name: name.trim() }),
    });
    state.project = res.project;
    await refreshProjects();
    toast("Renamed resume", "ok");
  });
  $("btnUndo").addEventListener("click", undoEditor);
  $("btnRedo").addEventListener("click", redoEditor);

  // History modal
  $("navHistory").addEventListener("click", async () => {
    if (!state.project) return;
    const data = await api(`/api/projects/${state.project.id}`);
    const list = $("historyList");
    list.innerHTML = "";
    for (const h of data.project.history || []) {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;justify-content:space-between;align-items:center;padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:8px;";
      const info = document.createElement("div");
      const strong = document.createElement("strong");
      strong.textContent = h.reason || "Snapshot";
      const dt = document.createElement("div");
      dt.className = "muted-sm";
      dt.textContent = new Date(h.timestamp * 1000).toLocaleString();
      info.append(strong, dt);
      const restoreBtn = document.createElement("button");
      restoreBtn.className = "btn-outline btn-xs";
      restoreBtn.type = "button";
      restoreBtn.textContent = "Restore";
      row.append(info, restoreBtn);
      restoreBtn.addEventListener("click", async () => {
        const res = await api(`/api/projects/${state.project.id}/revert`, {
          method: "POST",
          body: JSON.stringify({ snapshotId: h.id }),
        });
        state.project = res.project;
        selectFile(state.activeFile);
        if (res.compile) applyCompileResult(res.compile);
        $("historyModal").classList.remove("open");
        toast("Snapshot restored", "ok");
      });
      list.appendChild(row);
    }
    $("historyModal").classList.add("open");
  });

  // Model selector popover & Settings
  const openSettings = async () => {
    syncLlmUi();
    $("cfgTestStatus").textContent = "";
    $("settingsModal").classList.add("open");
    if (!state.fetchedModels[state.llm.provider]) {
      try {
        await fetchModelsFor(state.llm.provider, state.llm.apiKey, state.llm.baseUrl);
        populateSettingsModelSelect(state.llm.provider, state.llm.model);
      } catch {
        /* ignore */
      }
    }
  };
  $("navSettings").addEventListener("click", openSettings);
  $("btnPopoverSettings").addEventListener("click", () => {
    $("modelPopover").classList.remove("open");
    openSettings();
  });

  const togglePopover = async (e) => {
    e.stopPropagation();
    const pop = $("modelPopover");
    const opening = !pop.classList.contains("open");
    pop.classList.toggle("open", opening);
    if (opening) {
      renderModelPopover();
      if (!state.fetchedModels[state.llm.provider]) {
        try {
          await fetchModelsFor(state.llm.provider, state.llm.apiKey, state.llm.baseUrl);
          renderModelPopover();
        } catch {
          /* ignore */
        }
      }
    }
  };
  $("btnModelSelector").addEventListener("click", togglePopover);
  $("btnCpOnline").addEventListener("click", togglePopover);
  document.addEventListener("click", (e) => {
    const pop = $("modelPopover");
    if (pop.classList.contains("open") && !pop.contains(e.target) && e.target !== $("btnModelSelector")) {
      pop.classList.remove("open");
    }
  });
  $("btnPopoverFetch").addEventListener("click", async (e) => {
    e.stopPropagation();
    try {
      const list = await fetchModelsFor(state.llm.provider, state.llm.apiKey, state.llm.baseUrl);
      renderModelPopover();
      toast(`Fetched ${list.length} models`, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("cfgProvider").addEventListener("change", (e) => {
    const p = e.target.value;
    $("cfgBaseUrl").value = DEFAULT_BASE_URLS[p] ?? "";
    $("cfgBaseUrlRow").style.display = ["nvidia", "custom", "ollama", "openai", "anthropic"].includes(p) ? "block" : "none";
    $("cfgTestStatus").textContent = "";
    populateSettingsModelSelect(p, DEFAULT_MODELS[p] || "");
  });
  $("cfgModelSelect").addEventListener("change", (e) => {
    $("cfgModelCustom").style.display = e.target.value === "__custom" ? "block" : "none";
  });
  const getSelectedSettingsModel = () =>
    $("cfgModelSelect").value === "__custom" ? $("cfgModelCustom").value.trim() : $("cfgModelSelect").value;

  $("btnFetchModels").addEventListener("click", async () => {
    const status = $("cfgTestStatus");
    const p = $("cfgProvider").value;
    status.textContent = "Fetching live models...";
    try {
      const models = await fetchModelsFor(p, $("cfgApiKey").value.trim(), $("cfgBaseUrl").value.trim());
      populateSettingsModelSelect(p, getSelectedSettingsModel() || models[0]);
      status.style.color = "var(--sage)";
      status.textContent = `Fetched ${models.length} models.`;
    } catch (err) {
      status.style.color = "var(--terra)";
      status.textContent = `Error: ${err.message}`;
    }
  });

  $("btnTestConn").addEventListener("click", async () => {
    const status = $("cfgTestStatus");
    status.textContent = "Testing connection...";
    try {
      const res = await api("/api/ai/test", {
        method: "POST",
        body: JSON.stringify({
          provider: $("cfgProvider").value,
          model: getSelectedSettingsModel() || DEFAULT_MODELS[$("cfgProvider").value],
          apiKey: $("cfgApiKey").value.trim(),
          baseUrl: $("cfgBaseUrl").value.trim(),
        }),
      });
      status.style.color = "var(--sage)";
      status.textContent = `Connected: ${res.sampleReply}`;
    } catch (err) {
      status.style.color = "var(--terra)";
      status.textContent = `Failed: ${err.message}`;
    }
  });

  $("btnSaveSettings").addEventListener("click", () => {
    const p = $("cfgProvider").value;
    state.llm = {
      provider: p,
      model: getSelectedSettingsModel() || DEFAULT_MODELS[p],
      apiKey: $("cfgApiKey").value.trim(),
      baseUrl: $("cfgBaseUrl").value.trim() || DEFAULT_BASE_URLS[p] || "",
      autoFallback: $("cfgAutoFallback").checked,
    };
    localStorage.setItem("resume_studio_llm", JSON.stringify(state.llm));
    syncLlmUi();
    $("settingsModal").classList.remove("open");
    toast(`Active model: ${state.llm.model}`, "ok");
  });
}

async function recoverWorkspaceSession() {
  const preserveFiles = state.project?.files && Object.keys(state.project.files).length ? state.project.files : null;
  const preserveMain = state.project?.mainFile || "main.tex";
  const preserveName = state.project?.name || "Recovered Resume";
  await refreshProjects();
  const created = await api("/api/projects", {
    method: "POST",
    body: JSON.stringify(
      preserveFiles
        ? { name: preserveName, mainFile: preserveMain, files: preserveFiles }
        : { templateSlug: state.templates[0]?.slug || "jakes-resume" }
    ),
  });
  await refreshProjects();
  state.project = created.project;
  const files = Object.keys(state.project.files);
  const main = files.includes(state.project.mainFile) ? state.project.mainFile : files[0];
  state.openTabs = main ? [main] : [];
  $("btnExportPdf").href = `/api/projects/${state.project.id}/pdf`;
  $("btnExportZip").href = `/api/projects/${state.project.id}/export`;
  renderProjectSelect();
  if (main) selectFile(main);
  setSaveState(true);
  toast("Workspace session refreshed cleanly — your files were preserved.", "ok");
  return state.project.id;
}

window.rfolioRecoverWorkspace = recoverWorkspaceSession;

async function boot() {
  initEditor();
  initPdfControls({ onSyncTexJump: jumpToLine });
  initCopilot({ onSelectProject: selectAndOpenProject });
  initTemplatesGallery(selectAndOpenProject);
  bindEvents();

  const [health, tdata, pdata, auth] = await Promise.all([
    api("/api/health"),
    api("/api/templates"),
    api("/api/projects"),
    api("/api/auth/me"),
  ]);
  state.envKeys = health.envKeys || {};
  state.user = auth.user || null;
  state.googleClientId = auth.googleClientId || "";
  syncLlmUi();
  syncUserUi();

  state.templates = tdata.templates || [];
  renderLandingTemplateCards(selectAndOpenProject);
  state.projects = pdata.projects || [];
  renderSidebarSessions();

  const params = new URLSearchParams(window.location.search);
  const reqTemplate = params.get("template");
  const reqImportUrl = params.get("importUrl");
  const reqAction = params.get("action");
  const reqPanel = params.get("panel");
  const inStudioRoute = window.location.pathname.startsWith("/studio");

  if (reqTemplate) {
    try {
      const created = await api("/api/projects", {
        method: "POST",
        body: JSON.stringify({ templateSlug: reqTemplate }),
      });
      await refreshProjects();
      await loadProject(created.project.id);
      if (created.compile) applyCompileResult(created.compile);
      toast(`Started template: ${created.project.name}`, "ok");
      if (inStudioRoute) window.history.replaceState({}, "", "/studio");
    } catch (err) {
      toast(err.message, "err");
    }
  } else if (reqImportUrl) {
    try {
      toast("Importing community LaTeX template...", "ok");
      const imported = await api("/api/overleaf/import", {
        method: "POST",
        body: JSON.stringify({ url: reqImportUrl }),
      });
      await refreshProjects();
      await selectAndOpenProject(imported.project.id, imported.compile);
      toast(`Imported ${imported.project.name}`, "ok");
      if (inStudioRoute) window.history.replaceState({}, "", "/studio");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  if (!state.project) {
    if (state.projects.length) {
      const lastPid = localStorage.getItem("rfolio_active_project");
      const targetProj = state.projects.find((p) => p.id === lastPid) || state.projects[0];
      await loadProject(targetProj.id);
    } else if (state.templates.length) {
      const created = await api("/api/projects", {
        method: "POST",
        body: JSON.stringify({ templateSlug: state.templates[0].slug, name: state.templates[0].name }),
      });
      await loadProject(created.project.id);
    }
  }

  const savedEdMode = localStorage.getItem("rfolio_last_edmode");
  if (savedEdMode && ["preview", "code", "split"].includes(savedEdMode)) {
    setEditorViewMode(savedEdMode);
  }

  if (inStudioRoute || reqTemplate || reqImportUrl || reqAction || reqPanel || state.user) {
    showTopView("workspace");
    if (reqPanel === "templates") {
      switchWorkspacePanel("templates");
    } else if (reqAction === "upload") {
      switchWorkspacePanel("editor");
      const upBtn = $("btnUploadResume");
      if (upBtn) {
        upBtn.focus();
        toast("Click 'Upload Resume' in AI Copilot to parse your PDF, DOCX, TXT, or TEX file.", "ok");
      }
    } else if (!reqTemplate && !reqImportUrl) {
      const lastPanel = localStorage.getItem("rfolio_last_panel");
      if (lastPanel && ["editor", "templates", "resumes"].includes(lastPanel)) {
        switchWorkspacePanel(lastPanel);
      }
    }
  } else {
    const lastView = localStorage.getItem("rfolio_last_view") || "landing";
    showTopView(lastView);
  }
}

boot().catch((err) => toast("Startup error: " + err.message, "err"));
