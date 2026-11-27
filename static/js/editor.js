/** LaTeX CodeMirror editor, mode switching (Preview/Code/Split), SyncTeX jump & compilation. */

import { $, api, arrayBufferToBase64, state, toast } from "./api.js";
import { renderPdfFromUrl, setCompileErrorBanner, setPdfLoading } from "./pdfViewer.js";

let cm = null;
let fallbackTa = null;
let suppressChange = false;
let compileTimer = null;
let autosaveTimer = null;
let highlightedLineHandle = null;
let highlightClearTimer = null;

export function setEditorViewMode(mode) {
  state.editorViewMode = mode;
  const split = $("workspaceSplit");
  split.classList.remove("mode-preview", "mode-code", "mode-split");
  split.classList.add(`mode-${mode}`);
  document.querySelectorAll(".mode-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.edmode === mode);
  });
  if (mode !== "preview" && cm) {
    setTimeout(() => cm.refresh(), 30);
  }
}

export function getEditorValue() {
  if (cm) return cm.getValue();
  return fallbackTa ? fallbackTa.value : "";
}

export function setEditorValue(val) {
  suppressChange = true;
  if (cm) {
    const cur = cm.getCursor();
    cm.setValue(val || "");
    cm.setCursor(cur);
    cm.clearHistory();
  } else if (fallbackTa) {
    fallbackTa.value = val || "";
  }
  suppressChange = false;
}

export function setSaveState(saved) {
  state.dirty = !saved;
  const badge = $("saveIndicator");
  badge.classList.toggle("unsaved", !saved);
  $("saveText").textContent = saved ? "All changes saved" : "Saving...";
}

export function undoEditor() {
  if (cm) {
    cm.undo();
    cm.focus();
  }
}

export function redoEditor() {
  if (cm) {
    cm.redo();
    cm.focus();
  }
}

export function renderEditorTabs() {
  const tabs = $("editorTabs");
  tabs.innerHTML = "";
  if (!state.project) return;

  const files = Object.keys(state.project.files).sort();
  for (const fname of files) {
    if (!state.openTabs.includes(fname)) state.openTabs.push(fname);
  }

  for (const fname of state.openTabs) {
    if (!(fname in state.project.files)) continue;
    const tab = document.createElement("div");
    tab.className = `ed-tab ${fname === state.activeFile ? "active" : ""}`;
    const label = document.createElement("span");
    label.textContent = fname;
    tab.appendChild(label);
    tab.addEventListener("click", () => selectFile(fname));
    tabs.appendChild(tab);
  }
}

export function selectFile(fname) {
  if (!state.project || !(fname in state.project.files)) return;
  state.activeFile = fname;
  $("footerFileLabel").textContent = fname;
  if (!state.openTabs.includes(fname)) state.openTabs.push(fname);
  setEditorValue(state.project.files[fname]);
  renderEditorTabs();
}

export function applyCompileResult(res) {
  const badge = $("compileStatusBadge");
  const errCount = $("errorCountBadge");
  const fixBtn = $("btnAiFix");
  state.lastCompileLog = res.log || "";
  $("logsBody").textContent = res.log || (res.success ? "Compiled cleanly." : "No log output.");

  if (res.success) {
    const secs = res.durationMs ? ` (${(res.durationMs / 1000).toFixed(2)}s)` : "";
    badge.textContent = `Last compiled just now${secs} · 0 errors`;
    errCount.style.display = "none";
    fixBtn.style.display = "none";
    setCompileErrorBanner(false);
    setSaveState(true);
    if (res.pdfUrl) renderPdfFromUrl(res.pdfUrl);
  } else {
    const errors = res.errors || [];
    badge.textContent = `Compilation failed`;
    errCount.textContent = `${errors.length || 1} errors`;
    errCount.style.display = "inline-block";
    fixBtn.style.display = "inline-flex";
    $("logsDrawer").classList.remove("collapsed");
    setPdfLoading(false);
    const firstMsg = errors[0]?.message || "Check compiler output below.";
    setCompileErrorBanner(true, firstMsg);
    toast("LaTeX compilation failed", "err");
  }
}

export async function compileNow() {
  if (!state.project) return;
  $("compileStatusBadge").textContent = "Compiling...";
  setPdfLoading(true);
  try {
    const res = await api(`/api/projects/${state.project.id}/compile`, {
      method: "POST",
      body: JSON.stringify({ files: state.project.files, mainFile: state.project.mainFile }),
    });
    applyCompileResult(res);
  } catch (err) {
    setPdfLoading(false);
    $("compileStatusBadge").textContent = "Compile error";
    $("logsBody").textContent = err.message;
    setCompileErrorBanner(true, err.message);
  }
}

function onEditorChange() {
  if (suppressChange || !state.project || !state.activeFile) return;
  state.project.files[state.activeFile] = getEditorValue();
  setSaveState(false);

  clearTimeout(autosaveTimer);
  autosaveTimer = setTimeout(async () => {
    if (!state.project) return;
    try {
      await api(`/api/projects/${state.project.id}`, {
        method: "PUT",
        body: JSON.stringify({ files: state.project.files }),
      });
      setSaveState(true);
    } catch {
      /* keep unsaved indicator */
    }
  }, 800);

  if ($("autoCompileToggle").checked) {
    clearTimeout(compileTimer);
    compileTimer = setTimeout(() => compileNow(), 1100);
  }
}

function toggleLatexComment(editor) {
  const from = editor.getCursor("from");
  const to = editor.getCursor("to");
  const hasSel = from.line !== to.line || from.ch !== to.ch;
  const endLine = hasSel && to.ch === 0 && to.line > from.line ? to.line - 1 : to.line;

  const lines = [];
  for (let ln = from.line; ln <= endLine; ln++) {
    lines.push({ ln, text: editor.getLine(ln) });
  }

  const nonEmpty = lines.filter((l) => l.text.trim().length > 0);
  const allCommented = nonEmpty.length > 0 && nonEmpty.every((l) => /^\s*%/.test(l.text));

  editor.operation(() => {
    if (allCommented) {
      for (const { ln, text } of lines) {
        const m = text.match(/^(\s*)% ?/);
        if (m) {
          editor.replaceRange("", { line: ln, ch: m[1].length }, { line: ln, ch: m[0].length });
        }
      }
    } else {
      let minIndent = Infinity;
      for (const { text } of nonEmpty) {
        const indent = text.match(/^\s*/)[0].length;
        if (indent < minIndent) minIndent = indent;
      }
      if (!Number.isFinite(minIndent)) minIndent = 0;

      for (const { ln, text } of lines) {
        if (text.trim().length === 0 && lines.length > 1) continue;
        const pos = Math.min(minIndent, text.length);
        editor.replaceRange("% ", { line: ln, ch: pos }, { line: ln, ch: pos });
      }
    }
  });
}

export function initEditor() {
  const host = $("editorHost");
  if (window.CodeMirror) {
    cm = window.CodeMirror(host, {
      value: "",
      mode: "stex",
      lineNumbers: true,
      lineWrapping: true,
      extraKeys: {
        "Ctrl-S": () => compileNow(),
        "Cmd-S": () => compileNow(),
        "Ctrl-/": (ed) => toggleLatexComment(ed),
        "Cmd-/": (ed) => toggleLatexComment(ed),
      },
    });
    cm.on("change", onEditorChange);
  } else {
    fallbackTa = document.createElement("textarea");
    fallbackTa.className = "fallback-editor";
    fallbackTa.addEventListener("input", onEditorChange);
    fallbackTa.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "/") {
        e.preventDefault();
        const start = fallbackTa.selectionStart;
        const val = fallbackTa.value;
        const lineStart = val.lastIndexOf("\n", start - 1) + 1;
        const lineEndRaw = val.indexOf("\n", start);
        const lineEnd = lineEndRaw === -1 ? val.length : lineEndRaw;
        const line = val.slice(lineStart, lineEnd);
        const nextLine = /^\s*%/.test(line) ? line.replace(/^(\s*)% ?/, "$1") : line.replace(/^(\s*)/, "$1% ");
        fallbackTa.value = val.slice(0, lineStart) + nextLine + val.slice(lineEnd);
        onEditorChange();
      }
    });
    host.appendChild(fallbackTa);
  }

  document.querySelectorAll(".mode-pill").forEach((btn) => {
    btn.addEventListener("click", () => setEditorViewMode(btn.dataset.edmode));
  });

  // Draggable split divider
  const divider = $("splitDivider");
  const editorPane = $("editorPane");
  const pdfPane = $("pdfPane");
  const workspace = $("workspaceSplit");
  let dragging = false;

  divider.addEventListener("mousedown", (e) => {
    e.preventDefault();
    dragging = true;
  });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const rect = workspace.getBoundingClientRect();
    const x = Math.max(240, Math.min(rect.width - 260, e.clientX - rect.left));
    const pct = (x / rect.width) * 100;
    editorPane.style.flex = `0 0 ${pct.toFixed(2)}%`;
    pdfPane.style.flex = `0 0 ${(100 - pct).toFixed(2)}%`;
    if (cm) cm.refresh();
  });
  window.addEventListener("mouseup", () => {
    dragging = false;
  });

  $("btnCreateFile").addEventListener("click", async () => {
    if (!state.project) return;
    const fname = prompt("New file path (e.g. custom.cls or sections/skills.tex):");
    if (!fname || !fname.trim()) return;
    const clean = fname.trim();
    state.project.files[clean] = "";
    await api(`/api/projects/${state.project.id}`, {
      method: "PUT",
      body: JSON.stringify({ files: state.project.files }),
    });
    selectFile(clean);
    toast(`Created ${clean}`, "ok");
  });

  $("btnUploadFile").addEventListener("click", () => $("fileUploadInput").click());
  $("fileUploadInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file || !state.project) return;
    try {
      if (file.name.endsWith(".zip")) {
        const buf = await file.arrayBuffer();
        const res = await api(`/api/projects/${state.project.id}/upload`, {
          method: "POST",
          body: JSON.stringify({ zipBase64: arrayBufferToBase64(buf) }),
        });
        state.project = res.project;
      } else {
        const content = await file.text();
        const res = await api(`/api/projects/${state.project.id}/upload`, {
          method: "POST",
          body: JSON.stringify({ filename: file.name, content }),
        });
        state.project = res.project;
      }
      selectFile(Object.keys(state.project.files)[0]);
      compileNow();
      toast(`Uploaded ${file.name}`, "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      e.target.value = "";
    }
  });

  $("btnToggleLogs").addEventListener("click", () => $("logsDrawer").classList.toggle("collapsed"));
  $("btnViewLogsBanner").addEventListener("click", () => $("logsDrawer").classList.remove("collapsed"));
  $("btnCloseLogs").addEventListener("click", () => $("logsDrawer").classList.add("collapsed"));
  $("btnCompile").addEventListener("click", () => compileNow());
}

export function refreshCodeMirror() {
  if (cm) cm.refresh();
}

export function jumpToLine(file, lineNumber) {
  if (!state.project) return;
  // Auto-open Split view if user double-clicked PDF while in Preview-only mode!
  if (state.editorViewMode === "preview") {
    setEditorViewMode("split");
  }
  const targetFile = file && file in state.project.files ? file : state.project.mainFile;
  if (targetFile !== state.activeFile) selectFile(targetFile);
  const lineIdx = Math.max(0, (Number(lineNumber) || 1) - 1);

  if (cm) {
    setTimeout(() => {
      if (highlightedLineHandle) {
        cm.removeLineClass(highlightedLineHandle, "wrap", "cm-synctex-line");
        highlightedLineHandle = null;
      }
      const clamped = Math.min(lineIdx, Math.max(0, cm.lineCount() - 1));
      cm.focus();
      cm.setCursor({ line: clamped, ch: 0 });
      const coords = cm.charCoords({ line: clamped, ch: 0 }, "local");
      const scroller = cm.getScrollerElement();
      cm.scrollTo(null, Math.max(0, coords.top - scroller.clientHeight * 0.35));
      highlightedLineHandle = cm.addLineClass(clamped, "wrap", "cm-synctex-line");
      clearTimeout(highlightClearTimer);
      highlightClearTimer = setTimeout(() => {
        if (cm && highlightedLineHandle) {
          cm.removeLineClass(highlightedLineHandle, "wrap", "cm-synctex-line");
          highlightedLineHandle = null;
        }
      }, 3500);
    }, 50);
    toast(`Jumped to ${targetFile}:${lineIdx + 1}`, "ok");
  }
}
