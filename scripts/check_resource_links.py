#!/usr/bin/env python3
"""Check external https:// resource links across all WorkCurriculum packs.

Run manually (or in CI) after adding or editing skill resources to catch link rot:
    python3 scripts/check_resource_links.py
    python3 scripts/check_resource_links.py --domain cooking-nutrition --fail-on-broken
"""

from __future__ import annotations

import argparse
import concurrent.futures
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine.packs import get_packs_dir, load_catalog

USER_AGENT = "WorkCurriculum-ResourceLinkChecker/1.0 (+https://github.com/mile357/WorkCurriculum)"


def _check_one_url(url: str, timeout: float) -> Tuple[str, int, str]:
    """Return (status_kind, http_code_or_0, detail) for a single https:// URL."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = getattr(resp, "status", 200) or 200
                return ("ok", int(code), f"HTTP {code}")
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            # Many sites reject HEAD with 403/405/406/501; fall back to GET before flagging.
            if method == "HEAD" and code in (400, 403, 405, 406, 500, 501):
                continue
            if code in (403, 429):
                return ("warn", code, f"HTTP {code} (bot/rate-limit protection — verify manually)")
            return ("broken", code, f"HTTP {code} {exc.reason}")
        except urllib.error.URLError as exc:
            return ("broken", 0, f"Network error: {exc.reason}")
        except Exception as exc:
            return ("broken", 0, f"Error: {exc}")
    return ("broken", 0, "Request failed")


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify external https:// resource URLs across WorkCurriculum packs."
    )
    parser.add_argument(
        "--packs-dir",
        type=Path,
        default=None,
        help="Optional packs directory (defaults to WC_PACKS_LOCAL_DIR or ./packs).",
    )
    parser.add_argument(
        "--domain",
        type=str,
        default=None,
        help="Optional domain_id filter (e.g. cooking-nutrition).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="Per-request timeout in seconds (default: 10).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Concurrent worker threads (default: 8).",
    )
    parser.add_argument(
        "--fail-on-broken",
        action="store_true",
        help="Exit with code 1 if any broken (404/5xx/unreachable) links are detected.",
    )
    args = parser.parse_args(argv)

    packs_dir = get_packs_dir(args.packs_dir)
    catalog = load_catalog(None, packs_dir=packs_dir, include_disabled=True)

    url_refs: Dict[str, List[Tuple[str, str]]] = {}
    for sid, sk in catalog["skills"].items():
        if args.domain and sk.get("domain_id") != args.domain:
            continue
        for res in sk.get("resources") or []:
            if not isinstance(res, dict):
                continue
            raw_url = str(res.get("url") or "").strip()
            if not raw_url:
                continue
            url_refs.setdefault(raw_url, []).append((sid, str(res.get("title") or sid)))

    if not url_refs:
        print("No resource URLs found to check.")
        return 0

    print(f"Checking {len(url_refs)} unique resource URL(s) across {packs_dir}...")
    results: Dict[str, Tuple[str, int, str]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(_check_one_url, u, args.timeout): u for u in sorted(url_refs)}
        for fut in concurrent.futures.as_completed(futs):
            u = futs[fut]
            results[u] = fut.result()

    ok_urls = [u for u, r in results.items() if r[0] == "ok"]
    warn_urls = [u for u, r in results.items() if r[0] == "warn"]
    broken_urls = [u for u, r in results.items() if r[0] == "broken"]

    print(
        f"\nSummary: {len(ok_urls)} OK, {len(warn_urls)} Warnings (403/429), {len(broken_urls)} Broken"
    )

    if warn_urls:
        print("\nWarnings (manual spot-check recommended):")
        for u in sorted(warn_urls):
            _, _, detail = results[u]
            skills_txt = ", ".join(sorted({sid for sid, _ in url_refs[u]}))
            print(f"  [WARN] {detail} :: {u} ({skills_txt})")

    if broken_urls:
        print("\nBroken links:")
        for u in sorted(broken_urls):
            _, _, detail = results[u]
            skills_txt = ", ".join(sorted({sid for sid, _ in url_refs[u]}))
            print(f"  [FAIL] {detail} :: {u} ({skills_txt})")

    if args.fail_on_broken and broken_urls:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
