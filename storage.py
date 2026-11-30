"""Optional PostgreSQL persistence layer (Neon / Supabase / any DATABASE_URL).

When DATABASE_URL is unset, rfolio uses fast local filesystem storage exclusively.
When DATABASE_URL is set (e.g. Render + free Neon/Supabase Postgres), projects,
LaTeX files, version snapshots, chat histories, compiled PDFs, and user accounts
sync cleanly to Postgres so container sleep/redeploys never wipe user data.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from security import ALLOWED_SOURCE_EXTS, safe_rel_path

try:
    import psycopg
except ImportError:
    psycopg = None  # type: ignore[assignment]

_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY = False


def get_database_url() -> str:
    return (os.environ.get("DATABASE_URL") or "").strip()


def is_db_enabled() -> bool:
    return bool(get_database_url() and psycopg is not None)


def _connect():
    url = get_database_url()
    if not url or psycopg is None:
        raise RuntimeError("PostgreSQL persistence not enabled")
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if "sslmode=" not in url and "localhost" not in url and "127.0.0.1" not in url:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}sslmode=require"
    return psycopg.connect(url, autocommit=True, connect_timeout=10)


def ensure_schema() -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY or not is_db_enabled():
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS rfolio_projects (
                        id TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL DEFAULT '',
                        name TEXT NOT NULL,
                        main_file TEXT NOT NULL,
                        template_slug TEXT NOT NULL DEFAULT '',
                        files_json TEXT NOT NULL,
                        history_json TEXT NOT NULL DEFAULT '[]',
                        conversations_json TEXT NOT NULL DEFAULT '[]',
                        pdf_bytes BYTEA,
                        synctex_bytes BYTEA,
                        created_at BIGINT NOT NULL,
                        updated_at BIGINT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_rfolio_projects_owner
                        ON rfolio_projects (owner_id, updated_at DESC);
                    CREATE TABLE IF NOT EXISTS rfolio_accounts (
                        uid TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        email TEXT NOT NULL DEFAULT '',
                        picture TEXT NOT NULL DEFAULT '',
                        provider TEXT NOT NULL DEFAULT 'local',
                        context_json TEXT NOT NULL DEFAULT '{}',
                        updated_at BIGINT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS rfolio_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
        _SCHEMA_READY = True


def get_or_create_meta_secret(generator_fn) -> str | None:
    if not is_db_enabled():
        return None
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM rfolio_meta WHERE key = 'session_secret'")
            row = cur.fetchone()
            if row and row[0]:
                return str(row[0]).strip()
            new_val = generator_fn()
            cur.execute(
                """
                INSERT INTO rfolio_meta (key, value)
                VALUES ('session_secret', %s)
                ON CONFLICT (key) DO NOTHING
                """,
                (new_val,),
            )
            cur.execute("SELECT value FROM rfolio_meta WHERE key = 'session_secret'")
            row2 = cur.fetchone()
            return str(row2[0]).strip() if row2 and row2[0] else new_val


def save_project_record(pdir: Path) -> None:
    if not is_db_enabled():
        return
    meta_path = pdir / "project.json"
    if not meta_path.is_file():
        return
    ensure_schema()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    files: dict[str, str] = {}
    files_dir = pdir / "files"
    if files_dir.is_dir():
        for fp in sorted(files_dir.rglob("*")):
            if fp.is_file() and fp.suffix.lower() in ALLOWED_SOURCE_EXTS:
                rel = str(fp.relative_to(files_dir)).replace("\\", "/")
                files[rel] = fp.read_text(encoding="utf-8", errors="replace")

    history_raw = (pdir / "history.json").read_text(encoding="utf-8") if (pdir / "history.json").is_file() else "[]"
    convs_raw = (pdir / "conversations.json").read_text(encoding="utf-8") if (pdir / "conversations.json").is_file() else "[]"
    pdf_path = pdir / "build" / "main.pdf"
    syn_path = pdir / "build" / "main.synctex.gz"
    pdf_data = pdf_path.read_bytes() if pdf_path.is_file() and pdf_path.stat().st_size <= 8 * 1024 * 1024 else None
    syn_data = syn_path.read_bytes() if syn_path.is_file() and syn_path.stat().st_size <= 8 * 1024 * 1024 else None

    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rfolio_projects (
                    id, owner_id, name, main_file, template_slug,
                    files_json, history_json, conversations_json,
                    pdf_bytes, synctex_bytes, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    name = EXCLUDED.name,
                    main_file = EXCLUDED.main_file,
                    template_slug = EXCLUDED.template_slug,
                    files_json = EXCLUDED.files_json,
                    history_json = EXCLUDED.history_json,
                    conversations_json = EXCLUDED.conversations_json,
                    pdf_bytes = COALESCE(EXCLUDED.pdf_bytes, rfolio_projects.pdf_bytes),
                    synctex_bytes = COALESCE(EXCLUDED.synctex_bytes, rfolio_projects.synctex_bytes),
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    str(meta["id"]),
                    str(meta.get("ownerId") or ""),
                    str(meta.get("name") or "Resume"),
                    str(meta.get("mainFile") or "main.tex"),
                    str(meta.get("templateSlug") or ""),
                    json.dumps(files),
                    history_raw,
                    convs_raw,
                    pdf_data,
                    syn_data,
                    int(meta.get("createdAt") or 0),
                    int(meta.get("updatedAt") or 0),
                ),
            )


def hydrate_project_to_disk(project_id: str, work_dir: Path) -> bool:
    if not is_db_enabled():
        return False
    clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
    if not clean_id:
        return False
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, owner_id, name, main_file, template_slug,
                       files_json, history_json, conversations_json,
                       pdf_bytes, synctex_bytes, created_at, updated_at
                FROM rfolio_projects
                WHERE id = %s
                """,
                (clean_id,),
            )
            row = cur.fetchone()
    if not row:
        return False

    (
        pid,
        owner_id,
        name,
        main_file,
        tpl_slug,
        files_json,
        history_json,
        convs_json,
        pdf_bytes,
        synctex_bytes,
        created_at,
        updated_at,
    ) = row
    pdir = work_dir / pid
    pdir.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": pid,
        "name": name,
        "mainFile": main_file,
        "templateSlug": tpl_slug,
        "ownerId": owner_id,
        "createdAt": created_at,
        "updatedAt": updated_at,
    }
    (pdir / "project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    (pdir / "history.json").write_text(history_json or "[]", encoding="utf-8")
    (pdir / "conversations.json").write_text(convs_json or "[]", encoding="utf-8")

    files_dir = pdir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    try:
        files_map = json.loads(files_json or "{}")
    except Exception:
        files_map = {}
    for rel, content in files_map.items():
        if not isinstance(content, str):
            continue
        try:
            target = safe_rel_path(files_dir, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except ValueError:
            pass

    if pdf_bytes:
        (pdir / "build").mkdir(parents=True, exist_ok=True)
        (pdir / "build" / "main.pdf").write_bytes(bytes(pdf_bytes))
    if synctex_bytes:
        (pdir / "build").mkdir(parents=True, exist_ok=True)
        (pdir / "build" / "main.synctex.gz").write_bytes(bytes(synctex_bytes))
    return True


def list_owner_projects_meta(uid: str, ws_id: str) -> list[dict[str, Any]]:
    if not is_db_enabled():
        return []
    owners = [o for o in (uid, ws_id) if o]
    if not owners:
        return []
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, owner_id, name, main_file, template_slug,
                       created_at, updated_at, (pdf_bytes IS NOT NULL) AS has_pdf
                FROM rfolio_projects
                WHERE owner_id = ANY(%s)
                ORDER BY updated_at DESC
                """,
                (owners,),
            )
            rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "ownerId": r[1],
            "name": r[2],
            "mainFile": r[3],
            "templateSlug": r[4],
            "createdAt": r[5],
            "updatedAt": r[6],
            "hasPdf": bool(r[7]),
        }
        for r in rows
    ]


def delete_project_record(project_id: str) -> None:
    if not is_db_enabled():
        return
    clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
    if not clean_id:
        return
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM rfolio_projects WHERE id = %s", (clean_id,))


def claim_workspace_projects(old_owner_id: str, new_owner_id: str) -> None:
    if not is_db_enabled() or not old_owner_id or not new_owner_id or old_owner_id == new_owner_id:
        return
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE rfolio_projects SET owner_id = %s WHERE owner_id = %s",
                (new_owner_id, old_owner_id),
            )


def save_account_record(account: dict[str, Any]) -> None:
    if not is_db_enabled():
        return
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rfolio_accounts (uid, name, email, picture, provider, context_json, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (uid) DO UPDATE SET
                    name = EXCLUDED.name,
                    email = EXCLUDED.email,
                    picture = EXCLUDED.picture,
                    provider = EXCLUDED.provider,
                    context_json = EXCLUDED.context_json,
                    updated_at = EXCLUDED.updated_at
                """,
                (
                    str(account["uid"]),
                    str(account.get("name") or "User"),
                    str(account.get("email") or ""),
                    str(account.get("picture") or ""),
                    str(account.get("provider") or "local"),
                    json.dumps(account.get("context") or {}),
                    int(account.get("updatedAt") or 0),
                ),
            )


def load_account_record(uid: str) -> dict[str, Any] | None:
    if not is_db_enabled() or not uid:
        return None
    clean_uid = re.sub(r"[^a-zA-Z0-9_-]", "", uid)
    if not clean_uid:
        return None
    ensure_schema()
    with _connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT uid, name, email, picture, provider, context_json, updated_at
                FROM rfolio_accounts
                WHERE uid = %s
                """,
                (clean_uid,),
            )
            row = cur.fetchone()
    if not row:
        return None
    try:
        ctx = json.loads(row[5] or "{}")
    except Exception:
        ctx = {}
    return {
        "uid": row[0],
        "name": row[1],
        "email": row[2],
        "picture": row[3],
        "provider": row[4],
        "updatedAt": int(row[6] or 0),
        "context": ctx,
    }
