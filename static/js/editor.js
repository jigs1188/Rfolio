/** LaTeX CodeMirror editor, mode switching (Preview/Code/Split), SyncTeX jump & compilation. */

import { $, api, arrayBufferToBase64, state, toast } from "./api.js?v=5";
import { renderPdfFromUrl, setCompileErrorBanner, setPdfLoading } from "./pdfViewer.js?v=2";

let cm = null;
let fallbackTa = null;
let suppressChange = false;
let compileTimer = null;
let autosaveTimer = null;
let highlightedLineHandle = null;
let highlightClearTimer = null;

export function setEditorViewMode(mode) {
  state.editorViewMode = mode;
  localStorage.setItem("rfolio_last_edmode", mode);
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

export async function compileNow(retried = false) {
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
    if (!retried && /do not have access|not found/i.test(err.message) && window.rfolioRecoverWorkspace) {
      try {
        await window.rfolioRecoverWorkspace();
        return compileNow(true);
      } catch {
        /* fall through to banner */
      }
    }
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

function wrapLatexSelection(before, after = "", placeholder = "") {
  if (cm) {
    const sel = cm.getSelection();
    const inner = sel || placeholder;
    const from = cm.getCursor("from");
    cm.replaceSelection(`${before}${inner}${after}`, "around");
    // Keep inner content selected so developer can stack styles cleanly (e.g. bold + italic)
    const startCh = before.includes("\n") ? cm.getCursor("from").ch : from.ch + before.length;
    if (!before.includes("\n")) {
      cm.setSelection({ line: from.line, ch: startCh }, { line: from.line, ch: startCh + inner.length });
    }
    cm.focus();
    return;
  }
  if (fallbackTa) {
    const s = fallbackTa.selectionStart;
    const e = fallbackTa.selectionEnd;
    const val = fallbackTa.value;
    const inner = val.slice(s, e) || placeholder;
    fallbackTa.value = val.slice(0, s) + before + inner + after + val.slice(e);
    fallbackTa.selectionStart = s + before.length;
    fallbackTa.selectionEnd = s + before.length + inner.length;
    fallbackTa.focus();
    onEditorChange();
  }
}

function insertLatexSnippet(snippet) {
  if (cm) {
    cm.replaceSelection(snippet, "end");
    cm.focus();
    return;
  }
  if (fallbackTa) {
    const s = fallbackTa.selectionStart;
    const e = fallbackTa.selectionEnd;
    fallbackTa.value = fallbackTa.value.slice(0, s) + snippet + fallbackTa.value.slice(e);
    fallbackTa.selectionStart = fallbackTa.selectionEnd = s + snippet.length;
    fallbackTa.focus();
    onEditorChange();
  }
}

function wrapSelectionAsList(envName) {
  const raw = cm ? cm.getSelection() : (fallbackTa ? fallbackTa.value.slice(fallbackTa.selectionStart, fallbackTa.selectionEnd) : "");
  const lines = raw
    ? raw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
    : ["First achievement with measurable impact", "Second key highlight"];
  const items = lines.map((l) => (l.startsWith("\\item") ? `  ${l}` : `  \\item ${l}`)).join("\n");
  const block = `\\begin{${envName}}\n${items}\n\\end{${envName}}`;
  insertLatexSnippet(block);
}

function initLatexToolbar() {
  const tb = $("latexToolbar");
  if (!tb) return;

  const SIZES = [
    { label: "Tiny", code: "\\tiny", before: "{\\tiny ", after: "}", ph: "text" },
    { label: "Footnote", code: "\\footnotesize", before: "{\\footnotesize ", after: "}", ph: "text" },
    { label: "Small", code: "\\small", before: "{\\small ", after: "}", ph: "text" },
    { label: "Normal", code: "\\normalsize", before: "{\\normalsize ", after: "}", ph: "text" },
    { label: "Large", code: "\\large", before: "{\\large ", after: "}", ph: "Heading" },
    { label: "Larger", code: "\\Large", before: "{\\Large ", after: "}", ph: "Heading" },
    { label: "Huge", code: "\\LARGE", before: "{\\LARGE ", after: "}", ph: "Title" },
  ];

  const COLORS = [
    { label: "Charcoal", hex: "#1C1B18", code: "\\color{black}" },
    { label: "Navy Blue", hex: "#1E3A5F", code: "blue" },
    { label: "Terra Accent", hex: "#BC4B2F", code: "red" },
    { label: "Forest Sage", hex: "#3E5C45", code: "teal" },
    { label: "Slate Muted", hex: "#5A574F", code: "gray" },
  ];

  const SHAPES = [
    { sym: "•", label: "Bullet", tex: "$\\bullet$ " },
    { sym: "◦", label: "Circle", tex: "$\\circ$ " },
    { sym: "◇", label: "Diamond", tex: "$\\diamond$ " },
    { sym: "□", label: "Box", tex: "\\fbox{\\phantom{\\rule{0.35em}{0.35em}}} " },
    { sym: "■", label: "Solid Box", tex: "\\rule{0.55em}{0.55em} " },
    { sym: "★", label: "Star", tex: "$\\star$ " },
    { sym: "→", label: "Arrow", tex: "$\\rightarrow$ " },
    { sym: "⇒", label: "Double", tex: "$\\Rightarrow$ " },
    { sym: "·", label: "Mid-dot", tex: "$\\cdot$ " },
    { sym: "|", label: "Pipe", tex: "\\ |\\ " },
    { sym: "—", label: "Em-dash", tex: "---" },
    { sym: "†", label: "Dagger", tex: "$\\dagger$" },
  ];

  const SNIPPETS = [
    { label: "Section Heading", code: "\\section{}", wrap: ["\\section{", "}", "EXPERIENCE"] },
    { label: "Subsection", code: "\\subsection{}", wrap: ["\\subsection{", "}", "Role Title"] },
    { label: "Horizontal Rule Line", code: "\\hrule", snip: "\n\\vspace{4pt}\n\\hrule\n\\vspace{4pt}\n" },
    { label: "Left & Right Split Row", code: "\\hfill", snip: "\\textbf{Title or Organization} \\hfill Dates \\\\\n" },
    { label: "Email Link", code: "mailto:", snip: "\\href{mailto:you@example.com}{you@example.com}" },
    { label: "Vertical Space (6pt)", code: "\\vspace{6pt}", snip: "\\vspace{6pt}\n" },
    { label: "Line Break", code: "\\\\", snip: " \\\\\n" },
    { label: "Page Break", code: "\\newpage", snip: "\n\\newpage\n" },
  ];

  const closeMenus = () => {
    tb.querySelectorAll(".lt-popover").forEach((m) => {
      m.classList.remove("open");
      m.style.display = "none";
    });
    tb.querySelectorAll(".lt-drop-btn.open").forEach((b) => b.classList.remove("open"));
  };

  const addSectionLabel = (menu, labelText) => {
    const lbl = document.createElement("div");
    lbl.className = "lt-pop-section";
    lbl.textContent = labelText;
    menu.appendChild(lbl);
  };

  const fontMenu = $("ltMenuFont");
  addSectionLabel(fontMenu, "Font Size");
  SIZES.forEach((s) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lt-popover-item";
    const lbl = document.createElement("span");
    lbl.textContent = s.label;
    const cd = document.createElement("code");
    cd.textContent = s.code;
    b.append(lbl, cd);
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      closeMenus();
      wrapLatexSelection(s.before, s.after, s.ph);
    });
    fontMenu.appendChild(b);
  });

  const divLine = document.createElement("div");
  divLine.className = "lt-pop-divider";
  fontMenu.appendChild(divLine);
  addSectionLabel(fontMenu, "Text Color");
  COLORS.forEach((c) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lt-popover-item";
    const left = document.createElement("span");
    left.style.cssText = "display:inline-flex;align-items:center;gap:7px;";
    const dot = document.createElement("span");
    dot.className = "lt-color-dot";
    dot.style.background = c.hex;
    const lbl = document.createElement("span");
    lbl.textContent = c.label;
    left.append(dot, lbl);
    const cd = document.createElement("code");
    cd.textContent = c.code;
    b.append(left, cd);
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      closeMenus();
      if (c.code.startsWith("\\color")) {
        wrapLatexSelection("{\\color{black} ", "}", "text");
      } else {
        wrapLatexSelection(`\\textcolor{${c.code}}{`, "}", "accent text");
      }
    });
    fontMenu.appendChild(b);
  });

  const listsMenu = $("ltMenuLists");
  addSectionLabel(listsMenu, "Lists & Bullets");
  [
    { label: "Bullet List", code: "itemize", fn: () => wrapSelectionAsList("itemize") },
    { label: "Numbered List", code: "enumerate", fn: () => wrapSelectionAsList("enumerate") },
    { label: "Insert Bullet Item", code: "\\item", fn: () => insertLatexSnippet("\\item ") },
  ].forEach((entry) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lt-popover-item";
    const lbl = document.createElement("span");
    lbl.textContent = entry.label;
    const cd = document.createElement("code");
    cd.textContent = entry.code;
    b.append(lbl, cd);
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      closeMenus();
      entry.fn();
    });
    listsMenu.appendChild(b);
  });

  const shapeMenu = $("ltMenuShapes");
  const shapeGrid = document.createElement("div");
  shapeGrid.className = "lt-grid";
  SHAPES.forEach((sh) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lt-sym-btn";
    b.title = `${sh.label} (${sh.tex.trim()})`;
    const sym = document.createElement("strong");
    sym.textContent = sh.sym;
    const lbl = document.createElement("span");
    lbl.textContent = sh.label;
    b.append(sym, lbl);
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      closeMenus();
      insertLatexSnippet(sh.tex);
    });
    shapeGrid.appendChild(b);
  });
  shapeMenu.appendChild(shapeGrid);

  const layoutMenu = $("ltMenuLayout");
  SNIPPETS.forEach((sn) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "lt-popover-item";
    const lbl = document.createElement("span");
    lbl.textContent = sn.label;
    const cd = document.createElement("code");
    cd.textContent = sn.code;
    b.append(lbl, cd);
    b.addEventListener("mousedown", (e) => e.preventDefault());
    b.addEventListener("click", () => {
      closeMenus();
      if (sn.wrap) {
        wrapLatexSelection(sn.wrap[0], sn.wrap[1], sn.wrap[2]);
      } else {
        insertLatexSnippet(sn.snip);
      }
    });
    layoutMenu.appendChild(b);
  });

  tb.querySelectorAll("[data-lt-wrap]").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => {
      closeMenus();
      wrapLatexSelection(btn.dataset.ltWrap, btn.dataset.ltAfter || "}", btn.dataset.ltPh || "text");
    });
  });

  tb.querySelectorAll("[data-lt-snip]").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => {
      closeMenus();
      insertLatexSnippet(btn.dataset.ltSnip);
    });
  });

  tb.querySelectorAll("[data-lt-action]").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", () => {
      closeMenus();
      const act = btn.dataset.ltAction;
      if (act === "bullet-list") wrapSelectionAsList("itemize");
      else if (act === "enum-list") wrapSelectionAsList("enumerate");
      else if (act === "comment" && cm) {
        toggleLatexComment(cm);
        cm.focus();
      }
    });
  });

  tb.querySelectorAll(".lt-drop-btn").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => e.preventDefault());
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const target = $(btn.dataset.ltMenu);
      const opening = !target.classList.contains("open");
      closeMenus();
      if (opening) {
        target.classList.add("open");
        target.style.display = "flex";
        btn.classList.add("open");
      }
    });
  });

  document.addEventListener("click", (e) => {
    if (!tb.contains(e.target)) closeMenus();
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
        "Ctrl-B": () => wrapLatexSelection("\\textbf{", "}", "Bold text"),
        "Cmd-B": () => wrapLatexSelection("\\textbf{", "}", "Bold text"),
        "Ctrl-I": () => wrapLatexSelection("\\textit{", "}", "Italic text"),
        "Cmd-I": () => wrapLatexSelection("\\textit{", "}", "Italic text"),
        "Ctrl-U": () => wrapLatexSelection("\\underline{", "}", "Underlined text"),
        "Cmd-U": () => wrapLatexSelection("\\underline{", "}", "Underlined text"),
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
  initLatexToolbar();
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
