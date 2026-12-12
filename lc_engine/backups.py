"""Separate-key encrypted backup archives, retention pruning, and scheduled daily runner.

Security invariants:
- When the live database is encrypted (or `WC_REQUIRE_ENCRYPTION=1`), backups MUST be
  encrypted under a SEPARATE backup key (`WC_BACKUP_KEY_FILE` / `/run/secrets/wc_backup_key`).
- Missing backup key raises `ServiceUnavailableError` (HTTP 503).
- Identical DB and backup keys are actively refused (`ensure_keys_distinct`).
- Export uses `sqlcipher_export` directly into a `0o700` staging directory so zero
  plaintext SQLite bytes ever touch `/tmp` or disk, and verifies `PRAGMA integrity_check`,
  `PRAGMA user_version`, and non-plaintext header before packaging.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import secrets
import shutil
import stat
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from lc_engine import audit_log
from lc_engine.crypto import (
    chmod_strict,
    ensure_keys_distinct,
    export_encrypted_db,
    export_plaintext_db,
    get_connection_key_file,
    is_connection_encrypted,
    is_encryption_required,
    load_raw_key_hex,
    resolve_backup_key_file,
    resolve_db_key_file,
    verify_encrypted_db,
)
from lc_engine.db import DB_LOCK, _main_db_file
from lc_engine.errors import ServiceUnavailableError
from lc_engine.logging_setup import log_event
from lc_engine.packs import get_packs_dir

BACKUP_DB_ARCNAME = "workcurriculum.db"
BACKUP_MANIFEST_ARCNAME = "backup-manifest.json"
BACKUP_PREFIX = "workcurriculum-backup-"
BACKUP_FORMAT_VERSION = 2

MAX_BACKUP_ZIP_MEMBERS = 10000
MAX_LOCAL_CUSTOM_FILE_BYTES = 10 * 1024 * 1024
MAX_LOCAL_CUSTOM_TOTAL_BYTES = 100 * 1024 * 1024


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _has_symlink_component(path: Path, stop_at: Path) -> bool:
    cur = path
    while True:
        if cur.is_symlink():
            return True
        if cur == stop_at or cur.parent == cur:
            break
        cur = cur.parent
    return False


def _collect_local_custom_files(packs_dir: Optional[Union[str, Path]]) -> List[Tuple[Path, str]]:
    """Return sorted `(file_path, zip_arcname)` pairs under `packs/local-custom/` (symlink-safe)."""
    packs_root = get_packs_dir(packs_dir)
    local_custom = packs_root / "local-custom"
    if not local_custom.is_dir() or local_custom.is_symlink():
        return []
    local_custom_resolved = local_custom.resolve()
    items: List[Tuple[Path, str]] = []
    for item in sorted(local_custom.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        if _has_symlink_component(item, local_custom):
            continue
        try:
            rel = item.resolve().relative_to(local_custom_resolved)
        except (ValueError, OSError):
            continue
        arcname = f"packs/local-custom/{rel.as_posix()}"
        items.append((item, arcname))
    return items


def validate_backup_zip_members(zf: zipfile.ZipFile) -> List[zipfile.ZipInfo]:
    """Validate all members in a backup zip against zip-slip, symlinks, and unexpected paths."""
    infos = zf.infolist()
    if len(infos) > MAX_BACKUP_ZIP_MEMBERS:
        raise ValueError(f"Backup archive exceeds maximum member count ({MAX_BACKUP_ZIP_MEMBERS}).")

    safe_infos: List[zipfile.ZipInfo] = []
    for info in infos:
        name = info.filename
        if not name or "\x00" in name or "\\" in name:
            raise ValueError(f"Unsafe backup archive member path: {name!r}")
        if name.startswith("/") or (len(name) >= 2 and name[1] == ":"):
            raise ValueError(f"Absolute path forbidden in backup archive: {name!r}")

        # Check UNIX mode bits for symlinks / special files.
        unix_mode = info.external_attr >> 16
        if unix_mode and stat.S_ISLNK(unix_mode):
            raise ValueError(f"Symlink member forbidden in backup archive: {name!r}")

        normalized = posixpath.normpath(name)
        parts = [p for p in name.split("/") if p]
        if any(p == ".." for p in parts) or normalized.startswith("..") or normalized.startswith("/"):
            raise ValueError(f"Path traversal forbidden in backup archive: {name!r}")

        if info.is_dir():
            if not (
                normalized in ("packs", "packs/local-custom")
                or normalized.startswith("packs/local-custom/")
            ):
                raise ValueError(f"Unexpected directory in backup archive: {name!r}")
            continue

        if normalized not in (BACKUP_DB_ARCNAME, BACKUP_MANIFEST_ARCNAME) and not normalized.startswith(
            "packs/local-custom/"
        ):
            raise ValueError(f"Unexpected file in backup archive: {name!r}")

        safe_infos.append(info)
    return safe_infos


def _choose_staging_parent(output_path: Optional[Union[str, Path]]) -> Optional[str]:
    """Pick a writable staging parent directory outside small /tmp tmpfs mounts when available."""
    if output_path is not None:
        parent = Path(output_path).parent
        parent.mkdir(parents=True, exist_ok=True)
        return str(parent)
    env_dir = os.environ.get("WC_BACKUP_DIR", "").strip()
    if env_dir:
        candidate = Path(env_dir)
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            if os.access(str(candidate), os.W_OK | os.X_OK):
                return str(candidate)
        except OSError:
            pass
    return None


def create_backup_archive(
    conn: Any,
    *,
    packs_dir: Optional[Union[str, Path]] = None,
    backup_key_file: Optional[Union[str, Path]] = None,
    output_path: Optional[Union[str, Path]] = None,
) -> Tuple[Optional[bytes], str, Dict[str, Any]]:
    """Create a consistent backup archive containing the DB, `backup-manifest.json`, and `local-custom/`.

    When `output_path` is provided, writes atomically to `output_path` (`0o600`) and returns
    `(None, filename, manifest)` to avoid buffering large archives in RAM.
    When `output_path` is None, returns `(zip_bytes, filename, manifest)` for HTTP download.
    """
    encrypted_mode = is_connection_encrypted(conn) or is_encryption_required()
    main_db_path = _main_db_file(conn)

    backup_key_hex: Optional[str] = None
    if encrypted_mode:
        resolved_backup_key = resolve_backup_key_file(backup_key_file)
        if resolved_backup_key is None or not resolved_backup_key.is_file():
            raise ServiceUnavailableError(
                "Encrypted backup key is not configured. Mount a separate 256-bit key file "
                "and set WC_BACKUP_KEY_FILE (or /run/secrets/wc_backup_key)."
            )
        backup_key_hex = load_raw_key_hex(
            resolved_backup_key, db_path=main_db_path, label="backup key"
        )
        primary_key_file = get_connection_key_file(conn) or resolve_db_key_file()
        if primary_key_file is not None:
            primary_key_hex = load_raw_key_hex(
                primary_key_file, db_path=main_db_path, label="DB key"
            )
            try:
                ensure_keys_distinct(
                    primary_key_hex,
                    backup_key_hex,
                    label_a="DB key",
                    label_b="backup key",
                )
            except RuntimeError as exc:
                raise ServiceUnavailableError(str(exc)) from exc

    now_dt = datetime.now(timezone.utc)
    created_at = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = now_dt.strftime("%Y%m%d-%H%M%S")
    filename = f"{BACKUP_PREFIX}{stamp}.zip"

    staging_parent = _choose_staging_parent(output_path)
    tmp_dir = Path(tempfile.mkdtemp(prefix=".wc_backup_", dir=staging_parent))
    chmod_strict(tmp_dir, 0o700)
    try:
        backup_db_path = tmp_dir / BACKUP_DB_ARCNAME
        with DB_LOCK:
            if encrypted_mode:
                assert backup_key_hex is not None
                export_meta = export_encrypted_db(
                    conn,
                    backup_db_path,
                    backup_key_hex,
                    preserve_user_version=True,
                    verify=False,
                )
            else:
                export_meta = export_plaintext_db(conn, backup_db_path)

        # Verify standalone exported backup outside DB_LOCK so PRAGMA integrity_check never stalls HTTP traffic.
        if encrypted_mode:
            assert backup_key_hex is not None
            verify_encrypted_db(
                backup_db_path,
                backup_key_hex,
                expected_user_version=int(export_meta["user_version"]),
            )

        db_sha256 = _sha256_file(backup_db_path)
        local_custom_files = _collect_local_custom_files(packs_dir)
        manifest: Dict[str, Any] = {
            "format_version": BACKUP_FORMAT_VERSION,
            "created_at": created_at,
            "encrypted": bool(encrypted_mode),
            "schema_version": int(export_meta["user_version"]),
            "db_filename": BACKUP_DB_ARCNAME,
            "db_sha256": db_sha256,
            "includes_local_custom_packs": len(local_custom_files) > 0,
            "packs_files_count": len(local_custom_files),
        }
        manifest_bytes = (
            json.dumps(manifest, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
        ).encode("utf-8")

        db_compression = zipfile.ZIP_STORED if encrypted_mode else zipfile.ZIP_DEFLATED

        if output_path is not None:
            dest = Path(output_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            staged = dest.with_name(f".{dest.name}.{secrets.token_hex(8)}.tmp")
            fd = os.open(str(staged), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            try:
                with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr(BACKUP_MANIFEST_ARCNAME, manifest_bytes)
                    zf.write(backup_db_path, arcname=BACKUP_DB_ARCNAME, compress_type=db_compression)
                    for item_path, arcname in local_custom_files:
                        zf.write(item_path, arcname=arcname)
                chmod_strict(staged, 0o600)
                os.replace(str(staged), str(dest))
                chmod_strict(dest, 0o600)
            except BaseException:
                try:
                    staged.unlink()
                except OSError:
                    pass
                raise
            return None, dest.name, manifest

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(BACKUP_MANIFEST_ARCNAME, manifest_bytes)
            zf.write(backup_db_path, arcname=BACKUP_DB_ARCNAME, compress_type=db_compression)
            for item_path, arcname in local_custom_files:
                zf.write(item_path, arcname=arcname)
        return buf.getvalue(), filename, manifest
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def list_backup_archives(backup_dir: Union[str, Path]) -> List[Path]:
    """Return `workcurriculum-backup-*.zip` files sorted newest-first by (mtime, name)."""
    root = Path(backup_dir)
    if not root.is_dir():
        return []
    found: List[Tuple[float, str, Path]] = []
    for entry in root.iterdir():
        if not entry.name.startswith(BACKUP_PREFIX) or not entry.name.endswith(".zip"):
            continue
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        found.append((mtime, entry.name, entry))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in found]


def prune_backups(
    backup_dir: Union[str, Path],
    *,
    retention_days: int = 30,
    min_keep: int = 7,
    now: Optional[float] = None,
) -> List[Path]:
    """Prune backup archives older than `retention_days` while always keeping `min_keep` newest."""
    keep_count = max(0, int(min_keep))
    cutoff = (time.time() if now is None else float(now)) - max(0, int(retention_days)) * 86400.0
    archives = list_backup_archives(backup_dir)
    pruned: List[Path] = []
    for idx, archive in enumerate(archives):
        if idx < keep_count:
            continue
        try:
            if archive.stat().st_mtime < cutoff:
                archive.unlink()
                pruned.append(archive)
        except OSError:
            continue
    return pruned


def _unique_backup_path(backup_dir: Path, base_filename: str) -> Path:
    dest = backup_dir / base_filename
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    counter = 1
    while True:
        candidate = backup_dir / f"{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def run_scheduled_backup(
    conn: Any,
    backup_dir: Union[str, Path],
    *,
    packs_dir: Optional[Union[str, Path]] = None,
    backup_key_file: Optional[Union[str, Path]] = None,
    retention_days: int = 30,
    min_keep: int = 7,
) -> Dict[str, Any]:
    """Write an atomic encrypted backup into `backup_dir`, prune old archives, and audit-log."""
    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    chmod_strict(target_dir, 0o700)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest_path = _unique_backup_path(target_dir, f"{BACKUP_PREFIX}{stamp}.zip")
    _, final_name, manifest = create_backup_archive(
        conn,
        packs_dir=packs_dir,
        backup_key_file=backup_key_file,
        output_path=dest_path,
    )
    pruned = prune_backups(
        target_dir,
        retention_days=retention_days,
        min_keep=min_keep,
    )
    size_bytes = dest_path.stat().st_size if dest_path.is_file() else 0

    try:
        audit_log.record_security_event(
            conn,
            "scheduled_backup_completed",
            meta={
                "encrypted": bool(manifest["encrypted"]),
                "pruned": len(pruned),
                "schema_version": int(manifest["schema_version"]),
                "packs_files_count": int(manifest["packs_files_count"]),
            },
        )
    except Exception:
        # Never discard a completed, verified backup if security_events table is unavailable.
        pass

    log_event(
        "scheduled_backup_completed",
        encrypted=bool(manifest["encrypted"]),
        pruned=len(pruned),
        schema_version=int(manifest["schema_version"]),
        size_bytes=size_bytes,
    )
    return {
        "path": str(dest_path),
        "filename": final_name,
        "size_bytes": size_bytes,
        "manifest": manifest,
        "pruned_count": len(pruned),
        "pruned": [p.name for p in pruned],
    }


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_float(name: str, default: float, minimum: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(minimum, val)


def _env_int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, val)


class BackupScheduler:
    """Background daemon thread running periodic encrypted backups + retention pruning."""

    def __init__(
        self,
        conn_or_factory: Union[Any, Callable[[], Any]],
        backup_dir: Union[str, Path],
        *,
        packs_dir: Optional[Union[str, Path]] = None,
        backup_key_file: Optional[Union[str, Path]] = None,
        interval_hours: float = 24.0,
        retention_days: int = 30,
        min_keep: int = 7,
        run_on_start: bool = False,
        startup_delay_seconds: float = 0.05,
    ) -> None:
        self._conn_or_factory = conn_or_factory
        self.backup_dir = Path(backup_dir)
        self.packs_dir = Path(packs_dir) if packs_dir is not None else None
        self.backup_key_file = Path(backup_key_file) if backup_key_file is not None else None
        self.interval_hours = max(0.0001, float(interval_hours))
        self.interval_seconds = self.interval_hours * 3600.0
        self.retention_days = max(0, int(retention_days))
        self.min_keep = max(1, int(min_keep))
        self.run_on_start = bool(run_on_start)
        self.startup_delay_seconds = max(0.0, float(startup_delay_seconds))

        self._stop_event = threading.Event()
        self._run_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.run_count: int = 0
        self.last_result: Optional[Dict[str, Any]] = None
        self.last_error: Optional[str] = None

    @classmethod
    def from_env(
        cls,
        conn_or_factory: Union[Any, Callable[[], Any]],
        *,
        packs_dir: Optional[Union[str, Path]] = None,
        backup_key_file: Optional[Union[str, Path]] = None,
    ) -> Optional["BackupScheduler"]:
        raw_dir = os.environ.get("WC_BACKUP_DIR", "").strip()
        if not raw_dir:
            return None
        return cls(
            conn_or_factory,
            Path(raw_dir),
            packs_dir=packs_dir,
            backup_key_file=backup_key_file,
            interval_hours=_env_float("WC_BACKUP_INTERVAL_HOURS", 24.0, minimum=0.01),
            retention_days=_env_int("WC_BACKUP_RETENTION_DAYS", 30, minimum=0),
            min_keep=_env_int("WC_BACKUP_MIN_KEEP", 7, minimum=1),
            run_on_start=_env_bool("WC_BACKUP_ON_START", False),
        )

    def _resolve_conn(self) -> Any:
        # Note: sqlite3 / sqlcipher3 Connection objects implement __call__, so check `.execute` first.
        if hasattr(self._conn_or_factory, "execute"):
            return self._conn_or_factory
        if callable(self._conn_or_factory):
            return self._conn_or_factory()
        return self._conn_or_factory

    def _needs_initial_backup(self) -> bool:
        if self.run_on_start:
            return True
        archives = list_backup_archives(self.backup_dir)
        if not archives:
            return True
        try:
            newest_age = time.time() - archives[0].stat().st_mtime
        except OSError:
            return True
        return newest_age >= self.interval_seconds

    def run_once(self) -> Optional[Dict[str, Any]]:
        """Execute a single scheduled backup tick safely (catches & logs errors without crashing)."""
        with self._run_lock:
            try:
                conn = self._resolve_conn()
                result = run_scheduled_backup(
                    conn,
                    self.backup_dir,
                    packs_dir=self.packs_dir,
                    backup_key_file=self.backup_key_file,
                    retention_days=self.retention_days,
                    min_keep=self.min_keep,
                )
                self.last_result = result
                self.last_error = None
                self.run_count += 1
                return result
            except Exception as exc:
                self.last_error = type(exc).__name__
                log_event(
                    "scheduled_backup_failed",
                    level="error",
                    exc_class=type(exc).__name__,
                )
                return None

    def _loop(self) -> None:
        if self._needs_initial_backup():
            if self.startup_delay_seconds > 0 and self._stop_event.wait(self.startup_delay_seconds):
                return
            if not self._stop_event.is_set():
                self.run_once()
        while not self._stop_event.wait(self.interval_seconds):
            self.run_once()

    def start(self) -> bool:
        """Start the daemon backup scheduler thread (idempotent)."""
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="wc-backup-scheduler",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> None:
        """Signal the scheduler to stop and wait cleanly for the thread to exit."""
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
