"""User account & saved resume context persistence (Google ID token verification + local profile fallback)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import requests

from storage import is_db_enabled, load_account_record, save_account_record

ACCOUNTS_DIR = Path(__file__).resolve().parent / "accounts"
ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)


def _safe_uid(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", raw)
    return cleaned or "guest"


def _account_path(uid: str) -> Path:
    return ACCOUNTS_DIR / f"{_safe_uid(uid)}.json"


def get_google_client_id() -> str:
    cfg_path = Path(__file__).resolve().parent / "config.local.json"
    env_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if env_id:
        return env_id
    if cfg_path.is_file():
        try:
            return str(json.loads(cfg_path.read_text(encoding="utf-8")).get("googleClientId") or "").strip()
        except Exception:
            pass
    return ""


def verify_google_credential(id_token: str) -> dict[str, Any]:
    """Verify a Google Identity Services ID token via Google's tokeninfo endpoint."""
    resp = requests.get(
        "https://oauth2.googleapis.com/tokeninfo",
        params={"id_token": id_token},
        timeout=10,
    )
    if resp.status_code != 200:
        raise ValueError(f"Invalid Google token ({resp.status_code}): {resp.text[:200]}")
    data = resp.json()
    expected_aud = get_google_client_id()
    if not expected_aud:
        raise ValueError("Google Sign-In is not configured on this server (missing GOOGLE_CLIENT_ID).")
    if data.get("aud") != expected_aud:
        raise ValueError("Google token audience mismatch.")
    if str(data.get("email_verified") or "").lower() != "true":
        raise ValueError("Google account email is not verified.")
    sub = str(data.get("sub") or "")
    if not sub:
        raise ValueError("Google token missing subject ID.")
    return upsert_account(
        uid=f"g_{sub}",
        name=str(data.get("name") or data.get("email") or "Google User"),
        email=str(data.get("email") or ""),
        picture=str(data.get("picture") or ""),
        provider="google",
    )


def create_local_account(name: str, email: str = "") -> dict[str, Any]:
    ident = (email or name).strip().lower()
    digest = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:16]
    return upsert_account(
        uid=f"l_{digest}",
        name=name.strip() or "Personal User",
        email=email.strip(),
        picture="",
        provider="local",
    )


def upsert_account(
    uid: str,
    name: str,
    email: str,
    picture: str,
    provider: str,
) -> dict[str, Any]:
    path = _account_path(uid)
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    elif is_db_enabled():
        existing = load_account_record(uid) or {}

    now = int(time.time())
    account = {
        "uid": _safe_uid(uid),
        "name": name or existing.get("name") or "User",
        "email": email or existing.get("email") or "",
        "picture": picture or existing.get("picture") or "",
        "provider": provider,
        "updatedAt": now,
        "context": existing.get("context") or {
            "profileText": "",
            "jdText": "",
            "uploadedResumeName": "",
        },
    }
    path.write_text(json.dumps(account, indent=2), encoding="utf-8")
    save_account_record(account)
    return account


def get_account(uid: str) -> dict[str, Any] | None:
    if not uid:
        return None
    path = _account_path(uid)
    if not path.is_file():
        acc = load_account_record(uid)
        if acc:
            path.write_text(json.dumps(acc, indent=2), encoding="utf-8")
        return acc
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_account_context(uid: str, context: dict[str, Any]) -> dict[str, Any]:
    acc = get_account(uid)
    if not acc:
        raise FileNotFoundError("Account not found")
    acc["context"] = {
        "profileText": str(context.get("profileText") or ""),
        "jdText": str(context.get("jdText") or ""),
        "uploadedResumeName": str(context.get("uploadedResumeName") or ""),
    }
    acc["updatedAt"] = int(time.time())
    _account_path(uid).write_text(json.dumps(acc, indent=2), encoding="utf-8")
    save_account_record(acc)
    return acc
