#!/usr/bin/env python3
"""Generate 256-bit key files, rotate SQLCipher DB keys, or encrypt a plaintext SQLite DB.

Usage:
  # 1. Generate a new 256-bit hex key file (0600)
  python3 scripts/rekey.py --generate-key /path/to/wc_db_key

  # 2. Rotate an encrypted DB from old key to new key (atomic, offline)
  python3 scripts/rekey.py --db data/workcurriculum.db \
      --old-key-file /secrets/old_key --new-key-file /secrets/new_key

  # 3. One-time migration from plaintext SQLite to SQLCipher AES-256
  python3 scripts/rekey.py --db data/workcurriculum.db \
      --encrypt-plaintext --new-key-file /secrets/wc_db_key
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine import crypto  # noqa: E402


def rotate_db_key(
    *,
    db_path: Path,
    old_key_file: Path,
    new_key_file: Path,
) -> Dict[str, Any]:
    """Rotate an encrypted SQLCipher database to a distinct 256-bit key atomically."""
    crypto.refuse_env_keys()
    target = Path(db_path)
    if not target.is_file():
        raise FileNotFoundError(f"Database file does not exist: {target}")
    if crypto.is_plaintext_sqlite_file(target):
        raise RuntimeError(
            f"Database {target} is plaintext SQLite; use --encrypt-plaintext instead of key rotation."
        )

    old_hex = crypto.load_raw_key_hex(old_key_file, db_path=target, label="old DB key")
    new_hex = crypto.load_raw_key_hex(new_key_file, db_path=target, label="new DB key")
    crypto.ensure_keys_distinct(old_hex, new_hex, label_a="old DB key", label_b="new DB key")

    staged = target.with_name(f".{target.name}.{secrets.token_hex(8)}.rekey.tmp")
    conn = crypto.open_sqlcipher_connection(target, old_hex, key_file=old_key_file, readonly=False)
    try:
        ck = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
        if ck is not None and int(ck[0]) != 0:
            raise RuntimeError(
                "Database is currently busy (active connections hold WAL locks); "
                "stop WorkCurriculum before rotating the database key."
            )
        meta = crypto.export_encrypted_db(
            conn,
            staged,
            new_hex,
            preserve_user_version=True,
            verify=True,
        )
    except BaseException:
        try:
            if staged.exists():
                staged.unlink()
        except OSError:
            pass
        crypto.cleanup_sqlite_sidecars(staged)
        raise
    finally:
        conn.close()

    # Belt-and-suspenders: confirm the old key can NO LONGER open the rotated DB.
    try:
        bad_conn = crypto.open_sqlcipher_connection(staged, old_hex, readonly=True)
        bad_conn.close()
        try:
            staged.unlink()
        except OSError:
            pass
        raise RuntimeError("Security verification failed: old key unexpectedly opened rotated DB!")
    except RuntimeError as exc:
        if "unexpectedly opened" in str(exc):
            raise

    crypto.chmod_strict(staged, 0o600)
    os.replace(str(staged), str(target))
    crypto.cleanup_sqlite_sidecars(target)
    crypto.chmod_strict(target, 0o600)

    return {
        "mode": "rotate",
        "db_path": str(target),
        "schema_version": int(meta["user_version"]),
        "size_bytes": target.stat().st_size,
        "encrypted": True,
    }


def encrypt_plaintext_db(
    *,
    db_path: Path,
    new_key_file: Path,
    keep_plaintext_backup: bool = False,
) -> Dict[str, Any]:
    """Upgrade a plaintext SQLite database to SQLCipher AES-256 encryption atomically."""
    crypto.refuse_env_keys()
    target = Path(db_path)
    if not target.is_file():
        raise FileNotFoundError(f"Database file does not exist: {target}")
    if not crypto.is_plaintext_sqlite_file(target):
        raise RuntimeError(
            f"Database {target} is not a plaintext SQLite file (it may already be encrypted)."
        )

    new_hex = crypto.load_raw_key_hex(new_key_file, db_path=target, label="new DB key")
    sc = crypto.get_sqlcipher_module()
    staged = target.with_name(f".{target.name}.{secrets.token_hex(8)}.encrypt.tmp")

    conn = sc.connect(str(target), timeout=30.0)
    try:
        conn.execute("PRAGMA temp_store = MEMORY;")
        ck = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
        if ck is not None and int(ck[0]) != 0:
            raise RuntimeError(
                "Database is currently busy (active connections hold WAL locks); "
                "stop WorkCurriculum before encrypting the database."
            )
        ic = conn.execute("PRAGMA integrity_check;").fetchall()
        if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
            raise RuntimeError(f"Source plaintext DB failed integrity_check: {[tuple(r) for r in ic[:5]]}")
        meta = crypto.export_encrypted_db(
            conn,
            staged,
            new_hex,
            preserve_user_version=True,
            verify=True,
        )
    except BaseException:
        try:
            if staged.exists():
                staged.unlink()
        except OSError:
            pass
        crypto.cleanup_sqlite_sidecars(staged)
        raise
    finally:
        conn.close()

    plaintext_backup_path: Optional[Path] = None
    if keep_plaintext_backup:
        plaintext_backup_path = target.with_name(f"{target.name}.plaintext.bak")
        counter = 1
        while plaintext_backup_path.exists():
            plaintext_backup_path = target.with_name(f"{target.name}.plaintext-{counter}.bak")
            counter += 1
        fd = os.open(str(plaintext_backup_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as dst_fh, target.open("rb") as src_fh:
                shutil.copyfileobj(src_fh, dst_fh, length=1024 * 1024)
        except BaseException:
            try:
                plaintext_backup_path.unlink()
            except OSError:
                pass
            raise
        crypto.chmod_strict(plaintext_backup_path, 0o600)

    crypto.chmod_strict(staged, 0o600)
    os.replace(str(staged), str(target))
    crypto.cleanup_sqlite_sidecars(target)
    crypto.chmod_strict(target, 0o600)

    return {
        "mode": "encrypt_plaintext",
        "db_path": str(target),
        "schema_version": int(meta["user_version"]),
        "size_bytes": target.stat().st_size,
        "encrypted": True,
        "plaintext_backup": str(plaintext_backup_path) if plaintext_backup_path else None,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate 256-bit key files, rotate SQLCipher DB keys, or encrypt a plaintext SQLite DB."
    )
    parser.add_argument(
        "--generate-key",
        nargs="?",
        const=True,
        default=None,
        help="Generate a new 256-bit raw hex key file (0600); pass path directly or via --out.",
    )
    parser.add_argument(
        "--out",
        "--output",
        dest="out_path",
        default=None,
        help="Destination path when used with --generate-key.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow overwriting an existing file when used with --generate-key.",
    )
    parser.add_argument("--db", default=None, help="Path to SQLite / SQLCipher database file.")
    parser.add_argument(
        "--old-key-file",
        default=None,
        help="Path to current 256-bit DB key file (for key rotation).",
    )
    parser.add_argument(
        "--new-key-file",
        default=None,
        help="Path to new 256-bit DB key file (for rotation or --encrypt-plaintext).",
    )
    parser.add_argument(
        "--encrypt-plaintext",
        action="store_true",
        help="Encrypt an existing plaintext SQLite database under --new-key-file.",
    )
    parser.add_argument(
        "--keep-plaintext-backup",
        action="store_true",
        help="When using --encrypt-plaintext, save a 0600 copy of the original plaintext file.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output on stdout.")
    args = parser.parse_args(argv)

    try:
        if args.generate_key:
            key_dest = args.out_path if args.generate_key is True else args.generate_key
            if not key_dest:
                raise ValueError("--generate-key requires a path (e.g. --generate-key <path> or --generate-key --out <path>).")
            key_path = crypto.generate_raw_key_file(Path(key_dest), force=bool(args.force))
            result: Dict[str, Any] = {"mode": "generate_key", "key_file": str(key_path)}
        elif args.encrypt_plaintext:
            if not args.db or not args.new_key_file:
                raise ValueError("--encrypt-plaintext requires --db and --new-key-file.")
            if args.old_key_file:
                raise ValueError("--old-key-file cannot be combined with --encrypt-plaintext.")
            result = encrypt_plaintext_db(
                db_path=Path(args.db),
                new_key_file=Path(args.new_key_file),
                keep_plaintext_backup=bool(args.keep_plaintext_backup),
            )
        else:
            if not args.db or not args.old_key_file or not args.new_key_file:
                raise ValueError(
                    "Specify --generate-key <path>, OR --db with --encrypt-plaintext --new-key-file, "
                    "OR --db with --old-key-file and --new-key-file."
                )
            result = rotate_db_key(
                db_path=Path(args.db),
                old_key_file=Path(args.old_key_file),
                new_key_file=Path(args.new_key_file),
            )
    except (RuntimeError, ValueError, OSError, *crypto.DB_ERRORS) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result["mode"] == "generate_key":
            print(f"Generated 256-bit key file (0600): {result['key_file']}")
        elif result["mode"] == "encrypt_plaintext":
            print(
                f"Encrypted plaintext database (v{result['schema_version']}): "
                f"{result['db_path']} ({result['size_bytes']} bytes)"
            )
        else:
            print(
                f"Rotated database key (v{result['schema_version']}): "
                f"{result['db_path']} ({result['size_bytes']} bytes)"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
