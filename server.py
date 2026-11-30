"""Overleaf AI Resume Studio — HTTP API & static IDE server."""

from __future__ import annotations

import base64
import gzip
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
from overleaf_client import fetch_overleaf_preview_pdf, import_overleaf_template, search_overleaf_cv_templates
from resume_parser import parse_resume_upload
from security import (
    ALLOWED_SOURCE_EXTS,
    build_cookie_header,
    can_access_project,
    check_rate_limit,
    new_workspace_id,
    parse_cookies,
    safe_error_message,
    safe_rel_path,
    sign_cookie_value,
    validate_latex_files,
    validate_latex_source,
    verify_cookie_value,
    verify_same_origin,
)
import seo_data
import seo_pages
from storage import (
    claim_workspace_projects,
    delete_project_record,
    hydrate_project_to_disk,
    is_db_enabled,
    list_owner_projects_meta,
    save_project_record,
)

ROOT = Path(__file__).resolve().parent
ANALYTICS_COUNTS: dict[str, int] = {}
MAX_BODY_BYTES = 12 * 1024 * 1024
TEMPLATES_DIR = ROOT / "templates"
WORKSPACES_DIR = ROOT / "workspaces"
CLS_LIBRARY_DIR = ROOT / "cls_library"
STATIC_DIR = ROOT / "static"

WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)


def _sanitize_project_payload(proj: dict[str, Any]) -> dict[str, Any]:
    out = dict(proj)
    out.pop("ownerId", None)
    out.pop("sourceUrl", None)
    return out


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
        hydrate_project_to_disk(project_id, WORKSPACES_DIR)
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
    cleaned = validate_latex_files(files)
    existing = {
        str(fp.relative_to(files_dir)).replace("\\", "/")
        for fp in files_dir.rglob("*")
        if fp.is_file()
    }
    for rel in existing - set(cleaned.keys()):
        try:
            target = safe_rel_path(files_dir, rel)
            if target.is_file():
                target.unlink()
        except ValueError:
            pass

    for rel, content in cleaned.items():
        target = safe_rel_path(files_dir, rel)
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


def _adopt_guest_projects(ws_id: str, uid: str) -> None:
    if not ws_id or not uid or ws_id == uid:
        return
    for pdir in WORKSPACES_DIR.iterdir():
        meta_path = pdir / "project.json"
        if pdir.is_dir() and meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("ownerId") == ws_id:
                    meta["ownerId"] = uid
                    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            except Exception:
                pass
    claim_workspace_projects(ws_id, uid)


def _create_project(
    name: str,
    main_file: str,
    files: dict[str, str],
    source_url: str = "",
    template_slug: str = "",
    owner_id: str = "",
) -> dict[str, Any]:
    pid = f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:24] or 'resume'}-{uuid.uuid4().hex[:6]}"
    pdir = _project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    meta = {
        "id": pid,
        "name": str(name)[:120],
        "mainFile": Path(str(main_file or "main.tex").lstrip("/")).name or "main.tex",
        "sourceUrl": source_url,
        "templateSlug": template_slug,
        "ownerId": owner_id,
        "createdAt": now,
        "updatedAt": now,
    }
    (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _write_project_files(pdir, files)
    _push_snapshot(pdir, "Initial template created", files)
    save_project_record(pdir)
    return _read_project(pid)


def _list_templates(include_files: bool = False) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not TEMPLATES_DIR.is_dir():
        return items
    for tdir in sorted(TEMPLATES_DIR.iterdir()):
        meta_path = tdir / "meta.json"
        if not tdir.is_dir() or not meta_path.is_file():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.pop("sourceUrl", None)
        if include_files:
            files = {}
            for fp in sorted(tdir.iterdir()):
                if fp.is_file() and fp.suffix.lower() in ALLOWED_SOURCE_EXTS:
                    files[fp.name] = fp.read_text(encoding="utf-8", errors="replace")
            meta["files"] = files
        meta["hasPreviewPdf"] = (tdir / "preview.pdf").is_file()
        items.append(meta)
    return items


class StudioHandler(BaseHTTPRequestHandler):
    server_version = "rfolio"
    sys_version = ""

    def version_string(self) -> str:
        return "rfolio"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")

    def _client_ip(self) -> str:
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return fwd or (self.client_address[0] if self.client_address else "unknown")

    def _get_session_uid(self) -> str:
        cookies = parse_cookies(self.headers)
        return verify_cookie_value(cookies.get("rfolio_uid", ""))

    def _get_workspace_id(self) -> str:
        cookies = parse_cookies(self.headers)
        return verify_cookie_value(cookies.get("rfolio_ws", ""))

    def _ensure_actor(self) -> tuple[str, str, str, str | None]:
        uid = self._get_session_uid()
        ws_id = self._get_workspace_id()
        set_ws_cookie: str | None = None
        if not ws_id and not uid:
            ws_id = new_workspace_id()
            set_ws_cookie = build_cookie_header("rfolio_ws", sign_cookie_value(ws_id), self.headers)
        actor = uid or ws_id
        return uid, ws_id, actor, set_ws_cookie

    def _require_project_access(self, pid: str) -> dict[str, Any]:
        proj = _read_project(pid)
        uid = self._get_session_uid()
        ws_id = self._get_workspace_id()
        if not can_access_project(proj, uid, ws_id, self._client_ip()):
            raise PermissionError("You do not have access to this workspace project.")
        return proj

    def _security_headers(self, content_type: str) -> dict[str, str]:
        hdrs = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        }
        if content_type.startswith("text/html"):
            hdrs["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://accounts.google.com https://www.googletagmanager.com; "
                "worker-src 'self' blob: https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net https://accounts.google.com; "
                "font-src 'self' data: https://fonts.gstatic.com; "
                "img-src 'self' data: blob: https:; "
                "connect-src 'self' https://cdn.jsdelivr.net https://accounts.google.com https://oauth2.googleapis.com https://www.google-analytics.com; "
                "frame-src 'self' https://accounts.google.com; "
                "frame-ancestors 'none'; "
                "base-uri 'self'; "
                "object-src 'none';"
            )
        return hdrs

    def _accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def _is_compressible(self, content_type: str) -> bool:
        ct = content_type.split(";")[0].strip().lower()
        return ct.startswith("text/") or ct in (
            "application/javascript",
            "application/json",
            "application/xml",
            "image/svg+xml",
        )

    def _send_json(self, status: int, data: Any, extra_headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(data).encode("utf-8")
        headers = self._security_headers("application/json")
        headers.update({"X-Robots-Tag": "noindex, nofollow", "Vary": "Accept-Encoding"})
        if extra_headers:
            headers.update(extra_headers)
        if len(raw) >= 512 and self._accepts_gzip():
            raw = gzip.compress(raw, compresslevel=5)
            headers["Content-Encoding"] = "gzip"
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        data: bytes,
        extra_headers: dict[str, str] | None = None,
        cache_control: str = "no-store",
    ) -> None:
        payload = data
        headers = self._security_headers(content_type)
        if extra_headers:
            headers.update(extra_headers)
        if len(payload) >= 512 and self._is_compressible(content_type) and self._accepts_gzip():
            payload = gzip.compress(payload, compresslevel=5)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache_control)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _send_html(self, status: int, html_body: str, cache_control: str = "public, max-age=300", extra_headers: dict[str, str] | None = None) -> None:
        self._send_bytes(
            status,
            "text/html; charset=utf-8",
            html_body.encode("utf-8"),
            extra_headers=extra_headers,
            cache_control=cache_control,
        )

    def _redirect(self, location: str, permanent: bool = True) -> None:
        self.send_response(HTTPStatus.MOVED_PERMANENTLY if permanent else HTTPStatus.FOUND)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise OverflowError("Request payload exceeds maximum allowed size")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(
        self,
        rel_path: str,
        extra_headers: dict[str, str] | None = None,
        cache_control: str = "no-cache, must-revalidate",
    ) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (STATIC_DIR / clean).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        if (mime or "").startswith("text/css"):
            css_text = re.sub(r"/\*.*?\*/", "", content.decode("utf-8", errors="replace"), flags=re.S)
            css_text = re.sub(r"\s+", " ", css_text).strip()
            content = css_text.encode("utf-8")
        self._send_bytes(HTTPStatus.OK, mime or "application/octet-stream", content, extra_headers=extra_headers, cache_control=cache_control)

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
                binary, _kind = find_tex_binary()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "compilerAvailable": bool(binary),
                        "dbPersistent": is_db_enabled(),
                        "envKeys": {
                            "openai": bool(os.environ.get("OPENAI_API_KEY")),
                            "nvidia": bool(get_nvidia_key_pool()),
                            "gemini": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
                            "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                        },
                    },
                )
                return

            if path == "/api/templates":
                self._send_json(HTTPStatus.OK, {"templates": _list_templates(include_files=False)})
                return

            m_tpl_pdf = re.match(r"^/api/templates/([a-zA-Z0-9_-]+)/pdf$", path)
            if m_tpl_pdf:
                tdir = TEMPLATES_DIR / _safe_id(m_tpl_pdf.group(1))
                pdf_path = tdir / "preview.pdf"
                if not pdf_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Template preview PDF not found"})
                    return
                self._send_bytes(HTTPStatus.OK, "application/pdf", pdf_path.read_bytes(), cache_control="public, max-age=86400")
                return

            if path == "/api/analytics/stats":
                if self._client_ip() not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Restricted endpoint"})
                    return
                self._send_json(HTTPStatus.OK, {"events": dict(ANALYTICS_COUNTS)})
                return

            if path == "/api/overleaf/search":
                if not check_rate_limit(self._client_ip(), "ol_search", 25, 60):
                    self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Rate limit exceeded. Wait a moment."})
                    return
                q = qs.get("q", [""])[0]
                page = int(qs.get("page", ["0"])[0])
                tag = qs.get("tag", ["cv"])[0]
                data = search_overleaf_cv_templates(query=q, page=page, tag_filter=tag)
                self._send_json(HTTPStatus.OK, data)
                return

            if path == "/api/overleaf/pdf":
                if not check_rate_limit(self._client_ip(), "ol_pdf", 120, 60):
                    self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Too many preview requests."})
                    return
                pdf_url = qs.get("url", [""])[0]
                raw_pdf = fetch_overleaf_preview_pdf(pdf_url)
                self._send_bytes(
                    HTTPStatus.OK,
                    "application/pdf",
                    raw_pdf,
                    {"Content-Disposition": 'inline; filename="template-preview.pdf"'},
                    cache_control="public, max-age=86400",
                )
                return

            if path == "/api/projects":
                uid, ws_id, _actor, set_ws_cookie = self._ensure_actor()
                client_ip = self._client_ip()
                seen_ids: set[str] = set()
                projects = []
                for meta in list_owner_projects_meta(uid, ws_id):
                    seen_ids.add(meta["id"])
                    projects.append(_sanitize_project_payload(meta))
                for pdir in sorted(WORKSPACES_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                    if pdir.is_dir() and (pdir / "project.json").is_file():
                        meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
                        if meta.get("id") in seen_ids or not can_access_project(meta, uid, ws_id, client_ip):
                            continue
                        meta["hasPdf"] = (pdir / "build" / "main.pdf").is_file()
                        projects.append(_sanitize_project_payload(meta))
                projects.sort(key=lambda x: int(x.get("updatedAt") or 0), reverse=True)
                hdrs = {"Set-Cookie": set_ws_cookie} if set_ws_cookie else None
                self._send_json(HTTPStatus.OK, {"projects": projects}, hdrs)
                return

            m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
            if m_proj:
                proj = self._require_project_access(m_proj.group(1))
                self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(proj)})
                return

            m_pdf = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/pdf$", path)
            if m_pdf:
                pid = m_pdf.group(1)
                proj = self._require_project_access(pid)
                pdir = _project_dir(pid)
                pdf_path = pdir / "build" / "main.pdf"
                if not pdf_path.is_file():
                    comp = compile_project(proj["files"], proj["mainFile"], pdf_path)
                    if comp.get("success") and pdf_path.is_file():
                        save_project_record(pdir)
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
                proj = self._require_project_access(m_exp.group(1))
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
                # Normalize trailing slashes on public SEO routes (301)
                if len(path) > 1 and path.endswith("/"):
                    loc = path.rstrip("/") + (f"?{parsed.query}" if parsed.query else "")
                    self._redirect(loc, permanent=True)
                    return

                base_url = seo_pages.get_base_url(self.headers)
                if path == "/robots.txt":
                    self._send_bytes(HTTPStatus.OK, "text/plain; charset=utf-8", seo_pages.render_robots_txt(base_url).encode("utf-8"), cache_control="public, max-age=3600")
                    return
                if path == "/sitemap.xml":
                    self._send_bytes(HTTPStatus.OK, "application/xml; charset=utf-8", seo_pages.render_sitemap_xml(base_url, _list_templates()).encode("utf-8"), cache_control="public, max-age=3600")
                    return
                if path == "/studio":
                    _uid, _ws, _actor, set_ws_cookie = self._ensure_actor()
                    hdrs = {"X-Robots-Tag": "noindex, nofollow"}
                    if set_ws_cookie:
                        hdrs["Set-Cookie"] = set_ws_cookie
                    self._serve_static("index.html", extra_headers=hdrs, cache_control="no-store")
                    return
                if path == "/":
                    if "home" not in qs and "landing" not in qs:
                        uid = self._get_session_uid()
                        if uid and get_account(uid):
                            self.send_response(HTTPStatus.FOUND)
                            self.send_header("Location", "/studio")
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                    self._send_html(HTTPStatus.OK, seo_pages.render_homepage(base_url, _list_templates()))
                    return
                if path == "/ai-resume-editor":
                    self._send_html(
                        HTTPStatus.OK,
                        seo_pages.render_feature_page(
                            base_url=base_url,
                            path="/ai-resume-editor",
                            title="AI Resume Editor — Upload & Edit Your Existing Resume | rfolio",
                            description="Upload your PDF, DOCX, TXT, or LaTeX resume and edit it with natural-language AI commands in rfolio without invented facts.",
                            eyebrow="AI RESUME EDITOR",
                            h1="AI Resume Editor for Real Resumes",
                            lead="Upload your existing resume, ask for targeted changes in plain language, inspect every LaTeX diff side-by-side with live PDF compilation, and export cleanly.",
                            cards=[
                                ("Targeted edits, not generic rewrites", "Modify individual bullets, reorder sections, swap metrics, or adjust phrasing while keeping every job title, date, and degree truthful."),
                                ("Live LaTeX & SyncTeX preview", "Double-click anywhere on the rendered PDF to jump straight to that LaTeX line, or toggle lines with Ctrl+/ in CodeMirror."),
                                ("Bring your own model or provider", "Switch seamlessly between NVIDIA NIM, OpenAI, Google Gemini, Anthropic Claude, local Ollama, or custom OpenAI-compatible endpoints."),
                            ],
                            prompts=[
                                '"Rewrite my internship bullets to highlight Python backend latency and PostgreSQL query tuning using only my uploaded resume facts."',
                                '"Make this resume fit cleanly on one page by tightening spacing and trimming redundant adjectives without deleting experience entries."',
                                '"Move Technical Skills directly below Summary and group skills into Languages, Backend, and Infrastructure."',
                                '"Convert this plain uploaded PDF into an ATS-safe single-column LaTeX layout."',
                            ],
                            cta_label="Upload & Edit in Studio",
                            cta_href="/studio?action=upload",
                            templates=_list_templates(),
                        ),
                    )
                    return
                if path == "/ai-resume-tailoring":
                    self._send_html(
                        HTTPStatus.OK,
                        seo_pages.render_feature_page(
                            base_url=base_url,
                            path="/ai-resume-tailoring",
                            title="Tailor Your Resume to Any Job Description with AI | rfolio",
                            description="Paste a target job description alongside your uploaded resume and tailor phrasing, skill grouping, and emphasis honestly in rfolio.",
                            eyebrow="JOB DESCRIPTION TAILORING",
                            h1="Tailor Your Resume to the Job Description",
                            lead="Keep your Master Profile attached in rfolio, paste a specific role description, and let AI align relevant experience and terminology without fabricating skills you do not have.",
                            cards=[
                                ("Role-aligned bullet framing", "Emphasizes the genuine projects and metrics in your background that directly match the hiring team's priorities."),
                                ("Zero keyword stuffing", "Surfaces authentic technical vocabulary from your uploaded work history so your resume stays convincing to both ATS parsers and hiring engineers."),
                                ("Snapshot history before every edit", "Every AI tailoring pass saves a reversible snapshot so you can maintain role-specific versions effortlessly."),
                            ],
                            prompts=[
                                '"Tailor my summary and top 3 project bullets to the attached Backend Engineer JD while keeping all dates and credentials strictly accurate."',
                                '"Check which genuine frameworks from my uploaded profile match the JD requirements and include missing truthful ones in Technical Skills."',
                                '"Highlight distributed systems and REST API work for this Distributed Systems role without lengthening the PDF past one page."',
                                '"Review how well my current LaTeX resume aligns with the target JD and list concrete factual gaps."',
                            ],
                            cta_label="Start Tailoring in Studio",
                            cta_href="/studio?action=upload",
                            templates=_list_templates(),
                        ),
                    )
                    return
                if path == "/ats-resume-builder":
                    self._send_html(
                        HTTPStatus.OK,
                        seo_pages.render_feature_page(
                            base_url=base_url,
                            path="/ats-resume-builder",
                            title="Free ATS-Friendly Resume Builder & LaTeX Compiler | rfolio",
                            description="Build clean, single-column ATS-readable PDF resumes with verified LaTeX templates, Tectonic XeTeX compilation, and AI review.",
                            eyebrow="ATS-ORIENTED BUILDER",
                            h1="Free ATS-Friendly Resume Builder",
                            lead="Applicant Tracking Systems choke on heavy graphics and fragmented multi-column text boxes. rfolio pairs machine-readable LaTeX typography with ATS compatibility review.",
                            cards=[
                                ("Machine-readable PDF text layer", "Tectonic XeTeX compilation produces crisp vector typography and clean top-to-bottom reading order with working hyperlinks."),
                                ("AI ATS compatibility audit", "Run an AI Review pass in Copilot to inspect heading clarity, quantifiable evidence, section ordering, and formatting issues."),
                                ("No hidden subscriptions or watermarks", "Export your compiled PDF or complete .tex source archive whenever you need it for free."),
                            ],
                            prompts=[
                                '"Run an ATS compatibility review on my current resume and list weak sections or missing evidence."',
                                '"Standardize all section headings to ATS conventions (Summary, Experience, Projects, Skills, Education) and fix spacing overflow."',
                                '"Quantify impact in each Experience bullet where my uploaded profile provides numbers, without inventing statistics."',
                                '"Check for any LaTeX compilation warnings, overfull boxes, or missing glyphs and fix them cleanly."',
                            ],
                            cta_label="Check & Build ATS Resume",
                            cta_href="/studio?template=jakes-resume",
                            templates=[t for t in _list_templates() if t.get("atsFriendly")],
                        ),
                    )
                    return
                if path == "/resume-templates":
                    self._send_html(HTTPStatus.OK, seo_pages.render_templates_hub(base_url, _list_templates(), query=qs.get("q", [""])[0]))
                    return
                if path.startswith("/resume-templates/"):
                    parts = [p for p in path.split("/") if p]
                    templates = _list_templates()
                    if len(parts) == 2:
                        cat_slug = parts[1]
                        if cat_slug in seo_data.CATEGORY_PAGES:
                            self._send_html(HTTPStatus.OK, seo_pages.render_category_page(base_url, cat_slug, templates))
                            return
                    elif len(parts) == 3:
                        cat_slug, tpl_slug = parts[1], parts[2]
                        tpl_match = next((t for t in templates if t.get("slug") == tpl_slug), None)
                        if tpl_match and tpl_slug in seo_data.TEMPLATE_ENRICHMENT:
                            canonical_cat = seo_data.TEMPLATE_ENRICHMENT[tpl_slug]["categorySlug"]
                            if cat_slug != canonical_cat:
                                self._redirect(f"/resume-templates/{canonical_cat}/{tpl_slug}", permanent=True)
                                return
                            self._send_html(HTTPStatus.OK, seo_pages.render_template_detail(base_url, tpl_match, templates))
                            return
                if path == "/resume-examples":
                    self._send_html(HTTPStatus.OK, seo_pages.render_examples_or_guides(base_url, "examples"))
                    return
                if path == "/resume-guides":
                    self._send_html(HTTPStatus.OK, seo_pages.render_examples_or_guides(base_url, "guides"))
                    return
                if path == "/open-source":
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                if path == "/privacy":
                    self._send_html(HTTPStatus.OK, seo_pages.render_privacy_page(base_url))
                    return
                if path == "/about":
                    self._send_html(HTTPStatus.OK, seo_pages.render_about_page(base_url))
                    return
                if path == "/blog":
                    self._send_html(HTTPStatus.OK, seo_pages.render_blog_index(base_url))
                    return
                if path.startswith("/blog/"):
                    bslug = path[len("/blog/"):].strip("/")
                    post = next((p for p in seo_data.BLOG_POSTS if p["slug"] == bslug), None)
                    if post:
                        self._send_html(HTTPStatus.OK, seo_pages.render_blog_post(base_url, post))
                        return

                self._serve_static(path)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
        except PermissionError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": safe_error_message(exc)})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": safe_error_message(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_error_message(exc)})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        try:
            if not verify_same_origin(self.headers):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin state-changing request rejected."})
                return

            client_ip = self._client_ip()
            if path.startswith("/api/ai/") and not check_rate_limit(client_ip, "ai", 30, 60):
                self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "AI rate limit exceeded. Please retry shortly."})
                return
            if path.endswith("/compile") and not check_rate_limit(client_ip, "compile", 35, 60):
                self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Compile rate limit exceeded. Please wait briefly."})
                return
            if path.startswith("/api/auth/") and not check_rate_limit(client_ip, "auth", 20, 60):
                self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Too many auth attempts."})
                return
            if path == "/api/analytics/event" and not check_rate_limit(client_ip, "analytics", 90, 60):
                self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Rate limit exceeded."})
                return

            body = self._read_json_body()

            if path == "/api/auth/google":
                cred = str(body.get("credential") or "").strip()
                if not cred:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing Google credential"})
                    return
                user = verify_google_credential(cred)
                ws_id = self._get_workspace_id()
                _adopt_guest_projects(ws_id, user["uid"])
                signed_uid = sign_cookie_value(user["uid"])
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    {"Set-Cookie": build_cookie_header("rfolio_uid", signed_uid, self.headers)},
                )
                return

            if path == "/api/auth/local":
                name = str(body.get("name") or "").strip()
                email = str(body.get("email") or "").strip()
                if not name and not email:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Name or email is required"})
                    return
                user = create_local_account(name=name or email.split("@")[0], email=email)
                ws_id = self._get_workspace_id()
                _adopt_guest_projects(ws_id, user["uid"])
                signed_uid = sign_cookie_value(user["uid"])
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    {"Set-Cookie": build_cookie_header("rfolio_uid", signed_uid, self.headers)},
                )
                return

            if path == "/api/auth/logout":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    {"Set-Cookie": build_cookie_header("rfolio_uid", "", self.headers, max_age=0)},
                )
                return

            if path == "/api/auth/config":
                if os.environ.get("RFOLIO_ALLOW_CLIENT_CONFIG") != "1":
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Server configuration cannot be altered remotely."})
                    return
                client_id = str(body.get("googleClientId") or "").strip()
                cfg_path = ROOT / "config.local.json"
                cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
                cfg["googleClientId"] = client_id
                cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
                self._send_json(HTTPStatus.OK, {"googleClientId": client_id})
                return

            if path == "/api/overleaf/import":
                if not check_rate_limit(client_ip, "ol_import", 15, 60):
                    self._send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Template import rate limit reached."})
                    return
                _uid, _ws, actor, set_ws_cookie = self._ensure_actor()
                url = str(body.get("url") or "").strip()
                imported = import_overleaf_template(url, CLS_LIBRARY_DIR)
                clean_files = validate_latex_files(imported["files"])
                proj = _create_project(
                    name=imported["name"],
                    main_file=imported["mainFile"],
                    files=clean_files,
                    source_url=imported["sourceUrl"],
                    template_slug="overleaf-imported",
                    owner_id=actor,
                )
                pdir = _project_dir(proj["id"])
                compile_res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                save_project_record(pdir)
                proj = _read_project(proj["id"])
                hdrs = {"Set-Cookie": set_ws_cookie} if set_ws_cookie else None
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "project": _sanitize_project_payload(proj),
                        "compile": compile_res,
                        "documentClass": imported["documentClass"],
                    },
                    hdrs,
                )
                return

            if path == "/api/projects":
                _uid, _ws, actor, set_ws_cookie = self._ensure_actor()
                hdrs = {"Set-Cookie": set_ws_cookie} if set_ws_cookie else None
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
                        source_url="",
                        template_slug=slug,
                        owner_id=actor,
                    )
                    pdir = _project_dir(proj["id"])
                    preview_pdf = tdir / "preview.pdf"
                    if preview_pdf.is_file():
                        (pdir / "build").mkdir(parents=True, exist_ok=True)
                        shutil.copy2(preview_pdf, pdir / "build" / "main.pdf")
                        compile_res = {"success": True, "engine": "cached", "durationMs": 0, "log": "", "errors": []}
                    else:
                        compile_res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                    save_project_record(pdir)
                    self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(_read_project(proj["id"])), "compile": compile_res}, hdrs)
                    return

                name = str(body.get("name") or "Custom Resume")
                main_file = str(body.get("mainFile") or "main.tex")
                files = body.get("files") or {main_file: "\\documentclass{article}\n\\begin{document}\nHello!\n\\end{document}\n"}
                proj = _create_project(name=name, main_file=main_file, files=files, owner_id=actor)
                self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(proj)}, hdrs)
                return

            m_comp = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/compile$", path)
            if m_comp:
                pid = m_comp.group(1)
                proj = self._require_project_access(pid)
                pdir = _project_dir(pid)
                if isinstance(body.get("files"), dict):
                    _write_project_files(pdir, body["files"])
                if body.get("mainFile"):
                    meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
                    meta["mainFile"] = Path(str(body["mainFile"]).lstrip("/")).name or "main.tex"
                    meta["updatedAt"] = int(time.time())
                    (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
                proj = _read_project(pid)
                res = compile_project(proj["files"], proj["mainFile"], pdir / "build" / "main.pdf")
                save_project_record(pdir)
                res["pdfUrl"] = f"/api/projects/{pid}/pdf?t={int(time.time() * 1000)}" if res["success"] else ""
                self._send_json(HTTPStatus.OK, res)
                return

            m_syn = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/synctex$", path)
            if m_syn:
                pid = m_syn.group(1)
                proj = self._require_project_access(pid)
                pdir = _project_dir(pid)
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
                proj = self._require_project_access(pid)
                pdir = _project_dir(pid)
                files = dict(proj["files"])
                if body.get("zipBase64"):
                    raw_zip = base64.b64decode(body["zipBase64"])
                    if len(raw_zip) > 10 * 1024 * 1024:
                        raise ValueError("ZIP upload exceeds 10 MB limit")
                    total_uncompressed = 0
                    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                        infos = [i for i in zf.infolist() if not i.is_dir()]
                        if len(infos) > 30:
                            raise ValueError("ZIP contains too many files (max 30)")
                        for info in infos:
                            total_uncompressed += info.file_size
                            if total_uncompressed > 10 * 1024 * 1024:
                                raise ValueError("Uncompressed ZIP contents exceed 10 MB limit")
                            fname = Path(info.filename).name
                            if Path(fname).suffix.lower() in ALLOWED_SOURCE_EXTS:
                                text_val = zf.read(info).decode("utf-8", errors="replace")
                                validate_latex_source(text_val, fname)
                                files[fname] = text_val
                elif body.get("filename") and isinstance(body.get("content"), str):
                    fname = Path(str(body["filename"]).lstrip("/")).name
                    if Path(fname).suffix.lower() not in ALLOWED_SOURCE_EXTS:
                        raise ValueError("Unsupported file extension")
                    validate_latex_source(body["content"], fname)
                    files[fname] = body["content"]
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Provide zipBase64 or filename+content"})
                    return
                _push_snapshot(pdir, "Uploaded file(s)", proj["files"])
                _write_project_files(pdir, files)
                save_project_record(pdir)
                self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(_read_project(pid))})
                return

            m_rev = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)/revert$", path)
            if m_rev:
                pid = m_rev.group(1)
                current = self._require_project_access(pid)
                pdir = _project_dir(pid)
                snap_id = str(body.get("snapshotId") or "")
                history = json.loads((pdir / "history.json").read_text(encoding="utf-8"))
                match = next((h for h in history if h["id"] == snap_id), None)
                if not match:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Snapshot not found"})
                    return
                _push_snapshot(pdir, f"Before revert to {snap_id}", current["files"])
                _write_project_files(pdir, match["files"])
                res = compile_project(match["files"], current["mainFile"], pdir / "build" / "main.pdf")
                save_project_record(pdir)
                self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(_read_project(pid)), "compile": res})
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
                proj = self._require_project_access(pid)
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
                save_project_record(_project_dir(pid))
                self._send_json(HTTPStatus.OK, analysis)
                return

            if path == "/api/ai/review":
                pid = str(body.get("projectId") or "")
                proj = self._require_project_access(pid)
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
                save_project_record(_project_dir(pid))
                self._send_json(HTTPStatus.OK, review)
                return

            if path == "/api/ai/edit":
                pid = str(body.get("projectId") or "")
                proj = self._require_project_access(pid)
                pdir = _project_dir(pid)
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
                    save_project_record(pdir)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "summary": ai_res["summary"],
                            "modelUsed": ai_res.get("modelUsed", ""),
                            "noChange": True,
                            "updatedFiles": {},
                            "project": _sanitize_project_payload(_read_project(pid)),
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
                merged_files.update(validate_latex_files(ai_res["updatedFiles"]))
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
                            healed_files.update(validate_latex_files(fix_res["updatedFiles"]))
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
                save_project_record(pdir)

                self._send_json(
                    HTTPStatus.OK,
                    {
                        "summary": ai_res["summary"],
                        "modelUsed": ai_res.get("modelUsed", ""),
                        "updatedFiles": ai_res["updatedFiles"],
                        "project": _sanitize_project_payload(_read_project(pid)),
                        "compile": compile_res,
                    },
                )
                return

            if path == "/api/analytics/event":
                ev = str(body.get("event") or "").strip()[:48]
                if ev and re.match(r"^[a-zA-Z0-9_.:-]+$", ev):
                    ANALYTICS_COUNTS[ev] = ANALYTICS_COUNTS.get(ev, 0) + 1
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown POST endpoint"})
        except PermissionError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": safe_error_message(exc)})
        except OverflowError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": safe_error_message(exc)})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": safe_error_message(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": safe_error_message(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_error_message(exc)})

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if not verify_same_origin(self.headers):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin state-changing request rejected."})
            return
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
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_error_message(exc)})
            return
        m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
        if not m_proj:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown PUT endpoint"})
            return
        try:
            pid = m_proj.group(1)
            proj = self._require_project_access(pid)
            pdir = _project_dir(pid)
            body = self._read_json_body()
            meta = json.loads((pdir / "project.json").read_text(encoding="utf-8"))
            if body.get("name"):
                meta["name"] = str(body["name"])[:120]
            if body.get("mainFile"):
                meta["mainFile"] = Path(str(body["mainFile"]).lstrip("/")).name or "main.tex"
            meta["updatedAt"] = int(time.time())
            (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            if isinstance(body.get("files"), dict):
                if body.get("snapshotReason"):
                    _push_snapshot(pdir, str(body["snapshotReason"]), proj["files"])
                _write_project_files(pdir, body["files"])
            save_project_record(pdir)
            self._send_json(HTTPStatus.OK, {"project": _sanitize_project_payload(_read_project(pid))})
        except PermissionError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": safe_error_message(exc)})
        except OverflowError as exc:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": safe_error_message(exc)})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": safe_error_message(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_error_message(exc)})

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if not verify_same_origin(self.headers):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin state-changing request rejected."})
            return
        m_proj = re.match(r"^/api/projects/([a-zA-Z0-9_-]+)$", path)
        if not m_proj:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown DELETE endpoint"})
            return
        try:
            pid = m_proj.group(1)
            self._require_project_access(pid)
            pdir = _project_dir(pid)
            if pdir.is_dir():
                shutil.rmtree(pdir)
            delete_project_record(pid)
            self._send_json(HTTPStatus.OK, {"deleted": True})
        except PermissionError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": safe_error_message(exc)})
        except FileNotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": safe_error_message(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": safe_error_message(exc)})


def main() -> None:
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "0.0.0.0")
    server = ThreadingHTTPServer((host, port), StudioHandler)
    print(f"FolioForge AI Resume Studio running at http://localhost:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
