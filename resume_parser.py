"""Extract plain text from uploaded .pdf, .docx, .txt, .md, and .tex resumes."""

from __future__ import annotations

import base64
import io
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))


def _extract_pdf_text(raw_bytes: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw_bytes))
    pages: list[str] = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        if txt.strip():
            pages.append(txt.strip())
    return "\n\n".join(pages).strip()


def _extract_docx_text(raw_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("Invalid .docx archive: missing word/document.xml")
        info = zf.getinfo("word/document.xml")
        if info.file_size > 10 * 1024 * 1024:
            raise ValueError(".docx content exceeds maximum allowed size")
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for para in root.iter():
        if para.tag.endswith("}p"):
            runs = [node.text for node in para.iter() if node.tag.endswith("}t") and node.text]
            line = "".join(runs).strip()
            if line:
                paragraphs.append(line)
    return "\n".join(paragraphs).strip()


def parse_resume_upload(filename: str, data_base64: str) -> dict[str, object]:
    """Decode base64 file bytes and extract readable resume text."""
    ext = Path(filename).suffix.lower()
    if len(data_base64) > 14 * 1024 * 1024:
        raise ValueError("Uploaded resume exceeds maximum allowed size (10 MB).")
    raw_bytes = base64.b64decode(data_base64)
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise ValueError("Uploaded resume exceeds maximum allowed size (10 MB).")

    if ext == ".pdf":
        text = _extract_pdf_text(raw_bytes)
    elif ext == ".docx":
        text = _extract_docx_text(raw_bytes)
    elif ext in (".txt", ".md", ".tex", ".rtf", ".json"):
        text = raw_bytes.decode("utf-8", errors="replace").strip()
    else:
        raise ValueError(f"Unsupported resume file type '{ext}'. Upload .pdf, .docx, .txt, .md, or .tex.")

    if not text:
        raise ValueError(
            f"Could not extract any selectable text from '{filename}'. If it is a scanned image PDF, paste the text directly."
        )

    return {
        "filename": Path(filename).name,
        "charCount": len(text),
        "extractedText": text,
    }
