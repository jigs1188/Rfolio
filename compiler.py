"""LaTeX compilation engine using Tectonic (with pdflatex/xelatex fallback)."""

from __future__ import annotations

import gzip
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from security import ALLOWED_SOURCE_EXTS, safe_rel_path, validate_latex_source

_COMPILE_LOCK = threading.Lock()

# SyncTeX scaled points per PDF point (72.27 TeX pt/in vs 72 PDF bp/in; 65536 sp/TeX pt)
SP_PER_PDF_PT = 65781.76


def _match_clicked_text_line(
    project_files: dict[str, str],
    clicked_text: str,
    line_text: str,
    synctex_hint: tuple[str, int] | None = None,
) -> dict[str, Any] | None:
    """Match clicked PDF text/line against .tex lines, using SyncTeX line as proximity tie-breaker."""
    phrases = [p.strip() for p in (clicked_text, line_text) if p and len(p.strip()) >= 3]
    if not phrases:
        return None

    # Extract meaningful alphanumeric tokens (length >= 3) from clicked snippet & visual row
    clicked_tokens = [t for t in re.findall(r"[A-Za-z0-9@#+.]{3,}", clicked_text or "")]
    row_tokens = [t for t in re.findall(r"[A-Za-z0-9@#+.]{3,}", line_text or "")]
    hint_file, hint_line = synctex_hint if synctex_hint else ("", 0)

    best: tuple[float, str, int] | None = None  # (-score, fname, line_no)
    for fname, content in project_files.items():
        if not fname.endswith(".tex"):
            continue
        lines = content.splitlines()
        for idx, raw_line in enumerate(lines, 1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("%") or stripped in ("\\begin{document}", "\\end{document}"):
                continue
            # Strip common TeX commands/braces for plain-text matching
            plain = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", stripped)
            plain = plain.replace("{", " ").replace("}", " ").replace("\\&", "&").replace("\\%", "%")
            plain_lower = plain.lower()

            score = 0.0
            if clicked_text and len(clicked_text.strip()) >= 3 and clicked_text.strip().lower() in plain_lower:
                score += 100.0
            for tok in clicked_tokens:
                if tok.lower() in plain_lower:
                    score += 20.0 + min(len(tok), 12)
            for tok in row_tokens[:8]:
                if tok.lower() in plain_lower:
                    score += 8.0

            if score <= 0:
                continue
            if fname == hint_file and hint_line > 0:
                score -= min(25.0, abs(idx - hint_line) * 0.25)

            cand = (-score, fname, idx)
            if best is None or cand < best:
                best = cand

    if best and -best[0] >= 16.0:
        return {"file": best[1], "line": best[2]}
    return None


def lookup_synctex(
    synctex_gz_path: str | Path,
    page: int,
    x_pt: float,
    y_pt: float,
    project_files: dict[str, str],
    clicked_text: str = "",
    line_text: str = "",
) -> dict[str, Any] | None:
    """Inverse-search a PDF (page, x_pt, y_pt) + optional clicked text to {file, line}."""
    gz_path = Path(synctex_gz_path)
    synctex_hit: dict[str, Any] | None = None

    if gz_path.is_file():
        try:
            raw = gzip.open(gz_path, "rt", encoding="utf-8", errors="replace").read()
        except Exception:
            raw = ""
    else:
        raw = ""

    if raw:
        inputs: dict[str, str] = {}
        file_lines_map: dict[str, list[str]] = {
            fn: content.splitlines() for fn, content in project_files.items()
        }
        in_target_page = False
        target_x = x_pt * SP_PER_PDF_PT
        target_y = y_pt * SP_PER_PDF_PT
        max_single_line_h = 48.0 * SP_PER_PDF_PT
        best_node: tuple[float, float, str, int] | None = None

        for line in raw.splitlines():
            if line.startswith("Input:"):
                parts = line.split(":", 2)
                if len(parts) == 3:
                    inp_id, inp_path = parts[1], parts[2].replace("\\", "/")
                    matched = next((fn for fn in file_lines_map if inp_path.endswith("/" + fn) or inp_path == fn), None)
                    if matched:
                        inputs[inp_id] = matched
                continue

            if line.startswith("{"):
                try:
                    pg = int(line[1:])
                    in_target_page = pg == int(page)
                except ValueError:
                    pass
                continue
            if line.startswith("}") and in_target_page:
                break
            if not in_target_page or not line:
                continue

            tag = line[0]
            if tag not in ("(", "h", "x"):
                continue

            m = re.match(r"^[hx(](\d+),(\d+):(-?\d+),(-?\d+)(?::(-?\d+),(-?\d+),(-?\d+))?", line)
            if not m:
                continue
            inp_id, ln_str, x_str, y_str = m.group(1), m.group(2), m.group(3), m.group(4)
            if inp_id not in inputs:
                continue
            fname = inputs[inp_id]
            ln = int(ln_str)
            flines = file_lines_map.get(fname, [])
            if ln <= 0 or ln > len(flines):
                continue
            if flines[ln - 1].strip() in ("\\end{document}", "\\begin{document}"):
                continue

            nx = float(x_str)
            ny = float(y_str)
            nw = abs(float(m.group(5) or 0))
            nh = abs(float(m.group(6) or 0))
            nd = abs(float(m.group(7) or 0))

            if tag == "(" and (nh > max_single_line_h or nw <= 0 or (nh + nd) <= 0):
                continue

            if nw > 0 and (nh > 0 or nd > 0):
                dx = 0.0 if nx <= target_x <= nx + nw else min(abs(target_x - nx), abs(target_x - (nx + nw)))
                top = ny - nh
                bot = ny + nd
                dy = 0.0 if top <= target_y <= bot else min(abs(target_y - top), abs(target_y - bot))
                dist = (dx * dx + (dy * 4.0) ** 2) ** 0.5
                area = nw * (nh + nd)
            else:
                dx = abs(target_x - nx) * 0.25
                dy = abs(target_y - ny) * 4.0
                dist = (dx * dx + dy * dy) ** 0.5
                area = 1e18

            cand = (dist, area, fname, ln)
            if best_node is None or cand < best_node:
                best_node = cand

        if best_node:
            synctex_hit = {"file": best_node[2], "line": best_node[3]}

    # Text-level exact match overrides macro/wrapper SyncTeX offsets!
    hint = (synctex_hit["file"], synctex_hit["line"]) if synctex_hit else None
    text_hit = _match_clicked_text_line(project_files, clicked_text, line_text, synctex_hint=hint)
    return text_hit or synctex_hit


def _guard_missing_images(tex_source: str, available_files: set[str]) -> str:
    """Replace references to unbundled local images during temporary compile so community templates don't crash."""
    lower_set = {f.lower() for f in available_files} | {Path(f).name.lower() for f in available_files}

    def _repl(match: re.Match[str]) -> str:
        target = match.group(1).strip()
        base = Path(target).name.lower()
        candidates = {target.lower(), base}
        if "." not in base:
            candidates.update(f"{base}{ext}" for ext in (".png", ".jpg", ".jpeg", ".pdf", ".eps"))
        if any(c in lower_set for c in candidates):
            return match.group(0)
        return r"\fbox{\rule{1.4cm}{0pt}\rule{0pt}{1.4cm}}"

    out_lines = []
    for line in tex_source.splitlines(keepends=True):
        if not line.lstrip().startswith("%") and "\\includegraphics" in line:
            out_lines.append(re.sub(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", _repl, line))
        else:
            out_lines.append(line)
    return "".join(out_lines)


_SAFE_GRAPHICS_SHIM = (
    "\n% [rfolio-safe-graphics] gracefully handle unbundled template images\n"
    "\\makeatletter\n"
    "\\AtBeginDocument{%\n"
    "  \\@ifundefined{includegraphics}{}{%\n"
    "    \\let\\rfolioOrigIncludegraphics\\includegraphics\n"
    "    \\renewcommand{\\includegraphics}[2][]{%\n"
    "      \\IfFileExists{#2}{\\rfolioOrigIncludegraphics[#1]{#2}}{%\n"
    "        \\IfFileExists{#2.png}{\\rfolioOrigIncludegraphics[#1]{#2.png}}{%\n"
    "          \\IfFileExists{#2.jpg}{\\rfolioOrigIncludegraphics[#1]{#2.jpg}}{%\n"
    "            \\IfFileExists{#2.pdf}{\\rfolioOrigIncludegraphics[#1]{#2.pdf}}{%\n"
    "              \\phantom{\\rule{1em}{1em}}%\n"
    "            }%\n"
    "          }%\n"
    "        }%\n"
    "      }%\n"
    "    }%\n"
    "  }%\n"
    "}\n"
    "\\makeatother\n"
)


def _apply_xetex_compat_shim(tex_source: str) -> str:
    """Guard pdfTeX-only primitives and missing local images during temporary Tectonic compilation."""
    lines = []
    injected_gfx = False
    for line in tex_source.splitlines(keepends=True):
        if re.match(r"^\s*\\input\{glyphtounicode\}|^\s*\\pdfgentounicode\s*=", line):
            lines.append("% [tectonic-compat] " + line)
        elif not line.lstrip().startswith("%") and "\\documentclass" in line and "altacv" in line and "withhyper" in line:
            # pdfx CreationDate breaks in Tectonic XeTeX; strip withhyper and load hyperref cleanly
            patched = re.sub(r",?\s*withhyper\s*", "", line)
            lines.append(patched + "\\usepackage[hidelinks]{hyperref}\n")
        elif not injected_gfx and not line.lstrip().startswith("%") and "\\begin{document}" in line:
            injected_gfx = True
            lines.append(_SAFE_GRAPHICS_SHIM + line)
        else:
            lines.append(line)
    return "".join(lines)


def find_tex_binary() -> tuple[str | None, str]:
    """Locate the best available LaTeX compiler binary."""
    candidates = [
        ("tectonic", os.path.expanduser("~/.local/bin/tectonic")),
        ("tectonic", shutil.which("tectonic") or ""),
        ("xelatex", shutil.which("xelatex") or ""),
        ("pdflatex", shutil.which("pdflatex") or ""),
    ]
    for kind, path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path, kind
    return None, "none"


def parse_latex_errors(log_text: str) -> list[dict[str, Any]]:
    """Extract structured error messages and line numbers from Tectonic/TeX output."""
    errors: list[dict[str, Any]] = []
    seen: set[str] = set()
    lines = log_text.splitlines()
    for idx, line in enumerate(lines):
        # Tectonic style: error: <file>:<line>: <msg>  OR  ! <LaTeX Error>
        m_tect = re.match(r"^error:\s*(?:([^:\s]+):(\d+):\s*)?(.*)$", line.strip())
        if m_tect:
            msg = m_tect.group(3).strip()
            line_no = int(m_tect.group(2)) if m_tect.group(2) else None
            key = f"{line_no}:{msg}"
            if key not in seen:
                seen.add(key)
                errors.append({"file": m_tect.group(1) or "", "line": line_no, "message": msg})
            continue

        if line.startswith("! "):
            msg = line[2:].strip()
            line_no = None
            for lookahead in lines[idx + 1 : idx + 6]:
                m_ln = re.search(r"l\.(\d+)", lookahead)
                if m_ln:
                    line_no = int(m_ln.group(1))
                    break
            key = f"{line_no}:{msg}"
            if key not in seen:
                seen.add(key)
                errors.append({"file": "", "line": line_no, "message": msg})
    return errors


def compile_project(
    files: dict[str, str],
    main_file: str,
    output_pdf_path: str | Path,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Compile a multi-file LaTeX project into a PDF at output_pdf_path."""
    binary, kind = find_tex_binary()
    if not binary:
        return {
            "success": False,
            "engine": "none",
            "durationMs": 0,
            "log": "No LaTeX compiler found (expected tectonic, xelatex, or pdflatex).",
            "errors": [{"file": "", "line": None, "message": "LaTeX compiler binary not found."}],
        }

    if main_file not in files:
        tex_candidates = [k for k in files if k.endswith(".tex")]
        if not tex_candidates:
            return {
                "success": False,
                "engine": kind,
                "durationMs": 0,
                "log": "No .tex file found in project.",
                "errors": [{"file": "", "line": None, "message": "No .tex file in project."}],
            }
        main_file = tex_candidates[0]

    start = time.monotonic()
    output_pdf = Path(output_pdf_path)
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ol_build_") as tmpdir:
        tmp = Path(tmpdir)
        file_names = set(files.keys())
        for rel_path, content in files.items():
            try:
                target = safe_rel_path(tmp, rel_path)
            except ValueError:
                continue
            validate_latex_source(content, rel_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            write_content = content
            if rel_path.endswith(".tex"):
                write_content = _guard_missing_images(write_content, file_names)
            # Tectonic runs XeTeX; guard pdfTeX-only primitives common in Overleaf resume templates
            if kind == "tectonic" and rel_path == main_file:
                write_content = _apply_xetex_compat_shim(write_content)
            target.write_text(write_content, encoding="utf-8")

        main_path = tmp / main_file
        if kind == "tectonic":
            cmd = [binary, "-X", "compile", str(main_path), "--synctex", "--outdir", str(tmp)]
        else:
            cmd = [binary, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-synctex=1", "-output-directory", str(tmp), str(main_path)]

        try:
            with _COMPILE_LOCK:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp),
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                )
            log_text = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            expected_pdf = tmp / (Path(main_file).stem + ".pdf")
            # Fallback check if tectonic placed pdf next to main_path
            if not expected_pdf.exists():
                expected_pdf = main_path.with_suffix(".pdf")

            duration_ms = int((time.monotonic() - start) * 1000)
            if proc.returncode == 0 and expected_pdf.exists():
                shutil.copy2(expected_pdf, output_pdf)
                synctex_src = expected_pdf.with_suffix(".synctex.gz")
                if synctex_src.exists():
                    shutil.copy2(synctex_src, output_pdf.with_suffix(".synctex.gz"))
                return {
                    "success": True,
                    "engine": kind,
                    "durationMs": duration_ms,
                    "log": log_text.strip(),
                    "errors": [],
                }
            errors = parse_latex_errors(log_text)
            if not errors and proc.returncode != 0:
                errors = [{"file": main_file, "line": None, "message": f"{kind} exited with code {proc.returncode}"}]
            return {
                "success": False,
                "engine": kind,
                "durationMs": duration_ms,
                "log": log_text.strip(),
                "errors": errors,
            }
        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - start) * 1000)
            return {
                "success": False,
                "engine": kind,
                "durationMs": duration_ms,
                "log": f"Compilation timed out after {timeout_seconds}s.",
                "errors": [{"file": main_file, "line": None, "message": f"Compilation timed out after {timeout_seconds}s"}],
            }
