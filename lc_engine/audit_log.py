"""PII-free, free-text-free security audit event logger (`security_events` table)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional

from lc_engine.db import DB_LOCK, utc_now_iso

# Allowlist of safe metadata keys so free-text user content or secrets never enter security_events.
_SAFE_META_TYPES = (int, float, bool)
_MAX_META_STR_LEN = 96


def _sanitize_meta(meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(meta, dict):
        return {}
    clean: Dict[str, Any] = {}
    for k, v in meta.items():
        key = str(k or "").strip()[:48]
        if not key:
            continue
        if v is None or isinstance(v, _SAFE_META_TYPES):
            clean[key] = v
        elif isinstance(v, str):
            clean[key] = v[:_MAX_META_STR_LEN]
        elif isinstance(v, (list, tuple)):
            clean[key] = [
                item[:_MAX_META_STR_LEN] if isinstance(item, str) else item
                for item in v[:20]
                if item is None or isinstance(item, (int, float, bool, str))
            ]
    return clean


def record_security_event(
    conn: sqlite3.Connection,
    event: str,
    actor_id: Optional[int] = None,
    subject_id: Optional[int] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> int:
    """Append a structured, PII-free security event row. Works standalone or inside an open tx."""
    clean_event = str(event or "").strip()[:64]
    if not clean_event:
        raise ValueError("Security event name is required.")
    now = utc_now_iso()
    encoded_meta = json.dumps(_sanitize_meta(meta), separators=(",", ":"), ensure_ascii=False)
    with DB_LOCK:
        if conn.in_transaction:
            cur = conn.execute(
                """
                INSERT INTO security_events (at, actor_id, event, subject_id, meta_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now, actor_id, clean_event, subject_id, encoded_meta),
            )
            return int(cur.lastrowid or 0)
        with conn:
            cur = conn.execute(
                """
                INSERT INTO security_events (at, actor_id, event, subject_id, meta_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now, actor_id, clean_event, subject_id, encoded_meta),
            )
            return int(cur.lastrowid or 0)


def list_security_events(conn: sqlite3.Connection, limit: int = 200) -> List[Dict[str, Any]]:
    """Return recent security events with resolved display names (or 'Former member' if purged)."""
    safe_limit = max(1, min(int(limit or 200), 500))
    with DB_LOCK:
        rows = conn.execute(
            """
            SELECT e.id, e.at, e.actor_id, e.event, e.subject_id, e.meta_json,
                   a.display_name AS actor_display_name,
                   s.display_name AS subject_display_name
            FROM security_events e
            LEFT JOIN users a ON a.id = e.actor_id
            LEFT JOIN users s ON s.id = e.subject_id
            ORDER BY e.id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    out: List[Dict[str, Any]] = []
    for r in rows:
        try:
            meta = json.loads(r["meta_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except (TypeError, ValueError):
            meta = {}
        actor_name = (
            r["actor_display_name"]
            if r["actor_display_name"] is not None
            else ("Former member" if r["actor_id"] is not None else None)
        )
        subject_name = (
            r["subject_display_name"]
            if r["subject_display_name"] is not None
            else ("Former member" if r["subject_id"] is not None else None)
        )
        out.append(
            {
                "id": r["id"],
                "at": r["at"],
                "actor_id": r["actor_id"],
                "actor_name": actor_name,
                "event": r["event"],
                "subject_id": r["subject_id"],
                "subject_name": subject_name,
                "meta": meta,
            }
        )
    return out
