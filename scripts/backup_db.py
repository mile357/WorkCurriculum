#!/usr/bin/env python3
"""Create a verified, separate-key encrypted WorkCurriculum backup archive.

Usage:
  python3 scripts/backup_db.py --output-dir /backups --prune
  python3 scripts/backup_db.py --db data/workcurriculum.db --key-file /run/secrets/wc_db_key \
      --backup-key-file /run/secrets/wc_backup_key --output /backups/manual.zip
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine import backups, crypto, db  # noqa: E402
from lc_engine.errors import AppError  # noqa: E402


def run_backup_cli(
    *,
    db_path: Optional[Path] = None,
    key_file: Optional[Path] = None,
    backup_key_file: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    output_file: Optional[Path] = None,
    packs_dir: Optional[Path] = None,
    prune: bool = False,
    retention_days: int = 30,
    min_keep: int = 7,
) -> Dict[str, Any]:
    """Run a verified backup archive creation (and optional retention pruning)."""
    crypto.refuse_env_keys()
    if output_dir is not None and output_file is not None:
        raise ValueError("Specify either --output-dir or --output, not both.")
    if output_dir is None and output_file is None:
        env_dir = os.environ.get("WC_BACKUP_DIR", "").strip()
        if env_dir:
            output_dir = Path(env_dir)
        else:
            raise ValueError("Specify --output-dir, --output, or set WC_BACKUP_DIR.")
    if prune and output_dir is None:
        raise ValueError("--prune requires --output-dir.")

    target_db = Path(db_path) if db_path is not None else db.get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Database file does not exist: {target_db}")

    conn = db.get_connection(target_db, key_file=key_file)
    try:
        if output_dir is not None:
            if prune:
                return backups.run_scheduled_backup(
                    conn,
                    output_dir,
                    packs_dir=packs_dir,
                    backup_key_file=backup_key_file,
                    retention_days=retention_days,
                    min_keep=min_keep,
                )
            output_dir.mkdir(parents=True, exist_ok=True)
            crypto.chmod_strict(output_dir, 0o700)
            from datetime import datetime, timezone

            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            dest = backups._unique_backup_path(output_dir, f"{backups.BACKUP_PREFIX}{stamp}.zip")
            _, final_name, manifest = backups.create_backup_archive(
                conn,
                packs_dir=packs_dir,
                backup_key_file=backup_key_file,
                output_path=dest,
            )
            return {
                "path": str(dest),
                "filename": final_name,
                "size_bytes": dest.stat().st_size if dest.is_file() else 0,
                "manifest": manifest,
                "pruned_count": 0,
                "pruned": [],
            }

        assert output_file is not None
        _, final_name, manifest = backups.create_backup_archive(
            conn,
            packs_dir=packs_dir,
            backup_key_file=backup_key_file,
            output_path=output_file,
        )
        return {
            "path": str(output_file),
            "filename": final_name,
            "size_bytes": output_file.stat().st_size if output_file.is_file() else 0,
            "manifest": manifest,
            "pruned_count": 0,
            "pruned": [],
        }
    finally:
        conn.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a verified, separate-key encrypted WorkCurriculum backup archive."
    )
    parser.add_argument(
        "--db",
        default=None,
        help=f"Path to database file (default: WC_DB_PATH or {db.DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--key-file",
        "--db-key-file",
        dest="key_file",
        default=None,
        help="Path to primary DB 256-bit key file (default: WC_DB_KEY_FILE).",
    )
    parser.add_argument(
        "--backup-key-file",
        default=None,
        help="Path to separate backup 256-bit key file (default: WC_BACKUP_KEY_FILE).",
    )
    parser.add_argument(
        "--output-dir",
        "--backup-dir",
        dest="output_dir",
        default=None,
        help="Directory to write timestamped backup .zip (default: WC_BACKUP_DIR).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Explicit destination .zip path (mutually exclusive with --output-dir).",
    )
    parser.add_argument(
        "--packs-dir",
        default=None,
        help="Writable packs directory containing optional local-custom/ pack.",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Prune old workcurriculum-backup-*.zip files in --output-dir after backup.",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=30,
        help="Days to retain backups when --prune is set (default: 30).",
    )
    parser.add_argument(
        "--min-keep",
        type=int,
        default=7,
        help="Minimum number of newest backups always retained when --prune is set (default: 7).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary on stdout.",
    )
    args = parser.parse_args(argv)

    try:
        result = run_backup_cli(
            db_path=Path(args.db) if args.db else None,
            key_file=Path(args.key_file) if args.key_file else None,
            backup_key_file=Path(args.backup_key_file) if args.backup_key_file else None,
            output_dir=Path(args.output_dir) if args.output_dir else None,
            output_file=Path(args.output) if args.output else None,
            packs_dir=Path(args.packs_dir) if args.packs_dir else None,
            prune=bool(args.prune),
            retention_days=int(args.retention_days),
            min_keep=int(args.min_keep),
        )
    except (AppError, RuntimeError, ValueError, OSError, *crypto.DB_ERRORS) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        enc_label = "encrypted" if result["manifest"]["encrypted"] else "plaintext"
        print(
            f"Backup created ({enc_label}, v{result['manifest']['schema_version']}): "
            f"{result['path']} ({result['size_bytes']} bytes, pruned={result['pruned_count']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
