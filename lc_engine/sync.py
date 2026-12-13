"""3-way GitHub pack sync engine with offline fetcher injection and atomic apply."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Union

from lc_engine.graph import validate_catalog
from lc_engine.icons import is_valid_icon_name, normalize_icon_name, parse_svg_icon_text
from lc_engine.packs import (
    STORAGE_CORE,
    _search_dirs_with_storage,
    compute_content_hash,
    get_pack_search_dirs,
    get_packs_dir,
    load_catalog,
    normalize_pack_deps,
)

try:
    from lc_engine.db import DB_LOCK, DB_OPERATIONAL_ERRORS
except ImportError:
    DB_LOCK = threading.RLock()
    DB_OPERATIONAL_ERRORS = (sqlite3.OperationalError,)

_SYNC_LOCK = threading.Lock()
_SYNC_SESSIONS: dict[str, dict[str, Any]] = {}
_SESSION_TTL_SECONDS = 3600
_MAX_SYNC_SESSIONS = 64

MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_EXTRACTED_BYTES = 50 * 1024 * 1024
MAX_ENTRY_BYTES = 5 * 1024 * 1024
MAX_ZIP_ENTRIES = 5000

_PACK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_GITHUB_URL_RE = re.compile(
    r"^https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:/tree/([^/?#]+)(?:/([^?#]*))?)?/?$"
)
_SHORTHAND_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")


def _validate_pack_id(pack_id: Any) -> str:
    pid = str(pack_id or "").strip()
    if not _PACK_ID_RE.fullmatch(pid):
        raise ValueError(
            f"Invalid pack_id {pack_id!r}. Must start with an alphanumeric character and contain only letters, digits, '_' or '-'."
        )
    return pid


def _resolve_contained(root: Path, *parts: str) -> Path:
    """Resolve root / parts and verify the result remains strictly inside root."""
    root_resolved = root.resolve()
    for part in parts:
        if "\x00" in part:
            raise ValueError("Invalid null byte in path.")
    target = root_resolved.joinpath(*parts).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Unsafe path escapes base directory: {'/'.join(parts)!r}") from exc
    return target


def _copy_bounded(src: Any, dst: Any, max_bytes: int, label: str) -> int:
    total = 0
    while True:
        chunk = src.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"{label} exceeds safety limit of {max_bytes} bytes.")
        dst.write(chunk)
    return total


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_sync_item(path: Path, entity_type: str, data: Any) -> None:
    if entity_type == "icon":
        _atomic_write_text(path, str(data))
    else:
        _atomic_write_json(path, data)


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _prune_expired_sessions() -> None:
    now = time.time()
    expired = [
        tok
        for tok, sess in _SYNC_SESSIONS.items()
        if now - sess.get("created_epoch", now) > _SESSION_TTL_SECONDS
    ]
    for tok in expired:
        sess = _SYNC_SESSIONS.pop(tok, None)
        if sess and sess.get("owns_staging_dir") and sess.get("staging_dir"):
            shutil.rmtree(sess["staging_dir"], ignore_errors=True)


def list_pack_sources(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all configured pack_sources ordered by pack_id."""
    with DB_LOCK:
        rows = conn.execute(
            """
            SELECT pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
            FROM pack_sources
            ORDER BY pack_id
            """
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        raw_hashes = row[6] or "{}"
        try:
            hashes = json.loads(raw_hashes)
            if not isinstance(hashes, dict):
                hashes = {}
        except Exception:
            hashes = {}
        out.append(
            {
                "pack_id": row[0],
                "repo_url": row[1],
                "branch": row[2],
                "subpath": row[3],
                "last_synced_at": row[4],
                "last_commit_sha": row[5],
                "file_hashes": hashes,
            }
        )
    return out


def save_pack_source(
    conn: sqlite3.Connection,
    pack_id: str,
    repo_url: str,
    branch: str = "main",
    subpath: str = "",
) -> dict[str, Any]:
    """Create or update a GitHub source configuration for a pack."""
    pid = _validate_pack_id(pack_id)
    url = str(repo_url or "").strip()
    br = str(branch or "main").strip() or "main"
    sub = str(subpath or "").strip().strip("/")
    if not url:
        raise ValueError("repo_url is required.")

    with DB_LOCK:
        with conn:
            conn.execute(
                """
                INSERT INTO pack_sources (pack_id, repo_url, branch, subpath, file_hashes_json)
                VALUES (?, ?, ?, ?, '{}')
                ON CONFLICT(pack_id) DO UPDATE SET
                    repo_url = excluded.repo_url,
                    branch = excluded.branch,
                    subpath = excluded.subpath
                """,
                (pid, url, br, sub),
            )
        cur = conn.execute(
            """
            SELECT pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
            FROM pack_sources
            WHERE pack_id = ?
            """,
            (pid,),
        )
        row = cur.fetchone()

    hashes = json.loads(row[6] or "{}") if row and row[6] else {}
    return {
        "pack_id": row[0],
        "repo_url": row[1],
        "branch": row[2],
        "subpath": row[3],
        "last_synced_at": row[4],
        "last_commit_sha": row[5],
        "file_hashes": hashes,
    }


def _parse_github_repo(repo_url: str, branch: str, subpath: str) -> tuple[str, str, str, str]:
    url = repo_url.strip()
    m = _GITHUB_URL_RE.match(url)
    if m:
        owner, repo, url_branch, url_subpath = m.groups()
        if owner in (".", "..") or repo in (".", ".."):
            raise ValueError(f"Unsupported GitHub repository URL: {repo_url!r}.")
        effective_branch = branch or url_branch or "main"
        effective_subpath = (subpath or url_subpath or "").strip("/")
        return owner, repo, effective_branch, effective_subpath
    sh = _SHORTHAND_RE.match(url)
    if sh:
        owner, repo = sh.groups()
        if owner in (".", "..") or repo in (".", ".."):
            raise ValueError(f"Unsupported GitHub repository URL: {repo_url!r}.")
        return owner, repo, branch or "main", subpath.strip("/")
    raise ValueError(
        f"Unsupported GitHub repository URL: {repo_url!r}. Expected https://github.com/<owner>/<repo>."
    )


def _find_local_pack_dir(base_dir: Path, pack_id: str) -> Path:
    """Resolve an installed pack's directory on disk by folder name or pack.json id."""
    safe_pid = _validate_pack_id(pack_id)
    direct = _resolve_contained(base_dir, safe_pid)
    if (direct / "pack.json").is_file():
        return direct
    if base_dir.is_dir():
        for child in sorted(base_dir.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            pjson = child / "pack.json"
            if pjson.is_file():
                try:
                    raw = _read_json(pjson)
                    if isinstance(raw, dict) and str(raw.get("id") or child.name) == safe_pid:
                        return child.resolve()
                except Exception:
                    continue
    return direct


def _core_pack_dir(packs_dir: Optional[Union[str, Path]], pack_id: str) -> Optional[Path]:
    """Return the read-only core directory for ``pack_id`` when it is served from WC_PACKS_CORE_DIR."""
    for search_dir, storage in _search_dirs_with_storage(packs_dir):
        if storage != STORAGE_CORE:
            continue
        cand = _find_local_pack_dir(search_dir, pack_id)
        if (cand / "pack.json").is_file():
            return cand
    return None


def _refuse_core_sync(packs_dir: Optional[Union[str, Path]], pack_id: str) -> None:
    if _core_pack_dir(packs_dir, pack_id) is not None:
        raise ValueError(
            f"Pack '{pack_id}' is a core pack that ships read-only with the image and updates "
            "with new image releases; it cannot be synced from GitHub."
        )


def _download_github_repo_root(
    repo_url: str,
    branch: str,
    subpath: str = "",
) -> tuple[Path, Path, str, str, str, Optional[str]]:
    """Download and safely extract a GitHub zipball, returning (staging_root, repo_root, canonical_repo, branch, subpath, commit_sha)."""
    owner, repo, effective_branch, effective_subpath = _parse_github_repo(repo_url, branch, subpath)
    if (
        not effective_branch
        or effective_branch.startswith("/")
        or ".." in effective_branch.split("/")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in effective_branch)
    ):
        raise ValueError("Invalid GitHub branch name.")
    canonical_repo = f"https://github.com/{owner}/{repo}"
    quoted_branch = "/".join(urllib.parse.quote(seg, safe="") for seg in effective_branch.split("/"))
    zip_url = f"https://github.com/{owner}/{repo}/archive/{quoted_branch}.zip"
    staging_root = Path(tempfile.mkdtemp(prefix="lc_gh_sync_"))
    zip_path = staging_root / "archive.zip"
    extract_dir = staging_root / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        req = urllib.request.Request(
            zip_url,
            headers={"User-Agent": "WorkCurriculum-PackSync/1.0"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            with zip_path.open("wb") as out_fh:
                _copy_bounded(resp, out_fh, MAX_ZIP_BYTES, "Zipball download")

        commit_sha: Optional[str] = None
        extract_resolved = extract_dir.resolve()
        total_extracted = 0
        with zipfile.ZipFile(zip_path, "r") as zf:
            if zf.comment:
                comment_txt = zf.comment.decode("utf-8", errors="ignore").strip()
                if re.fullmatch(r"[0-9a-fA-F]{7,40}", comment_txt):
                    commit_sha = comment_txt
            entries = zf.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise ValueError(f"Zipball exceeds maximum entry count ({MAX_ZIP_ENTRIES}).")
            for info in entries:
                if "\x00" in info.filename or info.filename.startswith(("/", "\\")):
                    raise ValueError(f"Unsafe zip entry path detected: {info.filename!r}")
                # Skip symlinks (external_attr unix symlink bit 0o120000)
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    continue
                target = (extract_dir / info.filename).resolve()
                if target != extract_resolved and extract_resolved not in target.parents:
                    raise ValueError(f"Unsafe zip entry path detected: {info.filename!r}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    if target == extract_resolved:
                        raise ValueError(f"Unsafe zip entry path detected: {info.filename!r}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, target.open("wb") as dst:
                        entry_limit = min(MAX_ENTRY_BYTES, MAX_EXTRACTED_BYTES - total_extracted)
                        total_extracted += _copy_bounded(
                            src, dst, max(0, entry_limit), f"Zip entry {info.filename!r}"
                        )

        top_entries = [p for p in extract_dir.iterdir() if p.is_dir()]
        repo_root = top_entries[0] if len(top_entries) == 1 else extract_dir
        return staging_root, repo_root, canonical_repo, effective_branch, effective_subpath, commit_sha
    except Exception:
        shutil.rmtree(staging_root, ignore_errors=True)
        raise


def _download_github_zipball(
    repo_url: str,
    branch: str,
    subpath: str,
    pack_id_hint: Optional[str] = None,
) -> tuple[Path, Path, Optional[str]]:
    """Download a GitHub zipball into a temp staging dir, returning (staging_root, pack_dir, commit_sha)."""
    safe_hint = _validate_pack_id(pack_id_hint) if pack_id_hint else None
    staging_root, repo_root, _, _, effective_subpath, commit_sha = _download_github_repo_root(
        repo_url, branch, subpath
    )
    try:
        if effective_subpath:
            pack_dir = _resolve_contained(repo_root, effective_subpath)
        elif (repo_root / "pack.json").is_file():
            pack_dir = repo_root
        elif safe_hint and (repo_root / "packs" / safe_hint / "pack.json").is_file():
            pack_dir = _resolve_contained(repo_root, "packs", safe_hint)
        else:
            pack_dir = repo_root

        if not (pack_dir / "pack.json").is_file():
            raise ValueError(
                f"Could not find pack.json in upstream repo at subpath {effective_subpath!r}."
            )
        return staging_root, pack_dir, commit_sha
    except Exception:
        shutil.rmtree(staging_root, ignore_errors=True)
        raise


def _scan_pack_directory(pack_dir: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    """Scan a pack directory into rel_path -> item metadata dict."""
    pack_manifest_path = pack_dir / "pack.json"
    if not pack_manifest_path.is_file():
        raise ValueError(f"Missing pack.json in {pack_dir}")

    pack_raw = _read_json(pack_manifest_path)
    if not isinstance(pack_raw, dict):
        raise ValueError(f"pack.json in {pack_dir} must be a JSON object.")
    pack_id = _validate_pack_id(pack_raw.get("id") or pack_dir.name)
    items: dict[str, dict[str, Any]] = {
        "pack.json": {
            "rel_path": "pack.json",
            "entity_type": "pack",
            "entity_id": pack_id,
            "data": pack_raw,
            "hash": compute_content_hash(pack_raw),
            "name": pack_raw.get("name") or pack_id,
        }
    }

    domains_dir = pack_dir / "domains"
    if domains_dir.is_dir():
        for ddir in sorted(domains_dir.iterdir()):
            if not ddir.is_dir() or ddir.name.startswith("."):
                continue
            dfile = ddir / "domain.json"
            if dfile.is_file():
                d_raw = _read_json(dfile)
                if not isinstance(d_raw, dict):
                    raise ValueError(f"{dfile.name} in {ddir.name} must be a JSON object.")
                did = str(d_raw.get("id") or ddir.name)
                rel = f"domains/{ddir.name}/domain.json"
                items[rel] = {
                    "rel_path": rel,
                    "entity_type": "domain",
                    "entity_id": did,
                    "data": d_raw,
                    "hash": compute_content_hash(d_raw),
                    "name": d_raw.get("name") or did,
                }

            qfile = ddir / "quiz.json"
            if qfile.is_file():
                q_raw = _read_json(qfile)
                if not isinstance(q_raw, dict):
                    raise ValueError(f"{qfile.name} in {ddir.name} must be a JSON object.")
                qid = str(q_raw.get("domain_id") or ddir.name)
                rel = f"domains/{ddir.name}/quiz.json"
                items[rel] = {
                    "rel_path": rel,
                    "entity_type": "quiz",
                    "entity_id": qid,
                    "data": q_raw,
                    "hash": compute_content_hash(q_raw),
                    "name": q_raw.get("title") or f"{qid} Quiz",
                }

            sdir = ddir / "skills"
            if sdir.is_dir():
                for sfile in sorted(sdir.glob("*.json")):
                    if sfile.name.startswith("."):
                        continue
                    s_raw = _read_json(sfile)
                    if not isinstance(s_raw, dict):
                        raise ValueError(f"{sfile.name} in {ddir.name} must be a JSON object.")
                    sid = str(s_raw.get("id") or f"{ddir.name}.{sfile.stem}")
                    rel = f"domains/{ddir.name}/skills/{sfile.name}"
                    items[rel] = {
                        "rel_path": rel,
                        "entity_type": "skill",
                        "entity_id": sid,
                        "data": s_raw,
                        "hash": compute_content_hash(s_raw),
                        "name": s_raw.get("name") or sid,
                    }

    icons_dir = pack_dir / "icons"
    if icons_dir.is_dir():
        for ifile in sorted(icons_dir.glob("*.svg")):
            if ifile.name.startswith(".") or not ifile.is_file():
                continue
            icon_key = normalize_icon_name(ifile.stem)
            if not is_valid_icon_name(icon_key):
                raise ValueError(
                    f"Invalid icon filename '{ifile.name}' in {pack_dir.name}/icons/."
                )
            svg_text = ifile.read_text(encoding="utf-8")
            parse_svg_icon_text(svg_text, label=ifile.name)
            rel = f"icons/{ifile.name}"
            items[rel] = {
                "rel_path": rel,
                "entity_type": "icon",
                "entity_id": icon_key,
                "data": svg_text,
                "hash": hashlib.sha256(svg_text.encode("utf-8")).hexdigest(),
                "name": f"Icon: {icon_key}",
            }

    return pack_id, items


def _load_pack_overrides(conn: Optional[sqlite3.Connection]) -> dict[tuple[str, str], dict[str, Any]]:
    if conn is None:
        return {}
    try:
        with DB_LOCK:
            rows = conn.execute(
                """
                SELECT entity_type, entity_id, pack_id, disabled, override_json, base_hash
                FROM curriculum_overrides
                """
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return {}

    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        ov_data = None
        if row[4] is not None and str(row[4]).strip():
            try:
                parsed = json.loads(row[4])
                if isinstance(parsed, dict) and parsed:
                    ov_data = parsed
            except (json.JSONDecodeError, TypeError):
                ov_data = None
        out[(row[0], row[1])] = {
            "pack_id": row[2],
            "disabled": bool(row[3]),
            "override_data": ov_data,
            "base_hash": row[5],
        }
    return out


def _effective_local_view(local_data: Optional[dict[str, Any]], ov: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if local_data is None and (not ov or not ov.get("override_data")):
        return None
    merged = copy.deepcopy(local_data) if local_data is not None else {}
    if ov and isinstance(ov.get("override_data"), dict):
        merged.update(copy.deepcopy(ov["override_data"]))
    return merged


def check_github_sync(
    conn: sqlite3.Connection,
    pack_id: Optional[str] = None,
    repo_url: Optional[str] = None,
    branch: str = "main",
    subpath: str = "",
    packs_dir: Optional[Union[str, Path]] = None,
    fetcher: Optional[Callable[[str, str, str], Union[str, Path]]] = None,
) -> dict[str, Any]:
    """Fetch upstream pack files, run 3-way diff vs stored hashes & overrides, and stage session."""
    base_dir = get_packs_dir(packs_dir)
    stored_source: Optional[dict[str, Any]] = None
    safe_pack_id = _validate_pack_id(pack_id) if pack_id else None
    if safe_pack_id:
        _refuse_core_sync(packs_dir, safe_pack_id)

    if safe_pack_id:
        with DB_LOCK:
            row = conn.execute(
                """
                SELECT pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
                FROM pack_sources
                WHERE pack_id = ?
                """,
                (safe_pack_id,),
            ).fetchone()
        if row is not None:
            stored_source = {
                "pack_id": row[0],
                "repo_url": row[1],
                "branch": row[2],
                "subpath": row[3],
                "last_synced_at": row[4],
                "last_commit_sha": row[5],
                "file_hashes": json.loads(row[6] or "{}"),
            }

    effective_repo = (repo_url or "").strip()
    effective_branch = (branch or "").strip() or "main"
    effective_subpath = (subpath or "").strip("/")

    if not effective_repo and stored_source:
        effective_repo = stored_source["repo_url"]
        if branch == "main" and stored_source.get("branch"):
            effective_branch = stored_source["branch"]
        if not subpath and stored_source.get("subpath"):
            effective_subpath = stored_source["subpath"]

    if not effective_repo and safe_pack_id:
        manifest = _find_local_pack_dir(base_dir, safe_pack_id) / "pack.json"
        if manifest.is_file():
            m_raw = _read_json(manifest)
            effective_repo = str(m_raw.get("source_repo") or "").strip()
            effective_branch = str(m_raw.get("source_branch") or effective_branch).strip() or "main"
            effective_subpath = str(m_raw.get("source_path") or effective_subpath).strip("/")

    if not effective_repo:
        raise ValueError("No repository URL provided or configured for this pack.")

    staging_root: Optional[Path] = None
    owns_staging_dir = False
    commit_sha: Optional[str] = None

    if fetcher is not None:
        fetched = Path(fetcher(effective_repo, effective_branch, effective_subpath))
        if (fetched / "pack.json").is_file():
            upstream_pack_dir = fetched
        elif effective_subpath and (_resolve_contained(fetched, effective_subpath) / "pack.json").is_file():
            upstream_pack_dir = _resolve_contained(fetched, effective_subpath)
        elif safe_pack_id and (_resolve_contained(fetched, "packs", safe_pack_id) / "pack.json").is_file():
            upstream_pack_dir = _resolve_contained(fetched, "packs", safe_pack_id)
        else:
            raise ValueError(f"pack.json not found in fetched directory {fetched}")
    else:
        staging_root, upstream_pack_dir, commit_sha = _download_github_zipball(
            effective_repo, effective_branch, effective_subpath, pack_id_hint=safe_pack_id
        )
        owns_staging_dir = True

    try:
        upstream_pack_id, upstream_items = _scan_pack_directory(upstream_pack_dir)
        effective_pack_id = _validate_pack_id(safe_pack_id or upstream_pack_id)
        _refuse_core_sync(packs_dir, effective_pack_id)

        # If pack_id wasn't known beforehand, look up stored source now
        if stored_source is None:
            with DB_LOCK:
                row = conn.execute(
                    """
                    SELECT pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
                    FROM pack_sources
                    WHERE pack_id = ?
                    """,
                    (effective_pack_id,),
                ).fetchone()
            if row is not None:
                stored_source = {
                    "pack_id": row[0],
                    "repo_url": row[1],
                    "branch": row[2],
                    "subpath": row[3],
                    "last_synced_at": row[4],
                    "last_commit_sha": row[5],
                    "file_hashes": json.loads(row[6] or "{}"),
                }

        stored_hashes: dict[str, str] = (
            dict(stored_source["file_hashes"]) if stored_source else {}
        )

        local_pack_dir = _find_local_pack_dir(base_dir, effective_pack_id)
        if (local_pack_dir / "pack.json").is_file():
            _, local_items = _scan_pack_directory(local_pack_dir)
        else:
            local_items = {}

        overrides = _load_pack_overrides(conn)

        clean_updates: list[dict[str, Any]] = []
        modified_conflicts: list[dict[str, Any]] = []
        disabled_updates: list[dict[str, Any]] = []
        new_items: list[dict[str, Any]] = []
        removed_upstream: list[dict[str, Any]] = []

        staged_items: dict[str, dict[str, Any]] = {}

        all_paths = sorted(set(upstream_items.keys()) | set(local_items.keys()))
        for rel_path in all_paths:
            up = upstream_items.get(rel_path)
            loc = local_items.get(rel_path)

            if up is not None and loc is not None:
                etype = up["entity_type"]
                eid = up["entity_id"]
                u_hash = up["hash"]
                l_hash = loc["hash"]
                ov = overrides.get((etype, eid))
                b_hash = stored_hashes.get(rel_path)
                if b_hash is None:
                    b_hash = ov["base_hash"] if (ov and ov.get("base_hash")) else l_hash

                disk_modified = l_hash != b_hash
                is_disabled = bool(ov and ov["disabled"])
                has_override = bool(ov and ov.get("override_data") is not None)
                locally_modified = disk_modified or has_override

                if u_hash == b_hash:
                    # Upstream unchanged since baseline
                    continue

                entry_meta = {
                    "rel_path": rel_path,
                    "entity_type": etype,
                    "entity_id": eid,
                    "name": up["name"],
                    "upstream_data": copy.deepcopy(up["data"]),
                    "upstream_hash": u_hash,
                    "local_data": _effective_local_view(loc["data"], ov),
                    "disk_modified": disk_modified,
                    "has_override": has_override,
                    "disabled": is_disabled,
                }

                if is_disabled:
                    entry_meta["category"] = "disabled_updates"
                    disabled_updates.append(
                        {
                            "entity_type": etype,
                            "entity_id": eid,
                            "rel_path": rel_path,
                            "name": up["name"],
                            "upstream_data": copy.deepcopy(up["data"]),
                        }
                    )
                elif locally_modified:
                    entry_meta["category"] = "modified_conflicts"
                    modified_conflicts.append(
                        {
                            "entity_type": etype,
                            "entity_id": eid,
                            "rel_path": rel_path,
                            "name": up["name"],
                            "local_data": _effective_local_view(loc["data"], ov),
                            "upstream_data": copy.deepcopy(up["data"]),
                        }
                    )
                else:
                    entry_meta["category"] = "clean_updates"
                    clean_updates.append(
                        {
                            "entity_type": etype,
                            "entity_id": eid,
                            "rel_path": rel_path,
                            "name": up["name"],
                            "upstream_data": copy.deepcopy(up["data"]),
                        }
                    )
                staged_items[rel_path] = entry_meta

            elif up is not None and loc is None:
                etype = up["entity_type"]
                eid = up["entity_id"]
                u_hash = up["hash"]
                ov = overrides.get((etype, eid))
                is_disabled = bool(ov and ov["disabled"])

                entry_meta = {
                    "rel_path": rel_path,
                    "entity_type": etype,
                    "entity_id": eid,
                    "name": up["name"],
                    "upstream_data": copy.deepcopy(up["data"]),
                    "upstream_hash": u_hash,
                    "local_data": None,
                    "disk_modified": False,
                    "has_override": bool(ov and ov.get("override_data") is not None),
                    "disabled": is_disabled,
                }

                if is_disabled:
                    entry_meta["category"] = "disabled_updates"
                    disabled_updates.append(
                        {
                            "entity_type": etype,
                            "entity_id": eid,
                            "rel_path": rel_path,
                            "name": up["name"],
                            "upstream_data": copy.deepcopy(up["data"]),
                        }
                    )
                else:
                    entry_meta["category"] = "new_items"
                    new_items.append(
                        {
                            "entity_type": etype,
                            "entity_id": eid,
                            "rel_path": rel_path,
                            "name": up["name"],
                            "upstream_data": copy.deepcopy(up["data"]),
                        }
                    )
                staged_items[rel_path] = entry_meta

            elif up is None and loc is not None:
                etype = loc["entity_type"]
                eid = loc["entity_id"]
                ov = overrides.get((etype, eid))
                staged_items[rel_path] = {
                    "rel_path": rel_path,
                    "entity_type": etype,
                    "entity_id": eid,
                    "name": loc["name"],
                    "upstream_data": None,
                    "upstream_hash": None,
                    "local_data": _effective_local_view(loc["data"], ov),
                    "disk_modified": False,
                    "has_override": bool(ov and ov.get("override_data") is not None),
                    "disabled": bool(ov and ov["disabled"]),
                    "category": "removed_upstream",
                }
                removed_upstream.append(
                    {
                        "entity_type": etype,
                        "entity_id": eid,
                        "rel_path": rel_path,
                        "name": loc["name"],
                        "local_data": _effective_local_view(loc["data"], ov),
                    }
                )

        sync_token = secrets.token_urlsafe(24)
        with _SYNC_LOCK:
            _prune_expired_sessions()
            while len(_SYNC_SESSIONS) >= _MAX_SYNC_SESSIONS:
                oldest_tok = min(
                    _SYNC_SESSIONS.keys(),
                    key=lambda t: _SYNC_SESSIONS[t].get("created_epoch", 0),
                )
                evicted = _SYNC_SESSIONS.pop(oldest_tok, None)
                if evicted and evicted.get("owns_staging_dir") and evicted.get("staging_dir"):
                    shutil.rmtree(evicted["staging_dir"], ignore_errors=True)
            _SYNC_SESSIONS[sync_token] = {
                "sync_token": sync_token,
                "pack_id": effective_pack_id,
                "repo_url": effective_repo,
                "branch": effective_branch,
                "subpath": effective_subpath,
                "commit_sha": commit_sha,
                "staging_dir": None,
                "owns_staging_dir": False,
                "staged_items": staged_items,
                "upstream_hashes": {rel: it["hash"] for rel, it in upstream_items.items()},
                "stored_hashes": stored_hashes,
                "local_hashes": {rel: it["hash"] for rel, it in local_items.items()},
                "created_epoch": time.time(),
            }

        local_version = str(
            ((local_items.get("pack.json") or {}).get("data") or {}).get("version") or ""
        ).strip()
        upstream_version = str(
            ((upstream_items.get("pack.json") or {}).get("data") or {}).get("version") or ""
        ).strip()
        has_pack_overrides = any(
            (ov.get("pack_id") == effective_pack_id)
            and (ov.get("override_data") is not None or bool(ov.get("disabled")))
            for ov in overrides.values()
        )
        has_customizations = bool(
            has_pack_overrides or modified_conflicts or disabled_updates
        )

        return {
            "sync_token": sync_token,
            "pack_id": effective_pack_id,
            "local_version": local_version,
            "upstream_version": upstream_version,
            "has_customizations": has_customizations,
            "clean_updates": clean_updates,
            "modified_conflicts": modified_conflicts,
            "disabled_updates": disabled_updates,
            "new_items": new_items,
            "removed_upstream": removed_upstream,
        }
    finally:
        # All upstream payloads are staged in memory; clean temp dir immediately to prevent /tmp leaks.
        if owns_staging_dir and staging_root is not None:
            shutil.rmtree(staging_root, ignore_errors=True)


def _resolve_choice(
    item: dict[str, Any],
    resolutions: dict[str, str],
) -> Optional[str]:
    key = f"{item['entity_type']}:{item['entity_id']}"
    if key in resolutions:
        return resolutions[key]
    if item["rel_path"] in resolutions:
        return resolutions[item["rel_path"]]
    if item["entity_id"] in resolutions:
        return resolutions[item["entity_id"]]
    return None


def _validate_resolutions(
    staged_items: dict[str, dict[str, Any]],
    res_map: dict[str, str],
) -> None:
    """Validate all resolution choices before mutating disk or consuming sync_token."""
    for item in staged_items.values():
        cat = item["category"]
        if cat == "clean_updates":
            continue
        etype = item["entity_type"]
        eid = item["entity_id"]
        choice = _resolve_choice(item, res_map)
        if cat == "modified_conflicts":
            action = choice or "keep_mine"
            if action not in ("take_upstream", "keep_mine", "skip"):
                raise ValueError(f"Invalid resolution {action!r} for conflict {etype}:{eid}.")
        elif cat == "disabled_updates":
            action = choice or "keep_disabled"
            if action not in ("enable_update", "keep_disabled", "keep_mine", "skip"):
                raise ValueError(f"Invalid resolution {action!r} for disabled_update {etype}:{eid}.")
        elif cat == "new_items":
            default_new = "add" if etype == "pack" else "skip"
            action = choice or default_new
            if action not in ("add", "skip"):
                raise ValueError(f"Invalid resolution {action!r} for new_item {etype}:{eid}.")
        elif cat == "removed_upstream":
            action = choice or "keep_mine"
            if action not in ("take_upstream", "keep_mine", "skip"):
                raise ValueError(f"Invalid resolution {action!r} for removed_upstream {etype}:{eid}.")


def apply_github_sync(
    conn: sqlite3.Connection,
    sync_token: str,
    resolutions: Optional[dict[str, str]] = None,
    packs_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Apply clean updates and user conflict resolutions atomically, cleaning temp staging."""
    res_map = resolutions or {}
    with _SYNC_LOCK:
        _prune_expired_sessions()
        session = _SYNC_SESSIONS.get(sync_token)
        if session is None or session.get("kind") == "repo_install" or "staged_items" not in session:
            raise ValueError("Invalid or expired sync_token.")
        _validate_resolutions(session["staged_items"], res_map)
        session = _SYNC_SESSIONS.pop(sync_token)

    staging_dir = session.get("staging_dir")
    owns_staging = bool(session.get("owns_staging_dir"))

    try:
        base_dir = get_packs_dir(packs_dir)
        pack_id = _validate_pack_id(session["pack_id"])
        _refuse_core_sync(packs_dir, pack_id)
        pack_dir = _find_local_pack_dir(base_dir, pack_id)

        next_hashes: dict[str, str] = dict(session.get("stored_hashes") or {})
        for rel, lhash in (session.get("local_hashes") or {}).items():
            if rel not in next_hashes:
                next_hashes[rel] = lhash

        now = _utc_now_iso()
        applied_clean = 0
        applied_resolutions = 0
        added = 0
        updated = 0
        removed = 0
        kept_local = 0
        skipped = 0

        staged_items: dict[str, dict[str, Any]] = session["staged_items"]
        db_ops: list[tuple[str, tuple[Any, ...]]] = []

        for rel_path, item in staged_items.items():
            cat = item["category"]
            etype = item["entity_type"]
            eid = item["entity_id"]
            target_file = _resolve_contained(pack_dir, rel_path)

            if cat == "clean_updates":
                _atomic_write_sync_item(target_file, etype, item["upstream_data"])
                next_hashes[rel_path] = item["upstream_hash"]
                applied_clean += 1
                updated += 1
                continue

            choice = _resolve_choice(item, res_map)

            if cat == "modified_conflicts":
                action = choice or "keep_mine"
                applied_resolutions += 1
                if action == "take_upstream":
                    _atomic_write_sync_item(target_file, etype, item["upstream_data"])
                    next_hashes[rel_path] = item["upstream_hash"]
                    if etype in ("domain", "skill"):
                        if item["disabled"]:
                            db_ops.append(
                                (
                                    """
                                    UPDATE curriculum_overrides
                                    SET override_json = NULL, base_hash = ?, updated_at = ?
                                    WHERE entity_type = ? AND entity_id = ?
                                    """,
                                    (item["upstream_hash"], now, etype, eid),
                                )
                            )
                        else:
                            db_ops.append(
                                (
                                    "DELETE FROM curriculum_overrides WHERE entity_type = ? AND entity_id = ?",
                                    (etype, eid),
                                )
                            )
                    updated += 1
                elif action in ("keep_mine", "skip"):
                    if not item["disk_modified"] and item["has_override"]:
                        # Non-destructive overlay: update underlying disk file & advance base_hash
                        _atomic_write_json(target_file, item["upstream_data"])
                        if etype in ("domain", "skill"):
                            db_ops.append(
                                (
                                    """
                                    UPDATE curriculum_overrides
                                    SET base_hash = ?, updated_at = ?
                                    WHERE entity_type = ? AND entity_id = ?
                                    """,
                                    (item["upstream_hash"], now, etype, eid),
                                )
                            )
                    next_hashes[rel_path] = item["upstream_hash"]
                    kept_local += 1
                else:
                    raise ValueError(f"Invalid resolution {action!r} for conflict {etype}:{eid}.")

            elif cat == "disabled_updates":
                action = choice or "keep_disabled"
                applied_resolutions += 1
                if action == "enable_update":
                    _atomic_write_json(target_file, item["upstream_data"])
                    next_hashes[rel_path] = item["upstream_hash"]
                    if etype in ("domain", "skill"):
                        db_ops.append(
                            (
                                "DELETE FROM curriculum_overrides WHERE entity_type = ? AND entity_id = ?",
                                (etype, eid),
                            )
                        )
                    updated += 1
                elif action in ("keep_disabled", "keep_mine", "skip"):
                    _atomic_write_json(target_file, item["upstream_data"])
                    next_hashes[rel_path] = item["upstream_hash"]
                    if etype in ("domain", "skill"):
                        db_ops.append(
                            (
                                """
                                UPDATE curriculum_overrides
                                SET base_hash = ?, updated_at = ?
                                WHERE entity_type = ? AND entity_id = ?
                                """,
                                (item["upstream_hash"], now, etype, eid),
                            )
                        )
                    kept_local += 1
                else:
                    raise ValueError(
                        f"Invalid resolution {action!r} for disabled_update {etype}:{eid}."
                    )

            elif cat == "new_items":
                default_new = "add" if etype in ("pack", "icon") else "skip"
                action = choice or default_new
                applied_resolutions += 1
                if action == "add":
                    _atomic_write_sync_item(target_file, etype, item["upstream_data"])
                    next_hashes[rel_path] = item["upstream_hash"]
                    added += 1
                elif action == "skip":
                    skipped += 1
                else:
                    raise ValueError(f"Invalid resolution {action!r} for new_item {etype}:{eid}.")

            elif cat == "removed_upstream":
                action = choice or "keep_mine"
                applied_resolutions += 1
                if action == "take_upstream":
                    if target_file.exists():
                        target_file.unlink()
                    next_hashes.pop(rel_path, None)
                    if etype in ("domain", "skill"):
                        db_ops.append(
                            (
                                "DELETE FROM curriculum_overrides WHERE entity_type = ? AND entity_id = ?",
                                (etype, eid),
                            )
                        )
                    removed += 1
                elif action in ("keep_mine", "skip"):
                    kept_local += 1
                else:
                    raise ValueError(
                        f"Invalid resolution {action!r} for removed_upstream {etype}:{eid}."
                    )

        # Ensure stored hashes include unchanged synced upstream items
        for rel, uhash in (session.get("upstream_hashes") or {}).items():
            if rel not in staged_items and rel in (session.get("local_hashes") or {}):
                next_hashes[rel] = uhash

        with DB_LOCK:
            with conn:
                for sql, params in db_ops:
                    conn.execute(sql, params)
                conn.execute(
                    """
                    INSERT INTO pack_sources (
                        pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(pack_id) DO UPDATE SET
                        repo_url = excluded.repo_url,
                        branch = excluded.branch,
                        subpath = excluded.subpath,
                        last_synced_at = excluded.last_synced_at,
                        last_commit_sha = COALESCE(excluded.last_commit_sha, pack_sources.last_commit_sha),
                        file_hashes_json = excluded.file_hashes_json
                    """,
                    (
                        pack_id,
                        session["repo_url"],
                        session["branch"],
                        session["subpath"],
                        now,
                        session.get("commit_sha"),
                        json.dumps(next_hashes, sort_keys=True, ensure_ascii=False),
                    ),
                )

        from lc_engine import perf_cache

        perf_cache.bump_catalog(conn)
        return {
            "pack_id": pack_id,
            "applied_clean": applied_clean,
            "applied_resolutions": applied_resolutions,
            "added": added,
            "updated": updated,
            "removed": removed,
            "kept_local": kept_local,
            "skipped": skipped,
            "last_synced_at": now,
        }
    finally:
        if owns_staging and staging_dir:
            shutil.rmtree(staging_dir, ignore_errors=True)


def check_all_github_syncs(
    conn: sqlite3.Connection,
    packs_dir: Optional[Union[str, Path]] = None,
    fetcher: Optional[Callable[[str, str, str], Union[str, Path]]] = None,
) -> dict[str, Any]:
    """Check all installed packs with a GitHub source for upstream updates in one pass.

    Groups packs sharing the same `(repo_url, branch)` so each GitHub zipball is
    downloaded at most once, returning per-pack update reports, version info, and
    customization metadata for bulk selection and conflict resolution.
    """
    base_dir = get_packs_dir(packs_dir)
    catalog = load_catalog(conn, packs_dir=base_dir, include_disabled=True)
    saved_sources = {s["pack_id"]: s for s in list_pack_sources(conn)}

    # Group checkable packs by (canonical_repo_or_raw, branch)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for pid, pack in sorted(catalog.get("packs", {}).items()):
        if pid == "local-custom" or pack.get("storage") == STORAGE_CORE:
            # Core packs ship read-only with the image and update with image releases.
            continue
        src = saved_sources.get(pid) or {}
        repo_url = str(src.get("repo_url") or pack.get("source_repo") or "").strip()
        if not repo_url:
            continue
        branch = str(src.get("branch") or pack.get("source_branch") or "main").strip() or "main"
        subpath = str(src.get("subpath") if src.get("subpath") is not None else (pack.get("source_path") or "")).strip("/")
        try:
            owner, repo, norm_branch, _ = _parse_github_repo(repo_url, branch, subpath)
            group_key = (f"https://github.com/{owner}/{repo}", norm_branch)
        except ValueError:
            group_key = (repo_url, branch)
        groups.setdefault(group_key, []).append(
            {
                "pack_id": pid,
                "pack_name": str(pack.get("name") or pid),
                "repo_url": repo_url,
                "branch": branch,
                "subpath": subpath,
            }
        )

    updates: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    up_to_date_count = 0
    checked_count = 0

    for (group_repo, group_branch), group_packs in groups.items():
        staging_root: Optional[Path] = None
        repo_root: Optional[Path] = None
        try:
            if fetcher is None:
                staging_root, repo_root, _, _, _, _ = _download_github_repo_root(
                    group_repo, group_branch, ""
                )
        except Exception as exc:
            for gp in group_packs:
                checked_count += 1
                errors.append(
                    {
                        "pack_id": gp["pack_id"],
                        "pack_name": gp["pack_name"],
                        "error": str(exc),
                    }
                )
            continue

        try:
            pack_fetcher = (
                fetcher
                if fetcher is not None
                else (lambda _r, _b, _s, _root=repo_root: _root)  # type: ignore[misc]
            )
            for gp in group_packs:
                checked_count += 1
                try:
                    rep = check_github_sync(
                        conn,
                        pack_id=gp["pack_id"],
                        repo_url=gp["repo_url"],
                        branch=gp["branch"],
                        subpath=gp["subpath"],
                        packs_dir=base_dir,
                        fetcher=pack_fetcher,
                    )
                except Exception as exc:
                    errors.append(
                        {
                            "pack_id": gp["pack_id"],
                            "pack_name": gp["pack_name"],
                            "error": str(exc),
                        }
                    )
                    continue

                total_changes = (
                    len(rep.get("clean_updates") or [])
                    + len(rep.get("modified_conflicts") or [])
                    + len(rep.get("disabled_updates") or [])
                    + len(rep.get("new_items") or [])
                    + len(rep.get("removed_upstream") or [])
                )
                if total_changes == 0:
                    up_to_date_count += 1
                    continue

                conflicts = list(rep.get("modified_conflicts") or []) + list(
                    rep.get("disabled_updates") or []
                )
                conflict_skills = sum(1 for c in conflicts if c.get("entity_type") == "skill")
                conflict_domains = sum(1 for c in conflicts if c.get("entity_type") == "domain")

                rep_out = dict(rep)
                rep_out["pack_name"] = gp["pack_name"]
                rep_out["total_changes"] = total_changes
                rep_out["conflict_skills_count"] = conflict_skills
                rep_out["conflict_domains_count"] = conflict_domains
                updates.append(rep_out)
        finally:
            if staging_root is not None:
                shutil.rmtree(staging_root, ignore_errors=True)

    return {
        "checked_count": checked_count,
        "up_to_date_count": up_to_date_count,
        "updates": updates,
        "errors": errors,
    }


def _discover_packs_in_repo(repo_root: Path, subpath: str = "") -> list[tuple[str, Path]]:
    """Return list of (rel_subpath, pack_dir) for valid pack.json directories in repo_root."""
    found: list[tuple[str, Path]] = []
    seen_dirs: set[Path] = set()

    def _add_if_pack(pdir: Path) -> None:
        resolved = pdir.resolve()
        if resolved in seen_dirs:
            return
        if (pdir / "pack.json").is_file():
            seen_dirs.add(resolved)
            try:
                rel = resolved.relative_to(repo_root.resolve()).as_posix()
            except ValueError:
                rel = ""
            if rel == ".":
                rel = ""
            found.append((rel, resolved))

    clean_sub = (subpath or "").strip("/")
    if clean_sub:
        target = _resolve_contained(repo_root, clean_sub)
        if (target / "pack.json").is_file():
            _add_if_pack(target)
            return found
        if target.is_dir():
            for child in sorted(target.iterdir()):
                if child.is_dir() and not child.name.startswith("."):
                    _add_if_pack(child)
        return found

    if (repo_root / "pack.json").is_file():
        _add_if_pack(repo_root)
        return found

    packs_subdir = repo_root / "packs"
    if packs_subdir.is_dir():
        for child in sorted(packs_subdir.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                _add_if_pack(child)

    if not found:
        for child in sorted(repo_root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                _add_if_pack(child)

    return found


def _extract_resource_domains(items: dict[str, dict[str, Any]]) -> list[str]:
    hosts: set[str] = set()
    for item in items.values():
        if item.get("entity_type") != "skill":
            continue
        resources = (item.get("data") or {}).get("resources")
        if not isinstance(resources, list):
            continue
        for res in resources:
            if not isinstance(res, dict):
                continue
            url = str(res.get("url") or "").strip()
            if url:
                parsed = urllib.parse.urlparse(url)
                if parsed.netloc:
                    hosts.add(parsed.netloc.lower())
    return sorted(hosts)


def inspect_github_repo(
    conn: sqlite3.Connection,
    repo_url: str,
    branch: str = "main",
    subpath: str = "",
    packs_dir: Optional[Union[str, Path]] = None,
    fetcher: Optional[Callable[[str, str, str], Union[str, Path]]] = None,
) -> dict[str, Any]:
    """Inspect a public GitHub repo for installable curriculum packs and stage a preview session."""
    base_dir = get_packs_dir(packs_dir)
    staging_root: Optional[Path] = None
    owns_staging = False
    commit_sha: Optional[str] = None

    if fetcher is not None:
        owner_repo = (repo_url or "").strip()
        effective_branch = (branch or "").strip() or "main"
        effective_subpath = (subpath or "").strip("/")
        canonical_repo = owner_repo
        repo_root = Path(fetcher(owner_repo, effective_branch, effective_subpath)).resolve()
    else:
        (
            staging_root,
            repo_root,
            canonical_repo,
            effective_branch,
            effective_subpath,
            commit_sha,
        ) = _download_github_repo_root(repo_url, branch, subpath)
        owns_staging = True

    try:
        discovered = _discover_packs_in_repo(repo_root, effective_subpath)
        if not discovered:
            raise ValueError(
                "No valid curriculum packs (pack.json) were found in that GitHub repository."
            )

        existing_catalog = load_catalog(conn, packs_dir=base_dir, include_disabled=True)
        installed_packs = existing_catalog["packs"]
        installed_domains = existing_catalog["domains"]
        installed_skills = existing_catalog["skills"]

        previews: list[dict[str, Any]] = []
        staged_packs: dict[str, dict[str, Any]] = {}

        for rel_subpath, pdir in discovered:
            try:
                pid, items = _scan_pack_directory(pdir)
            except Exception as exc:
                previews.append(
                    {
                        "pack_id": pdir.name,
                        "name": pdir.name,
                        "subpath": rel_subpath,
                        "valid": False,
                        "validation_errors": [str(exc)],
                    }
                )
                continue

            pack_raw = items["pack.json"]["data"]
            domain_items = [it for it in items.values() if it["entity_type"] == "domain"]
            skill_items = [it for it in items.values() if it["entity_type"] == "skill"]
            requires = normalize_pack_deps(pack_raw.get("requires"))
            recommends = normalize_pack_deps(pack_raw.get("recommends"))
            already_installed = pid in installed_packs

            collisions: list[str] = []
            if already_installed and installed_packs[pid].get("storage") == STORAGE_CORE:
                collisions.append(
                    f"Pack '{pid}' is a core pack that ships read-only with the image; it cannot be reinstalled from GitHub."
                )
            for dit in domain_items:
                did = dit["entity_id"]
                if did in installed_domains and installed_domains[did].get("pack_id") != pid:
                    collisions.append(
                        f"Domain '{did}' already belongs to installed pack '{installed_domains[did].get('pack_id')}'."
                    )
            for sit in skill_items:
                sid = sit["entity_id"]
                if sid in installed_skills and installed_skills[sid].get("pack_id") != pid:
                    collisions.append(
                        f"Skill '{sid}' already belongs to installed pack '{installed_skills[sid].get('pack_id')}'."
                    )

            previews.append(
                {
                    "pack_id": pid,
                    "name": str(pack_raw.get("name") or pid),
                    "version": str(pack_raw.get("version") or "1.0.0"),
                    "description": str(pack_raw.get("description") or ""),
                    "author": str(pack_raw.get("author") or ""),
                    "tree_id": str(pack_raw.get("tree_id") or ""),
                    "tree_name": str(pack_raw.get("tree_name") or ""),
                    "subpath": rel_subpath,
                    "domain_count": len(domain_items),
                    "skill_count": len(skill_items),
                    "requires": requires,
                    "recommends": recommends,
                    "resource_domains": _extract_resource_domains(items),
                    "already_installed": already_installed,
                    "valid": len(collisions) == 0,
                    "validation_errors": collisions,
                }
            )
            staged_packs[pid] = {
                "pack_id": pid,
                "pack_dir": str(pdir),
                "subpath": rel_subpath,
                "items": items,
                "requires": requires,
                "recommends": recommends,
                "collisions": collisions,
            }

        session_token = secrets.token_urlsafe(24)
        with _SYNC_LOCK:
            _prune_expired_sessions()
            if len(_SYNC_SESSIONS) >= _MAX_SYNC_SESSIONS:
                oldest_tok = min(
                    _SYNC_SESSIONS.keys(),
                    key=lambda k: _SYNC_SESSIONS[k].get("created_epoch", 0),
                )
                old_sess = _SYNC_SESSIONS.pop(oldest_tok, None)
                if old_sess and old_sess.get("owns_staging_dir") and old_sess.get("staging_dir"):
                    shutil.rmtree(old_sess["staging_dir"], ignore_errors=True)
            _SYNC_SESSIONS[session_token] = {
                "kind": "repo_install",
                "created_epoch": time.time(),
                "staging_dir": str(staging_root) if staging_root else None,
                "owns_staging_dir": owns_staging,
                "repo_url": canonical_repo,
                "branch": effective_branch,
                "commit_sha": commit_sha,
                "staged_packs": staged_packs,
            }

        return {
            "session_token": session_token,
            "repo_url": canonical_repo,
            "branch": effective_branch,
            "commit_sha": commit_sha,
            "packs": previews,
        }
    except Exception:
        if owns_staging and staging_root:
            shutil.rmtree(staging_root, ignore_errors=True)
        raise


def install_packs_from_session(
    conn: sqlite3.Connection,
    session_token: str,
    pack_ids: list[str],
    packs_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Install selected pack(s) (plus same-repo hard dependencies) from a staged inspect session."""
    if not isinstance(pack_ids, list) or not pack_ids:
        raise ValueError("Select at least one pack to install.")

    with _SYNC_LOCK:
        _prune_expired_sessions()
        session = _SYNC_SESSIONS.get(session_token)
        if session is None or session.get("kind") != "repo_install":
            raise ValueError("Invalid or expired repository inspect session.")
        staged_packs: dict[str, dict[str, Any]] = session["staged_packs"]

        # Resolve selected packs + transitive hard requires available in this repo
        base_dir = get_packs_dir(packs_dir)
        existing_catalog = load_catalog(conn, packs_dir=base_dir, include_disabled=True)
        installed_packs = existing_catalog["packs"]

        to_install: list[str] = []
        seen: set[str] = set()
        queue: list[str] = [_validate_pack_id(pid) for pid in pack_ids]
        missing_hard: list[str] = []

        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            if cur not in staged_packs:
                raise ValueError(f"Pack '{cur}' was not found in the inspected repository.")
            if staged_packs[cur]["collisions"]:
                raise ValueError("; ".join(staged_packs[cur]["collisions"]))
            if cur in installed_packs and installed_packs[cur].get("storage") == STORAGE_CORE:
                raise ValueError(
                    f"Pack '{cur}' is a core pack that ships read-only with the image; it cannot be reinstalled from GitHub."
                )
            seen.add(cur)
            to_install.append(cur)
            for req in staged_packs[cur]["requires"]:
                rid = req["id"]
                if rid in installed_packs or rid in seen:
                    continue
                if rid in staged_packs:
                    queue.append(rid)
                elif rid not in missing_hard:
                    missing_hard.append(rid)

        if missing_hard:
            raise ValueError(
                f"Cannot install: missing required pack(s) not present in this repository or locally: {', '.join(missing_hard)}."
            )

        # Validate combined catalog in a temp staging dir before touching packs_dir
        tmp_validate_dir = Path(tempfile.mkdtemp(prefix="lc_pack_validate_"))
        try:
            # Copy existing packs (core + writable search dirs, core first) + staged packs to validate
            copied_names: set[str] = set()
            for search_dir in get_pack_search_dirs(packs_dir):
                if not search_dir.is_dir():
                    continue
                for child in sorted(search_dir.iterdir()):
                    if child.is_dir() and not child.name.startswith(".") and (child / "pack.json").is_file():
                        child_pid = str(_read_json(child / "pack.json").get("id") or child.name)
                        if child_pid in seen or child.name in copied_names:
                            continue
                        copied_names.add(child.name)
                        shutil.copytree(child, tmp_validate_dir / child.name)
            for pid in to_install:
                shutil.copytree(Path(staged_packs[pid]["pack_dir"]), tmp_validate_dir / pid)

            test_catalog = load_catalog(None, packs_dir=tmp_validate_dir, include_disabled=True)
            val_errors = validate_catalog(test_catalog, strict_v2=False)
            if val_errors:
                raise ValueError(
                    "Pack validation failed: " + "; ".join(val_errors[:5])
                )
        finally:
            shutil.rmtree(tmp_validate_dir, ignore_errors=True)

        # Pop session now that validation passed
        session = _SYNC_SESSIONS.pop(session_token)

    staging_dir = session.get("staging_dir")
    owns_staging = bool(session.get("owns_staging_dir"))
    now = _utc_now_iso()

    try:
        base_dir.mkdir(parents=True, exist_ok=True)
        installed_results: list[dict[str, Any]] = []
        for pid in to_install:
            sp = staged_packs[pid]
            src_dir = Path(sp["pack_dir"])
            dst_dir = _find_local_pack_dir(base_dir, pid)
            tmp_dst = base_dir / f".{pid}.install.{os.getpid()}.{threading.get_ident()}"
            if tmp_dst.exists():
                shutil.rmtree(tmp_dst, ignore_errors=True)
            try:
                shutil.copytree(src_dir, tmp_dst)

                # Ensure source_repo / source_branch / source_path are recorded in pack.json
                pjson_path = tmp_dst / "pack.json"
                pjson_data = _read_json(pjson_path)
                if not pjson_data.get("source_repo"):
                    pjson_data["source_repo"] = session["repo_url"]
                if not pjson_data.get("source_branch"):
                    pjson_data["source_branch"] = session["branch"]
                if not pjson_data.get("source_path") and sp["subpath"]:
                    pjson_data["source_path"] = sp["subpath"]
                _atomic_write_json(pjson_path, pjson_data)

                if dst_dir.exists():
                    shutil.rmtree(dst_dir)
                os.replace(tmp_dst, dst_dir)
            finally:
                if tmp_dst.exists():
                    shutil.rmtree(tmp_dst, ignore_errors=True)

            _, fresh_items = _scan_pack_directory(dst_dir)
            file_hashes = {rel: it["hash"] for rel, it in fresh_items.items()}

            with DB_LOCK:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO pack_sources (
                            pack_id, repo_url, branch, subpath, last_synced_at, last_commit_sha, file_hashes_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(pack_id) DO UPDATE SET
                            repo_url = excluded.repo_url,
                            branch = excluded.branch,
                            subpath = excluded.subpath,
                            last_synced_at = excluded.last_synced_at,
                            last_commit_sha = COALESCE(excluded.last_commit_sha, pack_sources.last_commit_sha),
                            file_hashes_json = excluded.file_hashes_json
                        """,
                        (
                            pid,
                            session["repo_url"],
                            session["branch"],
                            sp["subpath"],
                            now,
                            session.get("commit_sha"),
                            json.dumps(file_hashes, sort_keys=True, ensure_ascii=False),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO pack_settings (pack_id, disabled, updated_at)
                        VALUES (?, 0, ?)
                        ON CONFLICT(pack_id) DO UPDATE SET
                            disabled = 0,
                            updated_at = excluded.updated_at
                        """,
                        (pid, now),
                    )
            installed_results.append(
                {
                    "pack_id": pid,
                    "name": str(pjson_data.get("name") or pid),
                    "subpath": sp["subpath"],
                }
            )

        from lc_engine import perf_cache

        perf_cache.bump_catalog(conn)
        return {
            "ok": True,
            "installed": installed_results,
            "installed_pack_ids": [r["pack_id"] for r in installed_results],
            "last_synced_at": now,
        }
    finally:
        if owns_staging and staging_dir:
            shutil.rmtree(staging_dir, ignore_errors=True)


def remove_pack(
    conn: sqlite3.Connection,
    pack_id: str,
    cascade: bool = False,
    packs_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Remove an installed pack from disk without touching learner ledger history."""
    pid = _validate_pack_id(pack_id)
    if pid == "local-custom":
        raise ValueError("Local Team Skills ('local-custom') cannot be removed as a pack.")

    base_dir = get_packs_dir(packs_dir)
    catalog = load_catalog(conn, packs_dir=base_dir, include_disabled=True)
    packs = catalog["packs"]
    if pid not in packs:
        raise ValueError(f"Pack '{pid}' is not installed.")

    # Walk transitive required_by dependents
    target_ids: list[str] = [pid]
    seen: set[str] = {pid}
    queue = [pid]
    while queue:
        cur = queue.pop(0)
        for dep_id in packs[cur].get("required_by", []):
            if dep_id in packs and dep_id != "local-custom" and dep_id not in seen:
                seen.add(dep_id)
                target_ids.append(dep_id)
                queue.append(dep_id)

    core_ids = [x for x in target_ids if packs[x].get("storage") == STORAGE_CORE]
    if core_ids:
        if pid in core_ids:
            raise ValueError(
                f"Pack '{pid}' is a core pack that ships read-only with the image and cannot be "
                "removed; disable it instead."
            )
        raise ValueError(
            f"Cannot remove '{pid}': dependent core pack(s) {', '.join(core_ids)} ship read-only "
            "with the image and cannot be removed; disable them instead."
        )

    extra_ids = [x for x in target_ids if x != pid]
    if extra_ids and not cascade:
        return {
            "ok": False,
            "requires_confirmation": True,
            "action": "remove",
            "pack_id": pid,
            "affected_packs": [
                {"id": x, "name": str(packs[x].get("name") or x)} for x in extra_ids
            ],
        }

    soft_dependents = [
        {"id": x, "name": str(packs[x].get("name") or x)}
        for x in packs[pid].get("recommended_by", [])
        if x in packs and x not in seen
    ]

    for tid in target_ids:
        pdir = _find_local_pack_dir(base_dir, tid)
        if pdir.is_dir():
            shutil.rmtree(pdir)

    with DB_LOCK:
        with conn:
            for tid in target_ids:
                conn.execute("DELETE FROM pack_sources WHERE pack_id = ?", (tid,))
                conn.execute("DELETE FROM pack_settings WHERE pack_id = ?", (tid,))

    from lc_engine import perf_cache

    perf_cache.bump_catalog(conn)
    return {
        "ok": True,
        "pack_id": pid,
        "removed_pack_ids": target_ids,
        "soft_dependents": soft_dependents,
    }
