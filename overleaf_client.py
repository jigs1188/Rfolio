"""Reverse-engineered Overleaf public gallery search & template source extractor."""

from __future__ import annotations

import html
import io
import re
import threading
import urllib.parse
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

import requests

from security import ALLOWED_SOURCE_EXTS, validate_latex_source, validate_outbound_url

_PDF_PREVIEW_CACHE: OrderedDict[str, bytes] = OrderedDict()
_PDF_CACHE_LOCK = threading.Lock()

ALGOLIA_APP_ID = "SK53GL4JLY"
ALGOLIA_API_KEY = "9ac63d917afab223adbd2cd09ad0eb17"
ALGOLIA_URL = f"https://{ALGOLIA_APP_ID}-dsn.algolia.net/1/indexes/gallery-production/query"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}


def search_overleaf_cv_templates(
    query: str = "",
    page: int = 0,
    hits_per_page: int = 18,
    tag_filter: str = "cv",
) -> dict[str, Any]:
    """Query Overleaf's public Algolia gallery index for CV and Resume templates."""
    facet_filters: list[Any] = []
    if tag_filter == "cv":
        facet_filters.append(["tags.title:CVs and résumés", "tags.title:Résumé / CV"])
    elif tag_filter == "cover-letter":
        facet_filters.append(["tags.title:Formal letters", "tags.title:Cover Letter"])

    payload: dict[str, Any] = {
        "query": query.strip(),
        "page": max(0, int(page)),
        "hitsPerPage": min(40, max(1, int(hits_per_page))),
    }
    if facet_filters:
        payload["facetFilters"] = facet_filters

    resp = requests.post(
        ALGOLIA_URL,
        headers={
            "X-Algolia-Application-Id": ALGOLIA_APP_ID,
            "X-Algolia-API-Key": ALGOLIA_API_KEY,
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()

    items = []
    for hit in data.get("hits", []):
        url = hit.get("url") or ""
        if url.startswith("/"):
            url = "https://www.overleaf.com" + url
        raw_img = (hit.get("imageUrl") or "").strip()
        if raw_img.startswith("data:image/"):
            raw_img = re.sub(r"\s+", "", raw_img)
        items.append(
            {
                "id": hit.get("objectID") or url.rstrip("/").split("/")[-1],
                "title": hit.get("title") or "Untitled Template",
                "author": hit.get("author") or "Unknown",
                "description": hit.get("description") or "",
                "url": url,
                "pdfUrl": f"{url}.pdf" if url else "",
                "imageUrl": raw_img,
                "tags": [t.get("title") for t in hit.get("tags", []) if isinstance(t, dict) and t.get("title")],
                "featured": bool(hit.get("featured")),
            }
        )

    return {
        "items": items,
        "total": data.get("nbHits", 0),
        "page": data.get("page", 0),
        "nbPages": data.get("nbPages", 1),
    }


def _find_matching_cls(doc_class: str, cls_library_dir: Path) -> dict[str, str]:
    """Attach a bundled .cls file if the imported template depends on a known custom class."""
    attached: dict[str, str] = {}
    if not doc_class or not cls_library_dir.exists():
        return attached
    candidate = cls_library_dir / f"{doc_class}.cls"
    if candidate.is_file():
        attached[f"{doc_class}.cls"] = candidate.read_text(encoding="utf-8")
    return attached


def _fetch_github_companion_files(github_url: str, existing_files: dict[str, str]) -> dict[str, str]:
    """Safely fetch companion .cls/.sty/.bib/sub-.tex files from an Overleaf template's linked GitHub repo."""
    m = re.match(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/|$)", (github_url or "").strip())
    if not m:
        return {}
    owner, repo = m.group(1), m.group(2)
    extra: dict[str, str] = {}
    for branch in ("main", "master"):
        zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
        try:
            validate_outbound_url(zip_url, allow_local=False, allowed_hosts={"github.com", "codeload.github.com"})
            r = requests.get(zip_url, headers=HEADERS, timeout=15, allow_redirects=True)
            if r.status_code != 200 or len(r.content) > 8 * 1024 * 1024:
                continue
            with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                if len(infos) > 80:
                    infos = infos[:80]
                for info in infos:
                    if info.file_size > 400_000:
                        continue
                    fname = Path(info.filename).name
                    if not fname or fname in existing_files:
                        continue
                    if Path(fname).suffix.lower() in (".cls", ".sty", ".bib", ".bst", ".tex"):
                        text = zf.read(info).decode("utf-8", errors="replace")
                        validate_latex_source(text, fname)
                        extra[fname] = text
            if extra:
                break
        except Exception:
            continue
    return extra


def import_overleaf_template(url: str, cls_library_dir: Path) -> dict[str, Any]:
    """Fetch a public Overleaf template page and extract its LaTeX source & metadata."""
    clean_url = validate_outbound_url(url.strip(), allow_local=False, allowed_hosts={"www.overleaf.com", "overleaf.com"})
    if not clean_url.startswith(("https://www.overleaf.com/", "https://overleaf.com/")):
        raise ValueError("URL must start with https://www.overleaf.com/")

    resp = requests.get(clean_url, headers=HEADERS, timeout=20, allow_redirects=False)
    if 300 <= resp.status_code < 400 and resp.headers.get("Location"):
        redir = urllib.parse.urljoin(clean_url, resp.headers["Location"])
        validate_outbound_url(redir, allow_local=False, allowed_hosts={"www.overleaf.com", "overleaf.com"})
        resp = requests.get(redir, headers=HEADERS, timeout=20, allow_redirects=False)
    resp.raise_for_status()
    raw = resp.text

    title_m = re.search(r'<meta[^>]+name="twitter:title"[^>]+content="([^"]*)"', raw)
    title = html.unescape(title_m.group(1)).strip() if title_m else clean_url.rstrip("/").split("/")[-2]

    desc_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', raw)
    description = html.unescape(desc_m.group(1)).strip() if desc_m else ""

    img_m = re.search(r'<meta[^>]+name="image"[^>]+content="([^"]+)"', raw)
    preview_image = html.unescape(img_m.group(1)) if img_m else ""

    mf_m = re.search(r"mainFile=([^&\"]+)", html.unescape(raw))
    main_file = urllib.parse.unquote(mf_m.group(1)) if mf_m else "main.tex"
    if not main_file.endswith(".tex"):
        main_file = "main.tex"

    src_m = re.search(r'id="modalViewSource".*?<pre><code>(.*?)</code></pre>', raw, re.S)
    if not src_m:
        raise ValueError("Could not find public LaTeX source (#modalViewSource) on this Overleaf page.")

    tex_source = html.unescape(src_m.group(1))
    dc_m = re.search(r"\\documentclass(?:\[[^\]]*\])?\{([^\}]+)\}", tex_source)
    doc_class = dc_m.group(1).strip() if dc_m else "article"

    files: dict[str, str] = {main_file: tex_source}
    files.update(_find_matching_cls(doc_class, cls_library_dir))

    # Extract external repo links (e.g., GitHub) to resolve companion .cls/.sty files cleanly
    gh_m = re.search(r'href="(https://github\.com/[^"]+)"', raw)
    github_url = gh_m.group(1) if gh_m else ""
    if github_url:
        companions = _fetch_github_companion_files(github_url, files)
        for fname, content in companions.items():
            files.setdefault(fname, content)

    return {
        "name": title,
        "description": description,
        "sourceUrl": clean_url,
        "pdfUrl": f"{clean_url.rstrip('/')}.pdf",
        "previewImage": preview_image,
        "mainFile": main_file,
        "documentClass": doc_class,
        "githubUrl": github_url,
        "files": files,
    }


def fetch_overleaf_preview_pdf(pdf_url: str) -> bytes:
    """Safely fetch and cache a public Overleaf template preview PDF."""
    clean_url = validate_outbound_url(
        (pdf_url or "").strip(),
        allow_local=False,
        allowed_hosts={"www.overleaf.com", "overleaf.com"},
    )
    parsed = urllib.parse.urlparse(clean_url)
    if not parsed.path.startswith("/latex/templates/") or not parsed.path.endswith(".pdf"):
        raise ValueError("Invalid template PDF URL.")

    with _PDF_CACHE_LOCK:
        cached = _PDF_PREVIEW_CACHE.get(clean_url)
        if cached:
            _PDF_PREVIEW_CACHE.move_to_end(clean_url)
            return cached

    resp = requests.get(clean_url, headers=HEADERS, timeout=20, allow_redirects=False)
    if 300 <= resp.status_code < 400 and resp.headers.get("Location"):
        redir = urllib.parse.urljoin(clean_url, resp.headers["Location"])
        validate_outbound_url(redir, allow_local=False, allowed_hosts={"www.overleaf.com", "overleaf.com"})
        resp = requests.get(redir, headers=HEADERS, timeout=20, allow_redirects=False)
    resp.raise_for_status()
    raw = resp.content
    if len(raw) > 8 * 1024 * 1024 or not raw.startswith(b"%PDF"):
        raise ValueError("Remote resource is not a valid preview PDF.")

    with _PDF_CACHE_LOCK:
        _PDF_PREVIEW_CACHE[clean_url] = raw
        _PDF_PREVIEW_CACHE.move_to_end(clean_url)
        while len(_PDF_PREVIEW_CACHE) > 80:
            _PDF_PREVIEW_CACHE.popitem(last=False)
    return raw
