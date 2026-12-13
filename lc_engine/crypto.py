"""SQLCipher encryption-at-rest and 256-bit key-file management for WorkCurriculum.

Security invariants:
- Raw encryption keys are NEVER accepted from environment variables (`WC_DB_KEY`,
  `WC_BACKUP_KEY` are actively rejected). Keys MUST live in `0o600` secret files
  referenced by `WC_DB_KEY_FILE` / `WC_BACKUP_KEY_FILE` (or `/run/secrets/*`).
- Key files MUST NOT reside inside the database data directory.
- Every SQLCipher connection applies `PRAGMA key = "x'<64-hex>'"`,
  `PRAGMA cipher_memory_security = ON`, and `PRAGMA temp_store = MEMORY`, and
  verifies decryption immediately before returning.
- `sqlcipher_export(...)` does not copy `PRAGMA user_version` automatically;
  `export_encrypted_db` explicitly copies `user_version` before `DETACH DATABASE`
  and verifies ciphertext header + `PRAGMA integrity_check` on the exported file.
"""

from __future__ import annotations

import hmac
import os
import re
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Type, Union

try:
    from sqlcipher3 import dbapi2 as _sqlcipher_dbapi2
except ImportError:  # pragma: no cover - tested via has_sqlcipher / monkeypatch
    _sqlcipher_dbapi2 = None  # type: ignore[assignment]

DEFAULT_DB_KEY_FILE = Path("/run/secrets/wc_db_key")
DEFAULT_BACKUP_KEY_FILE = Path("/run/secrets/wc_backup_key")
SQLITE_PLAINTEXT_HEADER = b"SQLite format 3\x00"

_HEX_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_FORBIDDEN_KEY_ENV_VARS = ("WC_DB_KEY", "WC_BACKUP_KEY")

# Fallback registry if a raw sqlcipher3 connection (not created via our subclass) is marked.
_CONN_META_LOCK = threading.RLock()
_ENCRYPTED_CONN_META: Dict[int, Optional[Path]] = {}


def _build_db_error_tuples() -> Tuple[
    Tuple[Type[BaseException], ...],
    Tuple[Type[BaseException], ...],
    Tuple[Type[BaseException], ...],
    Tuple[Type[BaseException], ...],
]:
    errors: list[Type[BaseException]] = [sqlite3.Error]
    integrity: list[Type[BaseException]] = [sqlite3.IntegrityError]
    operational: list[Type[BaseException]] = [sqlite3.OperationalError]
    database: list[Type[BaseException]] = [sqlite3.DatabaseError]
    if _sqlcipher_dbapi2 is not None:
        errors.append(_sqlcipher_dbapi2.Error)
        integrity.append(_sqlcipher_dbapi2.IntegrityError)
        operational.append(_sqlcipher_dbapi2.OperationalError)
        database.append(_sqlcipher_dbapi2.DatabaseError)
    return tuple(errors), tuple(integrity), tuple(operational), tuple(database)


DB_ERRORS, DB_INTEGRITY_ERRORS, DB_OPERATIONAL_ERRORS, DB_DATABASE_ERRORS = _build_db_error_tuples()


if _sqlcipher_dbapi2 is not None:

    class _WCSQLCipherConnection(_sqlcipher_dbapi2.Connection):
        """SQLCipher connection carrying explicit encryption state & key-file metadata."""

        _wc_encrypted: bool = False
        _wc_key_file: Optional[Path] = None
        _wc_db_key: Optional[str] = None

        def close(self) -> None:
            unmark_connection(self)
            try:
                from lc_engine import perf_cache

                perf_cache.evict_connection(self)
            except Exception:
                pass
            super().close()

else:  # pragma: no cover - only when sqlcipher3 is not installed
    _WCSQLCipherConnection = None  # type: ignore[assignment,misc]


def has_sqlcipher() -> bool:
    """Return True iff `sqlcipher3.dbapi2` is importable in this runtime."""
    return _sqlcipher_dbapi2 is not None


def get_sqlcipher_module() -> Any:
    """Return `sqlcipher3.dbapi2` or fail closed with a clear RuntimeError."""
    if _sqlcipher_dbapi2 is None:
        raise RuntimeError(
            "SQLCipher encryption requires the `sqlcipher3` package, which is not installed "
            "in this Python environment. Install dependencies from requirements.txt or run inside "
            "the configured virtual environment / container."
        )
    return _sqlcipher_dbapi2


def is_encryption_required() -> bool:
    """Return True when `WC_REQUIRE_ENCRYPTION` is enabled (`1`/`true`/`yes`/`on`)."""
    raw = os.environ.get("WC_REQUIRE_ENCRYPTION", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def refuse_env_keys() -> None:
    """Fail closed if raw DB or backup keys are passed via environment variables."""
    for var in _FORBIDDEN_KEY_ENV_VARS:
        if os.environ.get(var, "").strip():
            raise RuntimeError(
                f"Refusing to read raw encryption key from environment variable {var}. "
                "Store the 256-bit key in a 0600 secret file and configure "
                "WC_DB_KEY_FILE / WC_BACKUP_KEY_FILE instead."
            )


def _is_real_file_path(db_path: Optional[Union[str, Path]]) -> bool:
    if db_path is None:
        return False
    s = str(db_path).strip()
    return bool(s) and s != ":memory:" and not s.startswith("file:")


def resolve_db_key_file(explicit: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """Resolve the primary DB key file path.

    Returns `explicit` if provided, else `WC_DB_KEY_FILE` if set, else
    `/run/secrets/wc_db_key` ONLY when `WC_REQUIRE_ENCRYPTION` is enabled.
    """
    refuse_env_keys()
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit).strip())
    env_file = os.environ.get("WC_DB_KEY_FILE", "").strip()
    if env_file:
        return Path(env_file)
    if is_encryption_required():
        return DEFAULT_DB_KEY_FILE
    return None


def resolve_backup_key_file(explicit: Optional[Union[str, Path]] = None) -> Optional[Path]:
    """Resolve the separate backup key file path.

    Returns `explicit` if provided, else `WC_BACKUP_KEY_FILE` if set, else
    `/run/secrets/wc_backup_key` when that file exists.
    """
    refuse_env_keys()
    if explicit is not None and str(explicit).strip():
        return Path(str(explicit).strip())
    env_file = os.environ.get("WC_BACKUP_KEY_FILE", "").strip()
    if env_file:
        return Path(env_file)
    if DEFAULT_BACKUP_KEY_FILE.is_file():
        return DEFAULT_BACKUP_KEY_FILE
    return None


def validate_raw_key_hex(key_hex: str, *, label: str = "DB key") -> str:
    """Validate and normalize a 64-character lowercase hex 256-bit raw key."""
    if not isinstance(key_hex, str):
        raise RuntimeError(f"{label} must be a 64-character hexadecimal string.")
    normalized = key_hex.strip().lower()
    if not _HEX_KEY_RE.fullmatch(normalized):
        raise RuntimeError(
            f"{label} is malformed: expected a 256-bit raw key (32 raw bytes or 64 hex chars)."
        )
    return normalized


def _ensure_key_outside_db_dir(key_file: Path, db_path: Optional[Union[str, Path]], label: str) -> None:
    if not _is_real_file_path(db_path):
        return
    candidates = [key_file.absolute()]
    try:
        candidates.append(key_file.resolve())
        db_dirs = {Path(str(db_path)).resolve().parent, Path(str(db_path)).absolute().parent}
    except OSError:
        db_dirs = {Path(str(db_path)).absolute().parent}
    for candidate in candidates:
        for db_dir in db_dirs:
            try:
                candidate.relative_to(db_dir)
            except ValueError:
                continue
            raise RuntimeError(
                f"{label} file must not be located inside the database data directory ({db_dir}). "
                "Mount encryption keys separately (e.g. /run/secrets/)."
            )


MAX_KEY_FILE_BYTES = 1024


def load_raw_key_hex(
    key_file: Union[str, Path],
    *,
    db_path: Optional[Union[str, Path]] = None,
    label: str = "DB key",
) -> str:
    """Load and strictly validate a 256-bit raw key from a regular secret file.

    Accepts either exact 32 raw bytes or 64 ASCII hex chars (with optional surrounding
    whitespace/newline). Refuses non-regular files (directories, FIFOs, devices, sockets)
    and oversized files to avoid blocking or OOM. Never includes key material in exceptions.
    """
    refuse_env_keys()
    path = Path(key_file)
    if not path.exists():
        raise RuntimeError(f"{label} file does not exist: {path}")
    if path.is_dir():
        raise RuntimeError(f"{label} path is a directory, expected a secret file: {path}")
    if not path.is_file():
        raise RuntimeError(f"{label} path must be a regular secret file (not a FIFO/device/socket): {path}")
    _ensure_key_outside_db_dir(path, db_path, label)
    try:
        st = path.stat()
        if os.name == "posix" and (st.st_mode & 0o004):
            try:
                from lc_engine.logging_setup import log_event

                log_event("key_file_world_readable", level="warning", label=label)
            except Exception:
                pass
        if st.st_size > MAX_KEY_FILE_BYTES:
            raise RuntimeError(
                f"{label} file is unexpectedly large ({st.st_size} bytes; expected a 256-bit raw key)."
            )
        with path.open("rb") as fh:
            raw = fh.read(MAX_KEY_FILE_BYTES + 1)
    except OSError as exc:
        raise RuntimeError(f"Unable to read {label} file ({path}): {exc.strerror or type(exc).__name__}") from exc

    if len(raw) > MAX_KEY_FILE_BYTES:
        raise RuntimeError(f"{label} file exceeds maximum allowed size for a 256-bit raw key.")

    if len(raw) == 0:
        raise RuntimeError(f"{label} file is empty: {path}")

    if len(raw) == 32:
        if raw == b"\x00" * 32 or not raw.strip():
            raise RuntimeError(f"{label} file contains a weak/blank 32-byte value.")
        return validate_raw_key_hex(raw.hex(), label=label)

    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise RuntimeError(
            f"{label} file must contain either exact 32 raw bytes or 64 ASCII hex characters."
        ) from exc

    normalized = text.strip().lower()
    if not _HEX_KEY_RE.fullmatch(normalized):
        raise RuntimeError(
            f"{label} file must contain either exact 32 raw bytes or 64 hexadecimal characters (256-bit raw key)."
        )
    if normalized == "0" * 64:
        raise RuntimeError(f"{label} file contains an all-zero key.")
    return normalized


def chmod_strict(path: Union[str, Path], mode: int = 0o600) -> None:
    """Best-effort strict permission enforcement on POSIX filesystems."""
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass


def generate_raw_key_file(dest: Union[str, Path], *, force: bool = False) -> Path:
    """Generate a 256-bit random hex key file atomically with strict 0o600 permissions."""
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not force:
        raise FileExistsError(f"Key file already exists: {target} (pass --force to overwrite).")

    payload = f"{secrets.token_hex(32)}\n".encode("ascii")
    if not force:
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            try:
                target.unlink()
            except OSError:
                pass
            raise
        chmod_strict(target, 0o600)
        return target

    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        chmod_strict(tmp_path, 0o600)
        os.replace(str(tmp_path), str(target))
        chmod_strict(target, 0o600)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return target


def ensure_keys_distinct(
    key_a_hex: str,
    key_b_hex: str,
    *,
    label_a: str = "DB key",
    label_b: str = "backup key",
) -> None:
    """Raise RuntimeError if two 256-bit keys are identical (constant-time compare)."""
    a = validate_raw_key_hex(key_a_hex, label=label_a)
    b = validate_raw_key_hex(key_b_hex, label=label_b)
    if hmac.compare_digest(a, b):
        raise RuntimeError(f"{label_a} and {label_b} must be distinct keys.")


def is_plaintext_sqlite_file(path: Union[str, Path]) -> bool:
    """Return True iff `path` exists, has >= 16 bytes, and starts with `SQLite format 3\\x00`."""
    p = Path(path)
    if not p.is_file():
        return False
    try:
        with p.open("rb") as fh:
            header = fh.read(len(SQLITE_PLAINTEXT_HEADER))
    except OSError:
        return False
    return len(header) == len(SQLITE_PLAINTEXT_HEADER) and header == SQLITE_PLAINTEXT_HEADER


def mark_connection_encrypted(conn: Any, *, key_file: Optional[Union[str, Path]] = None) -> None:
    """Record that `conn` is an encrypted SQLCipher connection."""
    kf = Path(key_file) if key_file is not None else None
    if _WCSQLCipherConnection is not None and isinstance(conn, _WCSQLCipherConnection):
        conn._wc_encrypted = True
        conn._wc_key_file = kf
        return
    with _CONN_META_LOCK:
        _ENCRYPTED_CONN_META[id(conn)] = kf


def unmark_connection(conn: Any) -> None:
    """Remove fallback encryption metadata for a closed connection."""
    with _CONN_META_LOCK:
        _ENCRYPTED_CONN_META.pop(id(conn), None)


def get_connection_key_file(conn: Any) -> Optional[Path]:
    """Return the key file path associated with an encrypted connection, if known."""
    if getattr(conn, "_wc_encrypted", False):
        return getattr(conn, "_wc_key_file", None)
    with _CONN_META_LOCK:
        return _ENCRYPTED_CONN_META.get(id(conn))


def _connection_main_file(conn: Any) -> Optional[str]:
    try:
        for row in conn.execute("PRAGMA database_list").fetchall():
            if row[1] == "main":
                return row[2] or None
    except DB_ERRORS:
        return None
    return None


def is_connection_encrypted(conn: Any) -> bool:
    """Return True iff `conn` is a live encrypted SQLCipher connection."""
    if conn is None:
        return False
    if getattr(conn, "_wc_encrypted", False):
        return True
    if _sqlcipher_dbapi2 is None or not isinstance(conn, _sqlcipher_dbapi2.Connection):
        return False
    with _CONN_META_LOCK:
        if id(conn) in _ENCRYPTED_CONN_META:
            return True
    # Defense-in-depth for file-backed SQLCipher connections opened outside `get_connection`.
    file_path = _connection_main_file(conn)
    if file_path:
        p = Path(file_path)
        try:
            if p.is_file() and p.stat().st_size >= len(SQLITE_PLAINTEXT_HEADER):
                return not is_plaintext_sqlite_file(p)
        except OSError:
            return False
    return False


def cleanup_sqlite_sidecars(db_path: Union[str, Path]) -> None:
    """Remove SQLite `-wal` and `-shm` sidecar files next to `db_path` if present."""
    base = str(db_path)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{base}{suffix}")
        try:
            if sidecar.exists():
                sidecar.unlink()
        except OSError:
            pass


def open_sqlcipher_connection(
    db_path: Union[str, Path],
    key_hex: str,
    *,
    key_file: Optional[Union[str, Path]] = None,
    readonly: bool = False,
    set_wal: bool = True,
    timeout: float = 30.0,
) -> Any:
    """Open and verify an encrypted SQLCipher connection using a validated 256-bit raw key."""
    sc = get_sqlcipher_module()
    clean_hex = validate_raw_key_hex(key_hex, label="DB key")
    path_str = str(db_path)

    created_new = False
    if _is_real_file_path(path_str):
        p = Path(path_str)
        if p.exists() and is_plaintext_sqlite_file(p):
            raise RuntimeError(
                f"Database file {p} is unencrypted plaintext SQLite while encryption is enabled. "
                "Encrypt it first with: python3 scripts/rekey.py --db <path> "
                "--encrypt-plaintext --new-key-file <key-file>"
            )
        if not readonly:
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists():
                # Pre-create with 0o600 so the new encrypted file never has wider permissions.
                fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                created_new = True

    conn = sc.connect(
        path_str,
        timeout=timeout,
        check_same_thread=False,
        factory=_WCSQLCipherConnection,
    )
    conn.row_factory = sc.Row
    try:
        conn.execute(f"PRAGMA key = \"x'{clean_hex}'\";")
        conn.execute("PRAGMA cipher_memory_security = ON;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        if readonly:
            conn.execute("PRAGMA query_only = ON;")
        elif set_wal:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        # Force page-1 decryption immediately so a wrong key fails closed at connect time.
        conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
    except DB_ERRORS as exc:
        try:
            conn.close()
        except Exception:
            pass
        if created_new:
            try:
                Path(path_str).unlink()
            except OSError:
                pass
            cleanup_sqlite_sidecars(path_str)
        raise RuntimeError(
            "Failed to unlock encrypted database: wrong key or corrupted database."
        ) from exc

    mark_connection_encrypted(conn, key_file=key_file)
    try:
        from lc_engine import perf_cache

        conn._wc_db_key = perf_cache.compute_db_key(path_str)
    except Exception:
        pass
    if _is_real_file_path(path_str) and not readonly:
        chmod_strict(path_str, 0o600)
    return conn


def verify_encrypted_db(
    db_path: Union[str, Path],
    key_hex: str,
    *,
    expected_user_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Verify an encrypted SQLCipher file on disk: ciphertext header, integrity, and user_version."""
    target = Path(db_path)
    if not target.is_file():
        raise RuntimeError(f"Encrypted database file does not exist: {target}")
    size_bytes = target.stat().st_size
    if size_bytes <= 0:
        raise RuntimeError(f"Encrypted database file is empty: {target}")
    if is_plaintext_sqlite_file(target):
        raise RuntimeError(f"Security violation: exported database {target} has a plaintext SQLite header!")

    conn = open_sqlcipher_connection(target, key_hex, readonly=True)
    try:
        ic_rows = conn.execute("PRAGMA integrity_check;").fetchall()
        if len(ic_rows) != 1 or str(ic_rows[0][0]).lower() != "ok":
            raise RuntimeError(
                f"Encrypted database failed PRAGMA integrity_check: {[tuple(r) for r in ic_rows[:5]]}"
            )
        uv_row = conn.execute("PRAGMA user_version;").fetchone()
        actual_uv = int(uv_row[0]) if uv_row is not None else 0
        if expected_user_version is not None and actual_uv != int(expected_user_version):
            raise RuntimeError(
                f"Encrypted database user_version mismatch: expected {int(expected_user_version)}, got {actual_uv}."
            )
        return {
            "integrity": "ok",
            "user_version": actual_uv,
            "size_bytes": size_bytes,
            "encrypted": True,
        }
    finally:
        conn.close()


def export_encrypted_db(
    conn: Any,
    dest_path: Union[str, Path],
    dest_key_hex: str,
    *,
    preserve_user_version: bool = True,
    verify: bool = True,
) -> Dict[str, Any]:
    """Export a SQLCipher connection (encrypted or plaintext opened via sqlcipher3) to a new
    SQLCipher-encrypted database file under `dest_key_hex`.

    Explicitly preserves `PRAGMA user_version` (which `sqlcipher_export` does not copy),
    enforces `0o600` permissions, and verifies ciphertext header + `PRAGMA integrity_check`.
    """
    sc = get_sqlcipher_module()
    if not isinstance(conn, sc.Connection):
        raise RuntimeError(
            "export_encrypted_db requires a sqlcipher3 connection; refusing to export from plain sqlite3."
        )
    clean_hex = validate_raw_key_hex(dest_key_hex, label="destination key")

    if conn.in_transaction:
        conn.commit()

    uv_row = conn.execute("PRAGMA user_version;").fetchone()
    source_uv = int(uv_row[0]) if uv_row is not None else 0

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    cleanup_sqlite_sidecars(dest)

    # Pre-create with 0o600 so destination never exists with wider permissions.
    fd = os.open(str(dest), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)

    attached = False
    try:
        conn.execute(f"ATTACH DATABASE ? AS wc_export KEY \"x'{clean_hex}'\";", (str(dest),))
        attached = True
        conn.execute("SELECT sqlcipher_export('wc_export');")
        if preserve_user_version:
            conn.execute(f"PRAGMA wc_export.user_version = {source_uv};")
    except BaseException:
        if attached:
            try:
                conn.execute("DETACH DATABASE wc_export;")
            except Exception:
                pass
            attached = False
        try:
            dest.unlink()
        except OSError:
            pass
        cleanup_sqlite_sidecars(dest)
        raise
    finally:
        if attached:
            conn.execute("DETACH DATABASE wc_export;")

    chmod_strict(dest, 0o600)
    cleanup_sqlite_sidecars(dest)

    if verify:
        return verify_encrypted_db(
            dest,
            clean_hex,
            expected_user_version=source_uv if preserve_user_version else None,
        )
    return {
        "integrity": "unverified",
        "user_version": source_uv if preserve_user_version else 0,
        "size_bytes": dest.stat().st_size if dest.is_file() else 0,
        "encrypted": True,
    }


def export_plaintext_db(conn: sqlite3.Connection, dest_path: Union[str, Path]) -> Dict[str, Any]:
    """Export an UNENCRYPTED sqlite3 connection via online `.backup()`.

    NEVER allows silently downgrading an encrypted connection to plaintext.
    """
    if is_connection_encrypted(conn) or is_encryption_required():
        raise RuntimeError(
            "Refusing plaintext database export when database encryption is active or required."
        )
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    cleanup_sqlite_sidecars(dest)
    dest_conn = sqlite3.connect(str(dest))
    try:
        conn.backup(dest_conn)
        uv_row = dest_conn.execute("PRAGMA user_version;").fetchone()
        actual_uv = int(uv_row[0]) if uv_row is not None else 0
    finally:
        dest_conn.close()
    chmod_strict(dest, 0o600)
    cleanup_sqlite_sidecars(dest)
    return {
        "integrity": "ok",
        "user_version": actual_uv,
        "size_bytes": dest.stat().st_size if dest.is_file() else 0,
        "encrypted": False,
    }
