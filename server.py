"""Overleaf AI Resume Studio — HTTP API & static IDE server."""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
import zipfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from accounts import (
    create_local_account,
    get_account,
    get_google_client_id,
    save_account_context,
    verify_google_credential,
)
from compiler import compile_project, find_tex_binary, lookup_synctex
from llm_engine import (
    analyze_uploaded_resume,
    get_nvidia_key_pool,
    list_provider_models,
    review_resume_content,
    run_ai_resume_edit,
    test_provider_connection,
)
from overleaf_client import import_overleaf_template, search_overleaf_cv_templates
from resume_parser import parse_resume_upload

ROOT = Path(__file__).resolve().parent
TEMPLATES_DIR = ROOT / "templates"
WORKSPACES_DIR = ROOT / "workspaces"
CLS_LIBRARY_DIR = ROOT / "cls_library"
STATIC_DIR = ROOT / "static"

WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_SOURCE_EXTS = (".tex", ".cls", ".sty", ".bib", ".bst", ".txt", ".md")


def _safe_id(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", raw)
    if not cleaned:
        raise ValueError("Invalid project id")
    return cleaned


def _project_dir(project_id: str) -> Path:
    return WORKSPACES_DIR / _safe_id(project_id)


def _read_project(project_id: str) -> dict[str, Any]:
    pdir = _project_dir(project_id)
    meta_path = pdir / "project.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"Project '{project_id}' not found")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files_dir = pdir / "files"
    files: dict[str, str] = {}
    if files_dir.is_dir():
        for fp in sorted(files_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in ALLOWED_SOURCE_EXTS:
                rel = str(fp.relative_to(files_dir)).replace("\\", "/")
                files[rel] = fp.read_text(encoding="utf-8", errors="replace")
    pdf_path = pdir / "build" / "main.pdf"
    history_path = pdir / "history.json"
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else []
    conv_path = pdir / "conversations.json"
    conversations = json.loads(conv_path.read_text(encoding="utf-8")) if conv_path.is_file() else []
    meta["files"] = files
    meta["hasPdf"] = pdf_path.is_file()
    meta["history"] = [
        {"id": h["id"], "timestamp": h["timestamp"], "reason": h["reason"]}
        for h in history[-20:]
    ][::-1]
    meta["conversations"] = conversations[-15:]
    return meta


def _write_project_files(pdir: Path, files: dict[str, str]) -> None:
    files_dir = pdir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    # Remove deleted source files while keeping non-empty valid paths
    existing = {
        str(fp.relative_to(files_dir)).replace("\\", "/")
        for fp in files_dir.rglob("*")
        if fp.is_file()
    }
    for rel in existing - set(files.keys()):
        target = files_dir / rel
        if target.is_file():
            target.unlink()

    for rel, content in files.items():
        safe_rel = Path(rel.lstrip("/"))
        if ".." in safe_rel.parts or not rel.strip():
            continue
        target = files_dir / safe_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _push_snapshot(pdir: Path, reason: str, files: dict[str, str]) -> None:
    history_path = pdir / "history.json"
    history: list[dict[str, Any]] = []
    if history_path.is_file():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except Exception:
            history = []
    history.append(
        {
            "id": uuid.uuid4().hex[:10],
            "timestamp": int(time.time()),
            "reason": reason[:140],
            "files": files,
        }
    )
    history = history[-25:]
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")


def _append_conversation_turn(pdir: Path, user_msg: dict[str, Any], assistant_msg: dict[str, Any]) -> None:
    conv_path = pdir / "conversations.json"
    convs: list[dict[str, Any]] = []
    if conv_path.is_file():
        try:
            convs = json.loads(conv_path.read_text(encoding="utf-8"))
        except Exception:
            convs = []
    if not convs:
        convs.append({"id": uuid.uuid4().hex[:10], "title": str(user_msg.get("text") or "Session")[:48], "messages": []})
    convs[0]["messages"] = (convs[0].get("messages") or [])[-18:] + [user_msg, assistant_msg]
    convs[0]["title"] = str((convs[0]["messages"][0] or {}).get("text") or "Session")[:48]
    conv_path.write_text(json.dumps(convs[:12], indent=2), encoding="utf-8")


def _create_project(
    name: str,
    main_file: str,
    files: dict[str, str],
    source_url: str = "",
    template_slug: str = "",
) -> dict[str, Any]:
    pid = f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:24] or 'resume'}-{uuid.uuid4().hex[:6]}"
    pdir = _project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    meta = {
        "id": pid,
        "name": name,
        "mainFile": main_file,
        "sourceUrl": source_url,
        "templateSlug": template_slug,
        "createdAt": now,
        "updatedAt": now,
    }
    (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _write_project_files(pdir, files)
    _push_snapshot(pdir, "Initial template created", files)
    return _read_project(pid)


def _list_templates() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not TEMPLATES_DIR.is_dir():
        return items
    for tdir in sorted(TEMPLATES_DIR.iterdir()):
        meta_path = tdir / "meta.json"
        if not tdir.is_dir() or not meta_path.is_file():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        files = {}
        for fp in sorted(tdir.iterdir()):
            if fp.is_file() and fp.suffix.lower() in ALLOWED_SOURCE_EXTS:
                files[fp.name] = fp.read_text(encoding="utf-8", errors="replace")
        meta["files"] = files
        meta["hasPreviewPdf"] = (tdir / "preview.pdf").is_file()
        items.append(meta)
    return items


class StudioHandler(BaseHTTPRequestHandler):
    server_version = "FolioForge/2.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Concise request logging
        print(f"[{self.log_date_time_string()}] {format % args}")

    def _get_session_uid(self) -> str:
        cookie = self.headers.get("Cookie") or ""
        m = re.search(r"(?:^|;\s*)rfolio_uid=([a-zA-Z0-9_-]+)", cookie)
        return m.group(1) if m else ""

    def _send_json(self, status: int, data: Any, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, status: int, content_type: str, data: bytes, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (STATIC_DIR / clean).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        self._send_bytes(HTTPStatus.OK, mime or "application/octet-stream", target.read_bytes())

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        try:
            if path == "/api/auth/me":
                uid = self._get_session_uid()
                user = get_account(uid) if uid else None
                self._send_json(HTTPStatus.OK, {"user": user, "googleClientId": get_google_client_id()})
                return

            if path == "/api/health":
                binary, kind = find_tex_binary()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "compilerAvailable": bool(binary),
                        "compilerKind": kind,
                        "compilerPath": binary or "",
                        "envKeys": {
                            "openai": bool(os.environ.get("OPENAI_API_KEY")),
                            "nvidia": bool(get_nvidia_key_pool()),
                            "nvidiaCount": len(get_nvidia_key_pool()),
                            "gemini": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
                            "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                        },
                    },
                )
                return

            if path == "/api/templates":
                self._send_json(HTTPStatus.OK, {"templates": _list_templates()})
                return

            m_tpl_pdf = re.match(r"^/api/templates/([a-zA-Z0-9_-]+)/pdf$", path)
            if m_tpl_pdf:
                tdir = TEMPLATES_DIR / _safe_id(m_tpl_pdf.group(1))
                pdf_path = tdir / "preview.pdf"
                if not pdf_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Template preview PDF not found"})
                    return
                self._send_bytes(HTTPStatus.OK, "application/pdf", pdf_path.read_bytes())
                return

            if path == "/api/overleaf/search":
                q = qs.get("q", [""])[0]
                page = int(qs.get("page", ["0"])[0])
                tag = qs.get("tag", ["cv"])[0]
                data = search_overleaf_cv_templates(query=q, page=page, tag_filter=tag)
                self._send_json(HTTPStatus.OK, data)
                return

            if path == "/api/projects":
                projects = []
                for pdir in sorted(WORKSPACES_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                    if pdir.is_dir() and (pdir / "project.json").is_file():
                        meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
                        meta["hasPdf"] = (pdir / "build" / "main.pdf").is_file()
                        projects.append(meta)
                self._send_json(HTTPStatus.OK, {"projects": projects})
                return

            m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
            if m_proj:
                self._send_json(HTTPStatus.OK, {"project": _read_project(m_proj.group(1))})
                return

            m_pdf = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/pdf$", path)
            if m_pdf:
                pdir = _project_dir(m_pdf.group(1))
                pdf_path = pdir / "build" / "main.pdf"
                if not pdf_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "No compiled PDF yet"})
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    "application/pdf",
                    pdf_path.read_bytes(),
                    {"Content-Disposition": f'inline; filename="{pdir.name}.pdf"'},
                )
                return

            m_exp = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/export$", path)
            if m_exp:
                proj = _read_project(m_exp.group(1))
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for fname, content in proj["files"].items():
                        zf.writestr(fname, content)
                self._send_bytes(
                    HTTPStatus.OK,
                    "application/zip",
                    buf.getvalue(),
                    {"Content-Disposition": f'attachment; filename="{proj["id"]}.zip"'},
                )
                return

            if not path.startswith("/api/"):
                self._serve_static("index.html" if path == "/" else path)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            body = self._read_json_body()

            if path == "/api/auth/google":
                cred = str(body.get("credential") or "").strip()
                if not cred:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing Google credential"})
                    return
                user = verify_google_credential(cred)
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    {"Set-Cookie": f"rfolio_uid={user['uid']}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"},
                )
                return

            if path == "/api/auth/local":
                name = str(body.get("name") or "").strip()
                email = str(body.get("email") or "").strip()
                if not name and not email:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Name or email is required"})
                    return
                user = create_local_account(name=name or email.split("@")[0], email=email)
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    {"Set-Cookie": f"rfolio_uid={user['uid']}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000"},
                )
                return

            if path == "/api/auth/logout":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    {"Set-Cookie": "rfolio_uid=; Path=/; HttpOnly; Max-Age=0"},
                )
                return

            if path == "/api/auth/config":
                client_id = str(body.get("googleClientId") or "").strip()
                cfg_path = ROOT / "config.local.json"
                cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
                cfg["googleClientId"] = client_id
                cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
                self._send_json(HTTPStatus.OK, {"googleClientId": client_id})
                return

            if path == "/api/overleaf/import":
                url = str(body.get("url") or "").strip()
                imported = import_overleaf_template(url, CLS_LIBRARY_DIR)
                proj = _create_project(
                    name=imported["name"],
                    main_file=imported["mainFile"],
                    files=imported["files"],
                    source_url=imported["sourceUrl"],
                    template_slug="overleaf-imported",
                )
                # Compile immediately if possible
                pdir = _project_dir(proj["id"])
                compile_res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                proj = _read_project(proj["id"])
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "project": proj,
                        "compile": compile_res,
                        "documentClass": imported["documentClass"],
                        "githubUrl": imported["githubUrl"],
                    },
                )
                return

            if path == "/api/projects":
                slug = body.get("templateSlug")
                if slug:
                    tdir = TEMPLATES_DIR / _safe_id(slug)
                    meta_path = tdir / "meta.json"
                    if not meta_path.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Template '{slug}' not found"})
                        return
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    files = {
                        fp.name: fp.read_text(encoding="utf-8", errors="replace")
                        for fp in sorted(tdir.iterdir())
                        if fp.is_file() and fp.suffix.lower() in ALLOWED_SOURCE_EXTS
                    }
                    proj = _create_project(
                        name=body.get("name") or meta["name"],
                        main_file=meta["mainFile"],
                        files=files,
                        source_url=meta.get("sourceUrl", ""),
                        template_slug=slug,
                    )
                    pdir = _project_dir(proj["id"])
                    preview_pdf = tdir / "preview.pdf"
                    if preview_pdf.is_file():
                        (pdir / "build").mkdir(parents=True, exist_ok=True)
                        shutil.copy2(preview_pdf, pdir / "build" / "main.pdf")
                        compile_res = {"success": True, "engine": "cached", "durationMs": 0, "log": "", "errors": []}
                    else:
                        compile_res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                    self._send_json(HTTPStatus.OK, {"project": _read_project(proj["id"]), "compile": compile_res})
                    return

                name = str(body.get("name") or "Custom Resume")
                main_file = str(body.get("mainFile") or "main.tex")
                files = body.get("files") or {main_file: "\\documentclass{article}\n\\begin{document}\nHello!\n\\end{document}\n"}
                proj = _create_project(name=name, main_file=main_file, files=files)
                self._send_json(HTTPStatus.OK, {"project": proj})
                return

            m_comp = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/compile$", path)
            if m_comp:
                pid = m_comp.group(1)
                pdir = _project_dir(pid)
                proj = _read_project(pid)
                if isinstance(body.get("files"), dict):
                    _write_project_files(pdir, body["files"])
                if body.get("mainFile"):
                    meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
                    meta["mainFile"] = str(body["mainFile"])
                    meta["updatedAt"] = int(time.time())
                    (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
                proj = _read_project(pid)
                res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                res["pdfUrl"] = f"/api/projects/{pid}/pdf?t={int(time.time() * 1000)}" if res["success"] else ""
                self._send_json(HTTPStatus.OK, res)
                return

            m_syn = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/synctex$", path)
            if m_syn:
                pid = m_syn.group(1)
                pdir = _project_dir(pid)
                proj = _read_project(pid)
                syn_path = pdir / "build" / "main.synctex.gz"
                if not syn_path.is_file():
                    compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                hit = lookup_synctex(
                    syn_path,
                    page=int(body.get("page") or 1),
                    x_pt=float(body.get("xPt") or 0),
                    y_pt=float(body.get("yPt") or 0),
                    project_files=proj["files"],
                    clicked_text=str(body.get("clickedText") or ""),
                    line_text=str(body.get("lineText") or ""),
                )
                self._send_json(HTTPStatus.OK, {"match": hit})
                return

            m_up = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/upload$", path)
            if m_up:
                pid = m_up.group(1)
                pdir = _project_dir(pid)
                proj = _read_project(pid)
                files = dict(proj["files"])
                if body.get("zipBase64"):
                    raw_zip = base64.b64decode(body["zipBase64"])
                    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            fname = Path(info.filename).name
                            if Path(fname).suffix.lower() in ALLOWED_SOURCE_EXTS:
                                files[fname] = zf.read(info).decode("utf-8", errors="replace")
                elif body.get("filename") and isinstance(body.get("content"), str):
                    fname = str(body["filename"]).lstrip("/")
                    files[fname] = body["content"]
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Provide zipBase64 or filename+content"})
                    return
                _push_snapshot(pdir, f"Uploaded file(s)", proj["files"])
                _write_project_files(pdir, files)
                self._send_json(HTTPStatus.OK, {"project": _read_project(pid)})
                return

            m_rev = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/revert$", path)
            if m_rev:
                pid = m_rev.group(1)
                pdir = _project_dir(pid)
                snap_id = str(body.get("snapshotId") or "")
                history = json.loads((pdir / "history.json").read_text(encoding="utf-8"))
                match = next((h for h in history if h["id"] == snap_id), None)
                if not match:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Snapshot not found"})
                    return
                current = _read_project(pid)
                _push_snapshot(pdir, f"Before revert to {snap_id}", current["files"])
                _write_project_files(pdir, match["files"])
                res = compile_project(match["files"], current["mainFile"], pdir / "build" / "main.pdf")
                self._send_json(HTTPStatus.OK, {"project": _read_project(pid), "compile": res})
                return

            if path == "/api/resume/parse":
                filename = str(body.get("filename") or "resume.txt")
                data_b64 = str(body.get("dataBase64") or "")
                if not data_b64:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing file dataBase64"})
                    return
                parsed_resume = parse_resume_upload(filename, data_b64)
                self._send_json(HTTPStatus.OK, parsed_resume)
                return

            if path == "/api/ai/models":
                models = list_provider_models(
                    provider=str(body.get("provider") or "nvidia"),
                    api_key=str(body.get("apiKey") or ""),
                    base_url=str(body.get("baseUrl") or ""),
                )
                self._send_json(HTTPStatus.OK, {"models": models})
                return

            if path == "/api/ai/test":
                probe = test_provider_connection(
                    provider=str(body.get("provider") or "nvidia"),
                    model=str(body.get("model") or ""),
                    api_key=str(body.get("apiKey") or ""),
                    base_url=str(body.get("baseUrl") or ""),
                )
                self._send_json(HTTPStatus.OK, probe)
                return

            if path == "/api/ai/analyze-resume":
                pid = str(body.get("projectId") or "")
                proj = _read_project(pid)
                files = dict(body.get("files") if isinstance(body.get("files"), dict) else proj["files"])
                active_file = str(body.get("activeFile") or proj["mainFile"])
                resume_text = str(body.get("resumeText") or "").strip()
                if not resume_text:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "resumeText is required"})
                    return
                analysis = analyze_uploaded_resume(
                    provider=str(body.get("provider") or "nvidia"),
                    model=str(body.get("model") or ""),
                    api_key=str(body.get("apiKey") or ""),
                    base_url=str(body.get("baseUrl") or ""),
                    resume_text=resume_text,
                    active_file=active_file,
                    files=files,
                    job_description=str(body.get("jobDescription") or ""),
                    auto_fallback=bool(body.get("autoFallback", True)),
                )
                _append_conversation_turn(
                    _project_dir(pid),
                    {"role": "user", "text": "Analyze uploaded resume & ask clarifying questions."},
                    {"role": "assistant", "title": "Resume Analysis & Clarifying Questions", "text": analysis["summary"], "items": analysis.get("questions", [])},
                )
                self._send_json(HTTPStatus.OK, analysis)
                return

            if path == "/api/ai/review":
                pid = str(body.get("projectId") or "")
                proj = _read_project(pid)
                files = dict(body.get("files") if isinstance(body.get("files"), dict) else proj["files"])
                active_file = str(body.get("activeFile") or proj["mainFile"])
                review = review_resume_content(
                    provider=str(body.get("provider") or "nvidia"),
                    model=str(body.get("model") or ""),
                    api_key=str(body.get("apiKey") or ""),
                    base_url=str(body.get("baseUrl") or ""),
                    active_file=active_file,
                    files=files,
                    profile_text=str(body.get("profileText") or ""),
                    job_description=str(body.get("jobDescription") or ""),
                    auto_fallback=bool(body.get("autoFallback", True)),
                )
                _append_conversation_turn(
                    _project_dir(pid),
                    {"role": "user", "text": "Review resume and provide suggestions."},
                    {"role": "assistant", "title": "Resume Review & Suggestions", "text": review["summary"], "items": review.get("suggestions", [])},
                )
                self._send_json(HTTPStatus.OK, review)
                return

            if path == "/api/ai/edit":
                pid = str(body.get("projectId") or "")
                pdir = _project_dir(pid)
                proj = _read_project(pid)
                files = dict(body.get("files") if isinstance(body.get("files"), dict) else proj["files"])
                active_file = str(body.get("activeFile") or proj["mainFile"])

                ai_res = run_ai_resume_edit(
                    provider=str(body.get("provider") or "gemini"),
                    model=str(body.get("model") or ""),
                    api_key=str(body.get("apiKey") or ""),
                    base_url=str(body.get("baseUrl") or ""),
                    mode=str(body.get("mode") or "edit"),
                    instruction=str(body.get("instruction") or ""),
                    active_file=active_file,
                    files=files,
                    profile_text=str(body.get("profileText") or ""),
                    job_description=str(body.get("jobDescription") or ""),
                    compile_log=str(body.get("compileLog") or ""),
                    chat_history=body.get("chatHistory") if isinstance(body.get("chatHistory"), list) else None,
                    auto_fallback=bool(body.get("autoFallback", True)),
                )

                if ai_res.get("noChange") or not ai_res.get("updatedFiles"):
                    _append_conversation_turn(
                        pdir,
                        {"role": "user", "text": str(body.get("instruction") or body.get("mode") or "edit")},
                        {"role": "assistant", "title": f"AI Note ({ai_res.get('modelUsed', '')})", "text": ai_res["summary"]},
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "summary": ai_res["summary"],
                            "modelUsed": ai_res.get("modelUsed", ""),
                            "noChange": True,
                            "updatedFiles": {},
                            "project": _read_project(pid),
                            "compile": None,
                        },
                    )
                    return

                _push_snapshot(
                    pdir,
                    f"Before AI: {str(body.get('instruction') or body.get('mode') or 'edit')[:60]}",
                    files,
                )
                _append_conversation_turn(
                    pdir,
                    {"role": "user", "text": str(body.get("instruction") or body.get("mode") or "edit")},
                    {"role": "assistant", "title": f"Applied ({ai_res.get('modelUsed', '')})", "text": ai_res["summary"]},
                )
                merged_files = dict(files)
                merged_files.update(ai_res["updatedFiles"])
                _write_project_files(pdir, merged_files)

                meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
                meta["updatedAt"] = int(time.time())
                (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

                compile_res = None
                if body.get("autoCompile", True):
                    compile_res = compile_project(merged_files, proj["mainFile"], pdir / "build" / "main.pdf")
                    # Auto-heal 1 time if AI output triggered a LaTeX syntax/macro error
                    if not compile_res["success"] and str(body.get("mode") or "edit") != "fix":
                        try:
                            fix_res = run_ai_resume_edit(
                                provider=str(body.get("provider") or "gemini"),
                                model=str(body.get("model") or ""),
                                api_key=str(body.get("apiKey") or ""),
                                base_url=str(body.get("baseUrl") or ""),
                                mode="fix",
                                instruction="Fix all LaTeX compilation errors shown in the compiler log while preserving all resume content and template macros.",
                                active_file=active_file,
                                files=merged_files,
                                compile_log=compile_res.get("log", ""),
                                auto_fallback=bool(body.get("autoFallback", True)),
                            )
                            healed_files = dict(merged_files)
                            healed_files.update(fix_res["updatedFiles"])
                            healed_compile = compile_project(healed_files, proj["mainFile"], pdir / "build" / "main.pdf")
                            if healed_compile["success"] or len(healed_compile.get("errors", [])) < len(compile_res.get("errors", [])):
                                merged_files = healed_files
                                _write_project_files(pdir, merged_files)
                                compile_res = healed_compile
                                ai_res["summary"] = f"{ai_res['summary']} (Auto-fixed LaTeX syntax.)"
                        except Exception:
                            pass
                    if compile_res["success"]:
                        compile_res["pdfUrl"] = f"/api/projects/{pid}/pdf?t={int(time.time() * 1000)}"

                self._send_json(
                    HTTPStatus.OK,
                    {
                        "summary": ai_res["summary"],
                        "modelUsed": ai_res.get("modelUsed", ""),
                        "updatedFiles": ai_res["updatedFiles"],
                        "project": _read_project(pid),
                        "compile": compile_res,
                    },
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown POST endpoint"})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/auth/context":
            try:
                uid = self._get_session_uid()
                if not uid:
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Not signed in"})
                    return
                body = self._read_json_body()
                user = save_account_context(uid, body)
                self._send_json(HTTPStatus.OK, {"user": user})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
        if not m_proj:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown PUT endpoint"})
            return
        try:
            pid = m_proj.group(1)
            pdir = _project_dir(pid)
            proj = _read_project(pid)
            body = self._read_json_body()
            meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            if body.get("name"):
                meta["name"] = str(body["name"])
            if body.get("mainFile"):
                meta["mainFile"] = str(body["mainFile"])
            meta["updatedAt"] = int(time.time())
            (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            if isinstance(body.get("files"), dict):
                if body.get("snapshotReason"):
                    _push_snapshot(pdir, str(body["snapshotReason"]), proj["files"])
                _write_project_files(pdir, body["files"])
            self._send_json(HTTPStatus.OK, {"project": _read_project(pid)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
        if not m_proj:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown DELETE endpoint"})
            return
        try:
            pdir = _project_dir(m_proj.group(1))
            if pdir.is_dir():
                shutil.rmtree(pdir)
            self._send_json(HTTPStatus.OK, {"deleted": True})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})


def main() -> None:
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "0.0.0.0")
    server = ThreadingHTTPServer((host, port), StudioHandler)
    print(f"FolioForge AI Resume Studio running at http://localhost:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
