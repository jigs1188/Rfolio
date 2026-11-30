"""Application security helpers: signed session/workspace cookies, SSRF validation, LaTeX sandboxing, CSRF, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
SECRET_FILE = ROOT / ".rfolio_secret"
ALLOWED_SOURCE_EXTS = (".tex", ".cls", ".sty", ".bib", ".bst", ".txt", ".md")

_SECRET_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, list[float]] = {}

DANGEROUS_LATEX_PATTERNS: list[tuple[str, str]] = [
    (r"\\write\s*18\b", r"\write18 shell execution"),
    (r"\\immediate\s*\\write", r"\immediate\write stream execution"),
    (r"\\openin\b", r"\openin file read primitive"),
    (r"\\openout\b", r"\openout file write primitive"),
    (r"\\read\b", r"\read stream primitive"),
    (r"\\input\s*\{\s*(?:/|~|\.\.)", r"\input with absolute or parent path"),
    (r"\\include\s*\{\s*(?:/|~|\.\.)", r"\include with absolute or parent path"),
    (r"\\verbatiminput\s*\{\s*(?:/|~|\.\.)", r"\verbatiminput with absolute or parent path"),
    (r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{\s*(?:shellesc|bashful|pythontex|catchfile)\s*\}", "shell-execution LaTeX package"),
    (r"\^\^[0-9a-fA-F]{2}", "TeX hex character escape obfuscation"),
]


def _get_secret() -> bytes:
    env_sec = os.environ.get("RFOLIO_SESSION_SECRET", "").strip()
    if env_sec:
        return env_sec.encode("utf-8")
    with _SECRET_LOCK:
        # Prefer Postgres-persisted secret when DATABASE_URL is configured so Render restarts preserve cookies
        try:
            from storage import get_or_create_meta_secret
            db_sec = get_or_create_meta_secret(lambda: secrets.token_hex(32))
            if db_sec:
                return db_sec.encode("utf-8")
        except Exception:
            pass
        if SECRET_FILE.is_file():
            return SECRET_FILE.read_bytes().strip()
        sec = secrets.token_hex(32).encode("utf-8")
        SECRET_FILE.write_bytes(sec)
        try:
            os.chmod(SECRET_FILE, 0o600)
        except OSError:
            pass
        return sec


def sign_cookie_value(raw_value: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_-]", "", raw_value)
    if not clean:
        raise ValueError("Invalid token value")
    sig = hmac.new(_get_secret(), clean.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{clean}.{sig}"


def verify_cookie_value(cookie_val: str) -> str:
    if not cookie_val or "." not in cookie_val:
        return ""
    val, sig = cookie_val.rsplit(".", 1)
    if not re.match(r"^[a-zA-Z0-9_-]+$", val) or not re.match(r"^[a-f0-9]{32}$", sig):
        return ""
    expected = hmac.new(_get_secret(), val.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    if hmac.compare_digest(sig, expected):
        return val
    return ""


def parse_cookies(headers: Any) -> dict[str, str]:
    raw = headers.get("Cookie") or ""
    out: dict[str, str] = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def new_workspace_id() -> str:
    return f"ws_{secrets.token_hex(12)}"


def build_cookie_header(name: str, value: str, headers: Any, max_age: int = 2592000) -> str:
    proto = (headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    secure = "; Secure" if proto == "https" else ""
    return f"{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}"


def safe_rel_path(base_dir: Path, rel_path: str) -> Path:
    clean = str(rel_path or "").replace("\\", "/").lstrip("/")
    if not clean or clean.startswith("/") or "\x00" in clean:
        raise ValueError("Invalid file path")
    rel = Path(clean)
    if ".." in rel.parts or any(p in ("", ".", "..") for p in rel.parts):
        raise ValueError("Path traversal rejected")
    if rel.suffix.lower() not in ALLOWED_SOURCE_EXTS:
        raise ValueError(f"Unsupported source extension: {rel.suffix or '(none)'}")
    resolved = (base_dir / rel).resolve()
    base_res = base_dir.resolve()
    if resolved != base_res and not str(resolved).startswith(str(base_res) + os.sep):
        raise ValueError("Path escapes workspace boundary")
    return resolved


def validate_latex_source(tex_source: str, filename: str = "main.tex") -> None:
    if not isinstance(tex_source, str):
        raise ValueError(f"Invalid content for {filename}")
    if len(tex_source) > 600_000:
        raise ValueError(f"LaTeX source '{filename}' exceeds maximum allowed size")
    if Path(filename).suffix.lower() not in (".tex", ".cls", ".sty", ".bib", ".bst"):
        return
    # Inspect non-comment lines to catch shell/file-read primitives cleanly
    active_lines = [ln for ln in tex_source.splitlines() if not ln.lstrip().startswith("%")]
    active = "\n".join(active_lines)
    for pattern, label in DANGEROUS_LATEX_PATTERNS:
        if re.search(pattern, active, re.I):
            raise ValueError(f"Blocked unsafe LaTeX directive ({label}) in {filename}")


def validate_latex_files(files: dict[str, str]) -> dict[str, str]:
    if not isinstance(files, dict) or not files:
        raise ValueError("Files map must be a non-empty object")
    if len(files) > 35:
        raise ValueError("Too many files in project")
    cleaned: dict[str, str] = {}
    for fname, content in files.items():
        if not isinstance(content, str):
            continue
        rel = str(fname).replace("\\", "/").lstrip("/")
        if ".." in Path(rel).parts or Path(rel).suffix.lower() not in ALLOWED_SOURCE_EXTS:
            continue
        validate_latex_source(content, rel)
        cleaned[rel] = content
    if not cleaned:
        raise ValueError("No valid allowed source files supplied")
    return cleaned


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_local: bool) -> bool:
    # Always block link-local / cloud metadata (169.254.0.0/16, fe80::/10) and multicast/unspecified
    if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
        return True
    if not allow_local and (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved):
        return True
    return False


def validate_outbound_url(url: str, *, allow_local: bool = False, allowed_hosts: set[str] | None = None) -> str:
    clean = (url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Invalid outbound URL scheme")
    if not allow_local and parsed.scheme != "https" and (parsed.hostname or "").lower() not in ("localhost", "127.0.0.1"):
        raise ValueError("External endpoints must use HTTPS")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Missing outbound hostname")
    if allowed_hosts and host not in allowed_hosts:
        raise ValueError("Target host is not in the permitted allowlist")
    if host in ("metadata.google.internal", "metadata", "169.254.169.254"):
        raise ValueError("Access to metadata endpoint is forbidden")

    # Reject literal forbidden IPs immediately
    try:
        lit_ip = ipaddress.ip_address(host)
        if _is_forbidden_ip(lit_ip, allow_local=allow_local and lit_ip.is_loopback):
            raise ValueError("Target IP address is restricted")
        return clean
    except ValueError as exc:
        if "restricted" in str(exc):
            raise

    # Resolve DNS and inspect all returned addresses against SSRF ranges
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname: {host}") from exc

    for info in infos:
        addr = info[4][0].split("%")[0]
        ip_obj = ipaddress.ip_address(addr)
        is_local_ok = allow_local and host in ("localhost", "127.0.0.1") and ip_obj.is_loopback
        if _is_forbidden_ip(ip_obj, allow_local=is_local_ok):
            raise ValueError("Resolved target IP is in a restricted network range")
    return clean


def check_rate_limit(client_ip: str, bucket: str, limit: int, window_sec: int) -> bool:
    now = time.monotonic()
    cutoff = now - window_sec
    key = f"{bucket}:{client_ip}"
    with _RATE_LOCK:
        hits = [t for t in _RATE_BUCKETS.get(key, []) if t > cutoff]
        if len(hits) >= limit:
            _RATE_BUCKETS[key] = hits
            return False
        hits.append(now)
        _RATE_BUCKETS[key] = hits
        if len(_RATE_BUCKETS) > 5000:
            # Prune cold buckets periodically
            for k in list(_RATE_BUCKETS.keys())[:1000]:
                if not _RATE_BUCKETS[k] or _RATE_BUCKETS[k][-1] <= cutoff:
                    _RATE_BUCKETS.pop(k, None)
    return True


def verify_same_origin(headers: Any) -> bool:
    sfs = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sfs == "cross-site":
        return False
    host = (headers.get("X-Forwarded-Host") or headers.get("Host") or "").split(",")[0].strip().lower()
    origin = (headers.get("Origin") or "").strip().lower()
    if origin:
        op = urlparse(origin).netloc.lower()
        if host and op != host:
            return False
    return True


def can_access_project(meta: dict[str, Any], uid: str, ws_id: str, client_ip: str) -> bool:
    owner = str(meta.get("ownerId") or "")
    if not owner:
        # Legacy pre-hardening local workspaces are readable only on loopback localhost
        return client_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
    return bool((uid and owner == uid) or (ws_id and owner == ws_id))


def safe_error_message(exc: Exception) -> str:
    msg = str(exc) or "Request failed"
    # Mask filesystem paths and potential bearer/API key prefixes
    msg = re.sub(r"/(?:home|usr|var|etc|tmp|app|opt|mnt)/[^\s'\"]+", "[path]", msg)
    msg = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "[path]", msg)
    msg = re.sub(r"(?:nvapi-|AIza|sk-|ghp_|Bearer\s+)[A-Za-z0-9._-]+", "[redacted]", msg)
    return msg[:260]
