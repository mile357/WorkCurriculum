# SQLCipher `sqlcipher_export`, Exception Hierarchies & Reverse-Proxy Hardening

- **Area**: Persistence / Cryptography / HTTP Security / Docker Ops
- **Key Files**: `lc_engine/crypto.py`, `lc_engine/db.py`, `lc_engine/backups.py`, `lc_engine/migrations.py`, `scripts/restore_backup.py`, `scripts/rekey.py`, `server.py`, `lc_engine/identity/throttle.py`, `Dockerfile`, `docker-compose.yml`

## Symptom / Problem
Subtle failure modes discovered during Milestone 3 (`sqlcipher3` + hardened Docker Compose + TLS reverse proxy):
1. **`sqlcipher_export()` resets `PRAGMA user_version` to `0`**: Restored or rekeyed databases boot with `user_version = 0`, causing `run_migrations()` to re-run legacy migrations against a v3 schema.
2. **`sqlcipher3.dbapi2.Error` does NOT inherit from `sqlite3.Error`**: Any `except sqlite3.IntegrityError` or `except sqlite3.OperationalError` silently fails to catch SQLCipher exceptions (turning expected `409 Conflict` duplicate-username responses into `500` crashes).
3. **`PRAGMA query_only = ON` blocks `sqlcipher_export()` writes to an `ATTACH`ed database**: Opening a backup DB with `query_only = ON` prevents `ATTACH DATABASE ... AS wc_export` + `SELECT sqlcipher_export('wc_export')` from writing into the target DB.
4. **C connection types (`sqlite3.Connection` / `sqlcipher3.Connection`) are callable (`callable(conn) == True`) and do not support `weakref`**: Using `callable()` to distinguish a connection factory from a live connection breaks, and `WeakKeyDictionary` fails.
5. **Docker Compose `secrets:` + `read_only` + `tmpfs: /tmp:64m`**: Unpinned container UIDs cannot read host `0600`/`0400` bind-mounted secrets, and staging backups/restores in `/tmp` exhausts a 64MB `tmpfs` once DBs grow.
6. **Leftmost `X-Forwarded-For` with Nginx `$proxy_add_x_forwarded_for` allows IP throttle spoofing**, and `BaseHTTPRequestHandler.send_error()` can run before `self.headers` is populated on malformed HTTP request lines.

## Root Cause / Invariant
- Always copy `PRAGMA wc_export.user_version = <source_uv>;` explicitly before `DETACH DATABASE wc_export;` and verify `user_version` + `PRAGMA integrity_check == 'ok'` on a fresh connection.
- Always import and catch `DB_ERRORS` / `DB_INTEGRITY_ERRORS` / `DB_OPERATIONAL_ERRORS` from `lc_engine.db` (never bare `sqlite3.*Error`).
- Store encryption metadata (`_wc_encrypted`, `_wc_key_file`) on a lightweight `_WCSQLCipherConnection` subclass (`factory=`), and open restore sources with `readonly=False, set_wal=False` (not `query_only=ON`).
- Pin container non-root UID/GID (`10001:10001`) in `Dockerfile`, stage backup/restore temp files inside the target volume directory (never `/tmp`), read the **rightmost** `X-Forwarded-For` entry when `TRUST_PROXY=1`, and guard `getattr(self, "headers", None)` inside `_is_https_request()` for early `send_error(400)` calls.

## Fix / Pattern to Follow
- Use `lc_engine.crypto.export_encrypted_db()` and `lc_engine.backups.create_backup_archive()` for all encrypted copies and pre-migration snapshots.
- Verify every backup/restore/rekey change against real `sqlcipher3` via `tests/test_encryption_and_backups.py` and the `.github/workflows/ci.yml` end-to-end Key A → B → C → D smoke pipeline.
