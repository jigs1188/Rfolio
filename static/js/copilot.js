/** AI Copilot panel: context card, resume upload + Q&A, chat history & account context sync. */

import { $, api, arrayBufferToBase64, state, toast } from "./api.js?v=5";
import { applyCompileResult, selectFile } from "./editor.js?v=8";

let onSelectProjectHandler = null;

function storageKey(pid) {
  return `resume_studio_chats_${pid}`;
}

function draftKey(pid) {
  return `resume_studio_draft_${pid}`;
}

export function updateContextSummary() {
  const titleEl = $("cpContextSummary");
  const subEl = $("cpContextSub");
  const profileVal = ($("profileInput").value || "").trim();
  const jdVal = ($("jdInput").value || "").trim();

  if (state.uploadedResume) {
    titleEl.textContent = `${state.uploadedResume.filename} (${state.uploadedResume.charCount.toLocaleString()} chars)`;
  } else if (profileVal) {
    titleEl.textContent = `Profile loaded (${profileVal.length.toLocaleString()} chars)`;
  } else {
    titleEl.textContent = state.project?.name || "No resume uploaded yet";
  }
  subEl.textContent = jdVal
    ? `Target JD attached (${jdVal.length.toLocaleString()} chars)`
    : "Upload PDF/DOCX or add a job description to tailor.";
}

export async function syncContextToAccount() {
  if (!state.user) return;
  try {
    await api("/api/auth/context", {
      method: "PUT",
      body: JSON.stringify({
        profileText: $("profileInput").value,
        jdText: $("jdInput").value,
        uploadedResumeName: state.uploadedResume?.filename || "",
      }),
    });
  } catch {
    /* silent background sync */
  }
}

export function renderSidebarSessions() {
  const list = $("recentConversations");
  if (!list) return;
  list.textContent = "";
  const sessions = state.projects || [];
  if (!sessions.length) {
    const empty = document.createElement("div");
    empty.className = "muted-sm";
    empty.style.padding = "4px 10px";
    empty.textContent = "No sessions yet";
    list.appendChild(empty);
    return;
  }
  for (const proj of sessions.slice(0, 18)) {
    const item = document.createElement("div");
    const isActive = state.project && state.project.id === proj.id;
    item.className = `recent-item${isActive ? " active" : ""}`;
    item.textContent = proj.name || "Resume session";
    item.title = `${proj.name} · Updated ${new Date((proj.updatedAt || Date.now() / 1000) * 1000).toLocaleString()}`;
    item.addEventListener("click", () => {
      if (onSelectProjectHandler) onSelectProjectHandler(proj.id);
    });
    list.appendChild(item);
  }
}

export function loadProjectConversations() {
  if (!state.project) return;
  const savedLocal = JSON.parse(localStorage.getItem(storageKey(state.project.id)) || "[]");
  const savedServer = state.project.conversations || [];
  const merged = savedLocal.length ? savedLocal : savedServer;

  const draft = JSON.parse(localStorage.getItem(draftKey(state.project.id)) || "null");
  $("aiInstruction").value = draft?.instruction || "";
  if (draft) {
    if (draft.profileText && !$("profileInput").value) $("profileInput").value = draft.profileText;
    if (draft.jdText && !$("jdInput").value) $("jdInput").value = draft.jdText;
  }
  updateContextSummary();

  if (merged.length && merged[0].messages?.length) {
    state.currentConvId = merged[0].id;
    state.chatHistory = [...merged[0].messages];
    renderChatFeed();
  } else {
    state.currentConvId = String(Date.now());
    state.chatHistory = [];
    renderChatFeed();
  }

  renderSidebarSessions();
}

function persistCurrentConversation() {
  if (!state.project || !state.chatHistory.length) return;
  const key = storageKey(state.project.id);
  const saved = JSON.parse(localStorage.getItem(key) || "[]");
  const firstUser = state.chatHistory.find((m) => m.role === "user")?.text || "AI Resume Edit";
  const title = firstUser.slice(0, 44);
  const entry = { id: state.currentConvId || String(Date.now()), title, messages: state.chatHistory.slice(-20) };
  state.currentConvId = entry.id;
  const next = [entry, ...saved.filter((c) => c.id !== entry.id)].slice(0, 12);
  localStorage.setItem(key, JSON.stringify(next));
  renderSidebarSessions();
}

function renderChatFeed() {
  const feed = $("chatFeed");
  feed.innerHTML = "";
  if (!state.chatHistory.length) {
    feed.innerHTML = `
      <div class="insight-card">
        <div class="insight-tag">✦ QUICK INSIGHT</div>
        <strong>Ready for your instructions</strong>
        <p>Upload your resume above to trigger targeted AI questions, or click any focused action to refine the LaTeX live.</p>
      </div>`;
    return;
  }
  for (const m of state.chatHistory) {
    appendMessageDom(m);
  }
}

function appendMessageDom({ role, title = "", text = "", items = null, applyPrompt = "" }) {
  const feed = $("chatFeed");
  // Remove placeholder insight card once conversation starts
  const insight = feed.querySelector(".insight-card");
  if (insight) insight.remove();

  const box = document.createElement("div");
  box.className = `msg ${role === "user" ? "user" : role === "error" ? "error" : "assistant"}`;

  if (title) {
    const t = document.createElement("div");
    t.className = "msg-title";
    t.textContent = title;
    box.appendChild(t);
  }
  if (text) {
    const p = document.createElement("p");
    p.textContent = text;
    box.appendChild(p);
  }
  if (Array.isArray(items) && items.length) {
    const ol = document.createElement("ol");
    ol.className = "msg-list";
    for (const q of items) {
      const li = document.createElement("li");
      li.textContent = q;
      ol.appendChild(li);
    }
    box.appendChild(ol);
  }
  if (applyPrompt) {
    const btn = document.createElement("button");
    btn.className = "btn-terracotta btn-xs";
    btn.style.marginTop = "8px";
    btn.textContent = "Apply Suggestions Live";
    btn.addEventListener("click", () => runAiEdit("edit", applyPrompt));
    box.appendChild(btn);
  }
  if (role === "error") {
    const swBtn = document.createElement("button");
    swBtn.className = "btn-outline btn-xs";
    swBtn.style.marginTop = "8px";
    swBtn.textContent = "Switch AI Model";
    swBtn.addEventListener("click", () => $("btnModelSelector").click());
    box.appendChild(swBtn);
  }

  feed.appendChild(box);
  feed.scrollTop = feed.scrollHeight;
}

function pushMessage(msg) {
  state.chatHistory.push(msg);
  appendMessageDom(msg);
  if (msg.role !== "error") persistCurrentConversation();
}

function hasConfiguredLlm() {
  if (state.llm.apiKey) return true;
  if (state.llm.provider === "ollama" || (state.llm.baseUrl || "").includes("127.0.0.1") || (state.llm.baseUrl || "").includes("localhost")) return true;
  return Boolean(state.envKeys[state.llm.provider]);
}

export async function analyzeUploadedResume() {
  if (!state.project) return;
  const resumeText = ($("profileInput").value || "").trim();
  if (!resumeText) return;
  if (!hasConfiguredLlm()) {
    pushMessage({
      role: "assistant",
      title: "Resume Extracted",
      text: "Configure an AI provider in Settings, then click Ask Q&A or send an instruction below.",
    });
    return;
  }

  const btn = $("btnAskResume");
  btn.disabled = true;
  btn.textContent = "Analyzing...";
  pushMessage({
    role: "user",
    text: `Analyze my uploaded resume (${state.uploadedResume?.filename || "profile"}) and ask clarifying questions.`,
  });

  try {
    const res = await api("/api/ai/analyze-resume", {
      method: "POST",
      body: JSON.stringify({
        projectId: state.project.id,
        provider: state.llm.provider,
        model: state.llm.model,
        apiKey: state.llm.apiKey,
        baseUrl: state.llm.baseUrl,
        resumeText,
        activeFile: state.activeFile,
        files: state.project.files,
        jobDescription: $("jdInput").value,
        autoFallback: state.llm.autoFallback !== false,
      }),
    });
    pushMessage({
      role: "assistant",
      title: `Resume Analysis (${(res.modelUsed || state.llm.model).split("/").pop()})`,
      text: `${res.summary} Reply below:`,
      items: res.questions || [],
    });
    $("aiInstruction").focus();
  } catch (err) {
    pushMessage({ role: "error", title: "Analysis Error", text: err.message });
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Ask Q&A";
  }
}

export async function runAiReview() {
  if (!state.project) return;
  const btn = $("btnAiSend");
  btn.disabled = true;
  pushMessage({ role: "user", text: "Check ATS compatibility and review my current resume." });
  try {
    const res = await api("/api/ai/review", {
      method: "POST",
      body: JSON.stringify({
        projectId: state.project.id,
        provider: state.llm.provider,
        model: state.llm.model,
        apiKey: state.llm.apiKey,
        baseUrl: state.llm.baseUrl,
        activeFile: state.activeFile,
        files: state.project.files,
        profileText: $("profileInput").value,
        jobDescription: $("jdInput").value,
        autoFallback: state.llm.autoFallback !== false,
      }),
    });
    pushMessage({
      role: "assistant",
      title: `ATS & Resume Review (${(res.modelUsed || state.llm.model).split("/").pop()})`,
      text: res.summary,
      items: res.suggestions || [],
      applyPrompt: `Apply these improvements cleanly while keeping real details accurate:\n${(res.suggestions || []).join("\n")}`,
    });
  } catch (err) {
    pushMessage({ role: "error", title: "Review Error", text: err.message });
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

export async function runAiEdit(mode, customInstruction, retried = false) {
  if (!state.project) return;
  const instruction = (customInstruction ?? $("aiInstruction").value).trim();
  if (!instruction && mode !== "fix") return;

  const btn = $("btnAiSend");
  btn.disabled = true;
  btn.textContent = "Working...";
  if (!retried) {
    pushMessage({ role: "user", text: mode === "fix" ? "Fix LaTeX compilation errors" : instruction });
  }

  try {
    const res = await api("/api/ai/edit", {
      method: "POST",
      body: JSON.stringify({
        projectId: state.project.id,
        provider: state.llm.provider,
        model: state.llm.model,
        apiKey: state.llm.apiKey,
        baseUrl: state.llm.baseUrl,
        mode,
        instruction,
        profileText: $("profileInput").value,
        jobDescription: $("jdInput").value,
        activeFile: state.activeFile,
        files: state.project.files,
        compileLog: mode === "fix" ? state.lastCompileLog : "",
        chatHistory: state.chatHistory.slice(-10).map((m) => ({
          role: m.role,
          text: m.items ? `${m.text}\n${m.items.join("\n")}` : m.text,
        })),
        autoCompile: true,
        autoFallback: state.llm.autoFallback !== false,
      }),
    });
    state.project = res.project;
    if (!res.noChange && state.activeFile in state.project.files) {
      selectFile(state.activeFile);
    }
    pushMessage({
      role: "assistant",
      title: `${res.noChange ? "AI Explanation" : "Applied"} (${(res.modelUsed || state.llm.model).split("/").pop()})`,
      text: res.summary || "Updated resume template.",
    });
    if (res.compile) applyCompileResult(res.compile);
    window.rfolioTrack?.("ai_edit", { mode: mode || "edit" });
    if (!customInstruction) {
      $("aiInstruction").value = "";
      saveDraftLocal();
    }
    toast(res.noChange ? "AI replied in chat" : "Resume updated", "ok");
  } catch (err) {
    if (!retried && /do not have access|not found/i.test(err.message) && window.rfolioRecoverWorkspace) {
      try {
        await window.rfolioRecoverWorkspace();
        return await runAiEdit(mode, customInstruction, true);
      } catch {
        /* fall through */
      }
    }
    pushMessage({ role: "error", title: "AI Error", text: err.message });
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Send ↑";
  }
}

function saveDraftLocal() {
  if (!state.project) return;
  localStorage.setItem(
    draftKey(state.project.id),
    JSON.stringify({
      instruction: $("aiInstruction").value,
      profileText: $("profileInput").value,
      jdText: $("jdInput").value,
    })
  );
}

export function initCopilot({ onSelectProject } = {}) {
  onSelectProjectHandler = onSelectProject || null;
  $("btnUploadResume").addEventListener("click", () => $("resumeUploadInput").click());
  $("resumeUploadInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    toast(`Parsing ${file.name}...`);
    try {
      const buf = await file.arrayBuffer();
      const res = await api("/api/resume/parse", {
        method: "POST",
        body: JSON.stringify({ filename: file.name, dataBase64: arrayBufferToBase64(buf) }),
      });
      state.uploadedResume = { filename: res.filename, charCount: res.charCount };
      $("profileInput").value = res.extractedText;
      $("btnAskResume").style.display = "inline-flex";
      updateContextSummary();
      saveDraftLocal();
      syncContextToAccount();
      toast(`Extracted ${res.charCount.toLocaleString()} chars`, "ok");
      window.rfolioTrack?.("resume_upload", { ext: (file.name.split(".").pop() || "unknown").toLowerCase() });
      await analyzeUploadedResume();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      e.target.value = "";
    }
  });

  $("btnAskResume").addEventListener("click", () => analyzeUploadedResume());
  const openCtx = () => $("contextModal").classList.add("open");
  $("btnContextModal").addEventListener("click", openCtx);
  $("btnJdModal").addEventListener("click", openCtx);
  $("btnAttachContext").addEventListener("click", openCtx);

  $("btnSaveContext").addEventListener("click", async () => {
    updateContextSummary();
    saveDraftLocal();
    await syncContextToAccount();
    $("contextModal").classList.remove("open");
    toast("Saved context", "ok");
  });

  $("btnClearContext").addEventListener("click", async () => {
    $("profileInput").value = "";
    $("jdInput").value = "";
    state.uploadedResume = null;
    $("btnAskResume").style.display = "none";
    updateContextSummary();
    saveDraftLocal();
    await syncContextToAccount();
  });

  $("btnNewChat").addEventListener("click", () => {
    persistCurrentConversation();
    state.currentConvId = String(Date.now());
    state.chatHistory = [];
    $("aiInstruction").value = "";
    renderChatFeed();
    toast("New chat ready (previous chat kept in history)", "ok");
  });

  $("aiInstruction").addEventListener("input", saveDraftLocal);
  $("profileInput").addEventListener("input", saveDraftLocal);
  $("jdInput").addEventListener("input", saveDraftLocal);

  $("btnAiSend").addEventListener("click", () => runAiEdit("edit"));
  $("aiInstruction").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      runAiEdit("edit");
    }
  });

  const fixAction = () =>
    runAiEdit("fix", "Fix all LaTeX compilation errors shown in the compiler log while preserving all content.");
  $("btnAiFix").addEventListener("click", fixAction);
  $("btnBannerAiFix").addEventListener("click", fixAction);

  document.querySelectorAll(".prompt-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (chip.dataset.action === "review") {
        runAiReview();
      } else {
        runAiEdit(chip.dataset.mode || "edit", chip.dataset.prompt);
      }
    });
  });
}
