#!/usr/bin/env python3
"""Restore a WorkCurriculum backup (.zip or .db) and re-encrypt under a target DB key.

Zero plaintext staging is used when restoring encrypted backups: the backup DB is opened
under the backup key and exported directly via `sqlcipher_export` under the target DB key
(preserving `PRAGMA user_version`), verified with `PRAGMA integrity_check` and `init_db`,
and atomically swapped into place.

Usage:
  python3 scripts/restore_backup.py \
      --backup /backups/workcurriculum-backup-20261212-030000.zip \
      --backup-key-file /run/secrets/wc_backup_key \
      --target-db /app/data/workcurriculum.db \
      --target-key-file /run/secrets/wc_db_key \
      --packs-local-dir /app/packs-local \
      --force
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import posixpath
import secrets
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine import backups, crypto, db, migrations  # noqa: E402

MAX_MANIFEST_BYTES = 1 * 1024 * 1024


def _verify_or_migrate_staged_db(conn: Any) -> int:
    """Ensure staged restored DB is initialized/migrated without writing stray .bak snapshots."""
    users_existed = (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
        ).fetchone()
        is not None
    )
    if users_existed:
        migrations.run_migrations(conn, db_path=None, users_existed=True)
    else:
        db.init_db(conn)
    return int(conn.execute("PRAGMA user_version;").fetchone()[0])


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _extract_member_to_file(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(dest), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out_fh, zf.open(info, "r") as in_fh:
        shutil.copyfileobj(in_fh, out_fh, length=65536)
    crypto.chmod_strict(dest, 0o600)


def _restore_local_custom_packs(
    zf: zipfile.ZipFile,
    safe_infos: List[zipfile.ZipInfo],
    packs_local_dir: Path,
) -> int:
    prefix = "packs/local-custom/"
    pack_infos = [
        info
        for info in safe_infos
        if not info.is_dir() and posixpath.normpath(info.filename).startswith(prefix)
    ]
    if not pack_infos:
        return 0

    packs_local_dir.mkdir(parents=True, exist_ok=True)
    dest_root = packs_local_dir / "local-custom"
    if dest_root.is_symlink():
        raise RuntimeError(f"Refusing to restore packs into symlink directory: {dest_root}")
    dest_root.mkdir(parents=True, exist_ok=True)
    dest_root_resolved = dest_root.resolve()

    total_bytes = 0
    restored = 0
    for info in pack_infos:
        norm = posixpath.normpath(info.filename)
        rel_posix = norm[len(prefix) :]
        if not rel_posix or rel_posix.startswith("/") or ".." in rel_posix.split("/"):
            raise RuntimeError(f"Unsafe local-custom pack path in archive: {info.filename!r}")
        if info.file_size > backups.MAX_LOCAL_CUSTOM_FILE_BYTES:
            raise RuntimeError(f"Pack file exceeds size limit: {info.filename!r}")

        target_file = dest_root / Path(*rel_posix.split("/"))
        target_file.parent.mkdir(parents=True, exist_ok=True)
        resolved_parent = target_file.parent.resolve()
        try:
            resolved_parent.relative_to(dest_root_resolved)
        except ValueError as exc:
            raise RuntimeError(f"Pack path escaped destination root: {info.filename!r}") from exc
        if target_file.is_symlink():
            raise RuntimeError(f"Refusing to overwrite symlink in local-custom: {target_file}")

        staged = target_file.with_name(f".{target_file.name}.{secrets.token_hex(6)}.tmp")
        try:
            with zf.open(info, "r") as in_fh:
                data = in_fh.read(backups.MAX_LOCAL_CUSTOM_FILE_BYTES + 1)
            if len(data) > backups.MAX_LOCAL_CUSTOM_FILE_BYTES:
                raise RuntimeError(f"Pack file exceeded size limit on read: {info.filename!r}")
            total_bytes += len(data)
            if total_bytes > backups.MAX_LOCAL_CUSTOM_TOTAL_BYTES:
                raise RuntimeError("Total local-custom pack size exceeds restore safety limit.")
            with staged.open("wb") as out_fh:
                out_fh.write(data)
            os.replace(str(staged), str(target_file))
        except BaseException:
            try:
                staged.unlink()
            except OSError:
                pass
            raise
        restored += 1
    return restored


def _checkpoint_and_finalize(conn: Any, db_path: Path) -> None:
    """Flush all WAL pages into the main DB file before atomic swap."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    conn.execute("PRAGMA journal_mode = DELETE;")
    conn.close()
    crypto.cleanup_sqlite_sidecars(db_path)


def restore_backup(
    *,
    backup_path: Path,
    target_db: Path,
    backup_key_file: Optional[Path] = None,
    target_key_file: Optional[Path] = None,
    packs_local_dir: Optional[Path] = None,
    force: bool = False,
    allow_plaintext_source: bool = False,
    allow_plaintext_target: bool = False,
) -> Dict[str, Any]:
    """Verify and restore a backup archive (or raw DB) onto `target_db`."""
    crypto.refuse_env_keys()
    if crypto.is_encryption_required() and (allow_plaintext_source or allow_plaintext_target):
        raise RuntimeError(
            "Plaintext restore flags (--allow-plaintext-source / --allow-plaintext-target) "
            "are forbidden when WC_REQUIRE_ENCRYPTION is enabled."
        )

    src_path = Path(backup_path)
    dst_path = Path(target_db)
    if not src_path.is_file():
        raise FileNotFoundError(f"Backup file does not exist: {src_path}")
    if dst_path.exists() and not force:
        raise FileExistsError(
            f"Target database already exists: {dst_path} (pass --force to overwrite)."
        )

    backup_key_hex: Optional[str] = None
    if not allow_plaintext_source:
        resolved_bk = crypto.resolve_backup_key_file(backup_key_file)
        if resolved_bk is None:
            raise RuntimeError(
                "Backup key file is required to restore an encrypted backup "
                "(pass --backup-key-file or set WC_BACKUP_KEY_FILE)."
            )
        backup_key_hex = crypto.load_raw_key_hex(
            resolved_bk, db_path=dst_path, label="backup key"
        )

    target_key_hex: Optional[str] = None
    resolved_tk: Optional[Path] = None
    if not allow_plaintext_target:
        resolved_tk = (
            Path(target_key_file)
            if target_key_file is not None
            else (crypto.resolve_db_key_file() or crypto.DEFAULT_DB_KEY_FILE)
        )
        target_key_hex = crypto.load_raw_key_hex(
            resolved_tk, db_path=dst_path, label="target DB key"
        )

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    # Stage inside target DB parent directory rather than small /tmp tmpfs mounts.
    tmp_dir = Path(tempfile.mkdtemp(prefix=".wc_restore_", dir=str(dst_path.parent)))
    crypto.chmod_strict(tmp_dir, 0o700)
    staged_target = dst_path.with_name(f".{dst_path.name}.{secrets.token_hex(8)}.restore.tmp")

    manifest: Optional[Dict[str, Any]] = None
    restored_pack_files = 0
    skipped_pack_files = 0

    try:
        is_zip = src_path.suffix.lower() == ".zip" or zipfile.is_zipfile(src_path)
        zf: Optional[zipfile.ZipFile] = None
        safe_infos: List[zipfile.ZipInfo] = []

        try:
            if is_zip:
                zf = zipfile.ZipFile(src_path, "r")
                safe_infos = backups.validate_backup_zip_members(zf)
                by_name = {posixpath.normpath(info.filename): info for info in safe_infos}
                if backups.BACKUP_DB_ARCNAME not in by_name:
                    raise RuntimeError(
                        f"Backup archive is missing required {backups.BACKUP_DB_ARCNAME}."
                    )
                source_db_path = tmp_dir / backups.BACKUP_DB_ARCNAME
                _extract_member_to_file(zf, by_name[backups.BACKUP_DB_ARCNAME], source_db_path)

                if backups.BACKUP_MANIFEST_ARCNAME in by_name:
                    with zf.open(by_name[backups.BACKUP_MANIFEST_ARCNAME], "r") as mfh:
                        raw_manifest = mfh.read(MAX_MANIFEST_BYTES + 1)
                    if len(raw_manifest) > MAX_MANIFEST_BYTES:
                        raise RuntimeError("Backup manifest exceeds maximum allowed size.")
                    parsed_manifest = json.loads(raw_manifest.decode("utf-8"))
                    if not isinstance(parsed_manifest, dict):
                        raise RuntimeError("Backup manifest JSON must be an object.")
                    manifest = parsed_manifest
                    expected_sha = manifest.get("db_sha256")
                    if expected_sha:
                        actual_sha = _sha256_file(source_db_path)
                        if not hmac.compare_digest(str(expected_sha).lower(), actual_sha.lower()):
                            raise RuntimeError(
                                "Backup SHA-256 checksum mismatch; archive may be corrupted or tampered."
                            )
                    if manifest.get("encrypted") is False and not allow_plaintext_source:
                        raise RuntimeError(
                            "Backup manifest marks this archive as plaintext, "
                            "but --allow-plaintext-source was not specified."
                        )
            else:
                source_db_path = src_path

            source_is_plaintext = crypto.is_plaintext_sqlite_file(source_db_path)
            if source_is_plaintext and not allow_plaintext_source:
                raise RuntimeError(
                    "Backup database is plaintext SQLite, but --allow-plaintext-source was not specified."
                )
            if not source_is_plaintext and allow_plaintext_source and backup_key_hex is None:
                raise RuntimeError(
                    "Backup database is encrypted, but --allow-plaintext-source was specified without a backup key."
                )

            if not allow_plaintext_target:
                assert target_key_hex is not None
                sc = crypto.get_sqlcipher_module()
                if source_is_plaintext:
                    src_conn = sc.connect(str(source_db_path), timeout=30.0)
                    src_conn.execute("PRAGMA temp_store = MEMORY;")
                else:
                    assert backup_key_hex is not None
                    # PRAGMA query_only=ON would also block writes to the attached wc_export DB,
                    # so open without query_only and without switching the source to WAL.
                    src_conn = crypto.open_sqlcipher_connection(
                        source_db_path, backup_key_hex, readonly=False, set_wal=False
                    )
                try:
                    ic = src_conn.execute("PRAGMA integrity_check;").fetchall()
                    if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
                        raise RuntimeError(f"Backup DB failed integrity_check: {[tuple(r) for r in ic[:5]]}")
                    export_meta = crypto.export_encrypted_db(
                        src_conn,
                        staged_target,
                        target_key_hex,
                        preserve_user_version=True,
                        verify=True,
                    )
                finally:
                    src_conn.close()

                # Verify schema / migration compatibility on the staged encrypted target before swap.
                verify_conn = crypto.open_sqlcipher_connection(
                    staged_target, target_key_hex, key_file=resolved_tk, readonly=False
                )
                try:
                    final_uv = _verify_or_migrate_staged_db(verify_conn)
                finally:
                    _checkpoint_and_finalize(verify_conn, staged_target)

                final_meta = crypto.verify_encrypted_db(
                    staged_target, target_key_hex, expected_user_version=final_uv
                )
            else:
                # Explicit plaintext target (dev-only; blocked whenever WC_REQUIRE_ENCRYPTION=1).
                if source_is_plaintext:
                    src_conn = sqlite3.connect(str(source_db_path), timeout=30.0)
                    try:
                        ic = src_conn.execute("PRAGMA integrity_check;").fetchall()
                        if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
                            raise RuntimeError(f"Backup DB failed integrity_check: {[tuple(r) for r in ic[:5]]}")
                        dst_conn = sqlite3.connect(str(staged_target), timeout=30.0)
                        try:
                            src_conn.backup(dst_conn)
                        finally:
                            dst_conn.close()
                    finally:
                        src_conn.close()
                else:
                    assert backup_key_hex is not None
                    src_conn = crypto.open_sqlcipher_connection(
                        source_db_path, backup_key_hex, readonly=False, set_wal=False
                    )
                    try:
                        ic = src_conn.execute("PRAGMA integrity_check;").fetchall()
                        if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
                            raise RuntimeError(f"Backup DB failed integrity_check: {[tuple(r) for r in ic[:5]]}")
                        source_uv = int(src_conn.execute("PRAGMA user_version;").fetchone()[0])
                        fd = os.open(str(staged_target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                        os.close(fd)
                        attached = False
                        try:
                            src_conn.execute("ATTACH DATABASE ? AS wc_plain KEY '';", (str(staged_target),))
                            attached = True
                            src_conn.execute("SELECT sqlcipher_export('wc_plain');")
                            src_conn.execute(f"PRAGMA wc_plain.user_version = {source_uv};")
                        finally:
                            if attached:
                                src_conn.execute("DETACH DATABASE wc_plain;")
                    finally:
                        src_conn.close()

                verify_conn = sqlite3.connect(str(staged_target), timeout=30.0)
                verify_conn.row_factory = sqlite3.Row
                try:
                    verify_conn.execute("PRAGMA foreign_keys = ON;")
                    final_uv = _verify_or_migrate_staged_db(verify_conn)
                    ic = verify_conn.execute("PRAGMA integrity_check;").fetchall()
                    if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
                        raise RuntimeError("Restored plaintext DB failed integrity_check.")
                finally:
                    _checkpoint_and_finalize(verify_conn, staged_target)

                final_meta = {
                    "integrity": "ok",
                    "user_version": final_uv,
                    "size_bytes": staged_target.stat().st_size,
                    "encrypted": False,
                }

            # Atomic swap + remove stale WAL/SHM sidecars from any previous DB at dst_path.
            crypto.chmod_strict(staged_target, 0o600)
            os.replace(str(staged_target), str(dst_path))
            crypto.cleanup_sqlite_sidecars(dst_path)
            crypto.chmod_strict(dst_path, 0o600)

            if zf is not None:
                pack_prefix = "packs/local-custom/"
                pack_member_count = sum(
                    1
                    for info in safe_infos
                    if not info.is_dir() and posixpath.normpath(info.filename).startswith(pack_prefix)
                )
                if packs_local_dir is not None:
                    restored_pack_files = _restore_local_custom_packs(
                        zf, safe_infos, Path(packs_local_dir)
                    )
                elif pack_member_count > 0:
                    skipped_pack_files = pack_member_count
        finally:
            if zf is not None:
                zf.close()

        return {
            "target_db": str(dst_path),
            "encrypted": bool(final_meta["encrypted"]),
            "schema_version": int(final_meta["user_version"]),
            "size_bytes": int(final_meta["size_bytes"]),
            "manifest_verified": manifest is not None,
            "packs_files_restored": restored_pack_files,
            "packs_files_skipped": skipped_pack_files,
        }
    except BaseException:
        try:
            if staged_target.exists():
                staged_target.unlink()
        except OSError:
            pass
        crypto.cleanup_sqlite_sidecars(staged_target)
        raise
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Restore a WorkCurriculum backup (.zip or .db) with zero-plaintext re-encryption."
    )
    parser.add_argument("--backup", required=True, help="Path to backup .zip archive or .db file.")
    parser.add_argument(
        "--backup-key-file",
        default=None,
        help="Path to backup 256-bit key file (default: WC_BACKUP_KEY_FILE).",
    )
    parser.add_argument(
        "--target-db",
        "--dest-db",
        dest="target_db",
        required=True,
        help="Destination database file path.",
    )
    parser.add_argument(
        "--target-key-file",
        "--db-key-file",
        dest="target_key_file",
        default=None,
        help="Path to target DB 256-bit key file (default: WC_DB_KEY_FILE).",
    )
    parser.add_argument(
        "--packs-local-dir",
        default=None,
        help="Optional writable packs directory to restore packs/local-custom/ into.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Required to overwrite an existing --target-db file.",
    )
    parser.add_argument(
        "--allow-plaintext-source",
        action="store_true",
        help="Dev only: allow restoring from an unencrypted SQLite backup (blocked if WC_REQUIRE_ENCRYPTION=1).",
    )
    parser.add_argument(
        "--allow-plaintext-target",
        action="store_true",
        help="Dev only: write an unencrypted target DB (blocked if WC_REQUIRE_ENCRYPTION=1).",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output on stdout.")
    args = parser.parse_args(argv)

    try:
        result = restore_backup(
            backup_path=Path(args.backup),
            target_db=Path(args.target_db),
            backup_key_file=Path(args.backup_key_file) if args.backup_key_file else None,
            target_key_file=Path(args.target_key_file) if args.target_key_file else None,
            packs_local_dir=Path(args.packs_local_dir) if args.packs_local_dir else None,
            force=bool(args.force),
            allow_plaintext_source=bool(args.allow_plaintext_source),
            allow_plaintext_target=bool(args.allow_plaintext_target),
        )
    except (
        RuntimeError,
        ValueError,
        OSError,
        zipfile.BadZipFile,
        json.JSONDecodeError,
        *crypto.DB_ERRORS,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if result.get("packs_files_skipped"):
        print(
            f"Warning: backup archive contains {result['packs_files_skipped']} packs/local-custom/ "
            "file(s) that were not restored because --packs-local-dir was not provided.",
            file=sys.stderr,
        )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        enc_label = "encrypted" if result["encrypted"] else "plaintext"
        print(
            f"Restored {enc_label} database (v{result['schema_version']}) to {result['target_db']} "
            f"({result['size_bytes']} bytes, packs_files_restored={result['packs_files_restored']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
