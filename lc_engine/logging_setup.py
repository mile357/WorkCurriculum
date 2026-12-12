"""Structured JSON-line logging for WorkCurriculum (stdlib `logging` only).

Access lines carry exactly: `ts`, `method`, `route` (the route *template*, e.g.
`/api/admin/users/{user_id}`), `status`, `ms`, `user_id`, and `req_id`.

Privacy invariants (docs/CONTRACTS.md §1 Logging):
- NEVER log raw request lines, query strings, request bodies, cookies, display names,
  or mastery levels.
- Unhandled exceptions log only the exception class plus a code-location stack
  (file:line:function). Exception *messages* and frame locals are never written,
  because they can echo user-supplied data.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ACCESS_LOGGER_NAME = "workcurriculum.access"
APP_LOGGER_NAME = "workcurriculum.app"

# Only these keys may ever appear on an access line.
ACCESS_FIELDS = ("ts", "method", "route", "status", "ms", "user_id", "req_id")

_ROOT_DIR = Path(__file__).resolve().parent.parent


def _utc_ts() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


class _JsonLineFormatter(logging.Formatter):
    """Emit the record's pre-built dict payload as one compact JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload = getattr(record, "wc_payload", None)
        if not isinstance(payload, dict):
            payload = {"ts": _utc_ts(), "event": "log", "level": record.levelname.lower()}
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _build_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not getattr(logger, "_wc_configured", False):
        handler = logging.StreamHandler(stream=sys.stderr)
        handler.setFormatter(_JsonLineFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger._wc_configured = True  # type: ignore[attr-defined]
    return logger


def get_access_logger() -> logging.Logger:
    return _build_logger(ACCESS_LOGGER_NAME)


def get_app_logger() -> logging.Logger:
    return _build_logger(APP_LOGGER_NAME)


def new_request_id() -> str:
    """Return a short random correlation id (never derived from user data)."""
    return secrets.token_hex(8)


def build_access_record(
    method: str,
    route: str,
    status: int,
    ms: float,
    user_id: Optional[int] = None,
    req_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the redacted access-log dict (exposed separately for tests)."""
    clean_route = str(route or "unmatched")
    # Defense in depth: a route template must never carry a query string or fragment.
    clean_route = clean_route.split("?", 1)[0].split("#", 1)[0]
    return {
        "ts": _utc_ts(),
        "method": str(method or "").upper()[:10],
        "route": clean_route,
        "status": int(status or 0),
        "ms": round(float(ms or 0.0), 1),
        "user_id": int(user_id) if isinstance(user_id, int) and not isinstance(user_id, bool) else None,
        "req_id": str(req_id) if req_id else None,
    }


def log_access(
    method: str,
    route: str,
    status: int,
    ms: float,
    user_id: Optional[int] = None,
    req_id: Optional[str] = None,
) -> Dict[str, Any]:
    record = build_access_record(method, route, status, ms, user_id=user_id, req_id=req_id)
    if _env_flag("WC_ACCESS_LOG", True):
        get_access_logger().info("access", extra={"wc_payload": record})
    return record


def _safe_stack(exc: BaseException, limit: int = 12) -> list:
    frames = traceback.extract_tb(exc.__traceback__)[-limit:]
    out = []
    for fr in frames:
        try:
            rel = str(Path(fr.filename).resolve().relative_to(_ROOT_DIR))
        except (ValueError, OSError):
            rel = Path(fr.filename).name
        out.append(f"{rel}:{fr.lineno}:{fr.name}")
    return out


def build_exception_record(
    exc: BaseException,
    method: Optional[str] = None,
    route: Optional[str] = None,
    req_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Exception class + code locations only; never the message, locals, or request data."""
    return {
        "ts": _utc_ts(),
        "event": "unhandled_exception",
        "level": "error",
        "exc_class": type(exc).__name__,
        "method": str(method or "").upper()[:10] or None,
        "route": (str(route).split("?", 1)[0] if route else None),
        "req_id": req_id,
        "stack": _safe_stack(exc),
    }


def log_exception(
    exc: BaseException,
    method: Optional[str] = None,
    route: Optional[str] = None,
    req_id: Optional[str] = None,
) -> Dict[str, Any]:
    record = build_exception_record(exc, method=method, route=route, req_id=req_id)
    get_app_logger().error("unhandled_exception", extra={"wc_payload": record})
    return record


def log_event(event: str, level: str = "info", **fields: Any) -> Dict[str, Any]:
    """Log an operational event (startup, shutdown, overload). Callers pass only safe fields."""
    record: Dict[str, Any] = {"ts": _utc_ts(), "event": str(event), "level": level}
    record.update(fields)
    logger = get_app_logger()
    logger.log(logging.ERROR if level == "error" else (logging.WARNING if level == "warning" else logging.INFO),
               str(event), extra={"wc_payload": record})
    return record
