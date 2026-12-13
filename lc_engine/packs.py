"""Curriculum pack auto-discovery, canonical hashing, local overrides, and custom skills."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from lc_engine.errors import ForbiddenError, NotFoundError, ValidationError
from lc_engine.graph import (
    is_empty_unlock_rule,
    validate_experience_level,
    validate_peer_mentorable,
    validate_skill_resources,
    validate_skill_type,
    validate_work_context,
)
from lc_engine.icons import (
    is_valid_icon_name,
    normalize_icon_name,
    parse_svg_icon_file,
)

try:
    from lc_engine.db import DB_LOCK, DB_OPERATIONAL_ERRORS
except ImportError:
    DB_LOCK = threading.RLock()
    DB_OPERATIONAL_ERRORS = (sqlite3.OperationalError,)

ROOT_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_PACKS_DIR = ROOT_DIR / "packs"
# Writable packs dir precedence: WC_PACKS_LOCAL_DIR > legacy LC_PACKS_DIR > ./packs
_WRITABLE_PACKS_ENV_VARS = ("WC_PACKS_LOCAL_DIR", "LC_PACKS_DIR")
_CORE_PACKS_ENV_VAR = "WC_PACKS_CORE_DIR"
STORAGE_CORE = "core"
STORAGE_LOCAL = "local"


def _env_dir(var: str) -> Optional[Path]:
    raw = os.environ.get(var, "").strip()
    return Path(raw) if raw else None


PACKS_DIR = next(
    (p for p in (_env_dir(v) for v in _WRITABLE_PACKS_ENV_VARS) if p is not None),
    _DEFAULT_PACKS_DIR,
)

_REQUIRED_SCALE_KEYS = ("2.0", "3.0", "4.0")
_DEFAULT_SCALE_LABELS = {
    "2.0": "Foundational Knowledge",
    "3.0": "Proficient (Target)",
    "4.0": "Advanced (Complete at least one)",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_packs_dir(packs_dir: Optional[Union[str, Path]] = None) -> Path:
    """Resolve the single *writable* packs directory.

    Precedence: explicit arg > ``WC_PACKS_LOCAL_DIR`` > legacy ``LC_PACKS_DIR`` > ``./packs``.
    Custom skills, installed packs, and synced packs are only ever written here.
    """
    if packs_dir is not None:
        return Path(packs_dir)
    for var in _WRITABLE_PACKS_ENV_VARS:
        env_dir = _env_dir(var)
        if env_dir is not None:
            return env_dir
    return _DEFAULT_PACKS_DIR


def get_packs_core_dir() -> Optional[Path]:
    """Return the read-only core packs directory from ``WC_PACKS_CORE_DIR`` (or None when unset)."""
    return _env_dir(_CORE_PACKS_ENV_VAR)


def _resolved_key(path: Path) -> str:
    try:
        return str(path.resolve())
    except OSError:
        return str(path.absolute())


def _search_dirs_with_storage(
    packs_dir: Optional[Union[str, Path]] = None,
) -> list[tuple[Path, str]]:
    """Return ordered ``(dir, storage)`` pairs: core (read-only) first, then the writable dir."""
    writable = get_packs_dir(packs_dir)
    writable_key = _resolved_key(writable)
    out: list[tuple[Path, str]] = []
    core = get_packs_core_dir()
    if core is not None and (
        packs_dir is None or writable_key == _resolved_key(get_packs_dir(None))
    ):
        # A core dir that is the same as the writable dir is treated as writable/local.
        if _resolved_key(core) != writable_key:
            out.append((core, STORAGE_CORE))
    out.append((writable, STORAGE_LOCAL))
    return out


def get_pack_search_dirs(packs_dir: Optional[Union[str, Path]] = None) -> list[Path]:
    """Return the ordered pack search dirs ``[core, writable]`` (deduped by resolved path).

    The core dir (``WC_PACKS_CORE_DIR``) is included only when set AND ``packs_dir`` is None or
    resolves to the default writable dir, so explicit temp dirs (tests, validation) stay isolated.
    Core comes first so core pack/entity ids win collisions.
    """
    return [d for d, _ in _search_dirs_with_storage(packs_dir)]


def compute_content_hash(obj: Any) -> str:
    """Return canonical SHA-256 hex digest for any JSON-serializable object."""
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_skill_hash(skill_def: dict[str, Any]) -> str:
    """Return deterministic SHA-256 digest over a skill's rubric-defining fields."""
    raw_wc = skill_def.get("work_context")
    work_context = [str(item).strip() for item in raw_wc if isinstance(item, str) and item.strip()] if isinstance(raw_wc, list) else []
    is_ind = bool(skill_def.get("is_individual", False)) or str(skill_def.get("id") or "").startswith("ind-")
    peer_mentorable = False if (is_ind or skill_def.get("peer_mentorable") is False) else True
    canonical_payload = {
        "id": str(skill_def.get("id") or ""),
        "name": str(skill_def.get("name") or ""),
        "summary": str(skill_def.get("summary") or ""),
        "skill_type": str(skill_def.get("skill_type") or "capability"),
        "scale": skill_def.get("scale") if isinstance(skill_def.get("scale"), dict) else {},
        "work_context": work_context,
        "peer_mentorable": peer_mentorable,
    }
    return compute_content_hash(canonical_payload)


def _read_json_file(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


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


def _load_overrides_rows(conn: Optional[sqlite3.Connection]) -> tuple[tuple[Any, ...], ...]:
    if conn is None:
        return ()
    try:
        with DB_LOCK:
            rows = conn.execute(
                """
                SELECT entity_type, entity_id, pack_id, disabled, override_json, base_hash, updated_at
                FROM curriculum_overrides
                ORDER BY entity_type ASC, entity_id ASC
                """
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return ()
    return tuple(
        (row[0], row[1], row[2], int(bool(row[3])), row[4], row[5], row[6])
        for row in rows
    )


def _overrides_map_from_rows(
    rows: tuple[tuple[Any, ...], ...],
) -> dict[tuple[str, str], dict[str, Any]]:
    overrides: dict[tuple[str, str], dict[str, Any]] = {}
    for entity_type, entity_id, pack_id, disabled_int, raw_override, base_hash, updated_at in rows:
        disabled = bool(disabled_int)
        override_data: Optional[dict[str, Any]] = None
        if raw_override is not None and str(raw_override).strip() != "":
            try:
                parsed = json.loads(raw_override)
                if isinstance(parsed, dict) and len(parsed) > 0:
                    override_data = parsed
            except (json.JSONDecodeError, TypeError):
                override_data = None
        overrides[(entity_type, entity_id)] = {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "pack_id": pack_id,
            "disabled": disabled,
            "override_data": override_data,
            "base_hash": base_hash,
            "updated_at": updated_at,
        }
    return overrides


def _load_overrides_map(conn: Optional[sqlite3.Connection]) -> dict[tuple[str, str], dict[str, Any]]:
    return _overrides_map_from_rows(_load_overrides_rows(conn))


def _load_pack_settings_rows(conn: Optional[sqlite3.Connection]) -> tuple[tuple[str, int], ...]:
    if conn is None:
        return ()
    try:
        with DB_LOCK:
            rows = conn.execute(
                "SELECT pack_id, disabled FROM pack_settings ORDER BY pack_id ASC"
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return ()
    return tuple((str(row[0]), int(bool(row[1]))) for row in rows)


def _load_pack_settings_map(conn: Optional[sqlite3.Connection]) -> dict[str, bool]:
    return {pid: bool(dis) for pid, dis in _load_pack_settings_rows(conn)}


def normalize_pack_deps(raw_list: Any) -> list[dict[str, str]]:
    """Normalize pack.json requires/recommends entries into {id, source_repo, source_branch, source_path}."""
    if not isinstance(raw_list, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_list:
        if isinstance(item, str):
            pid = item.strip()
            if pid and pid not in seen:
                seen.add(pid)
                out.append({"id": pid, "source_repo": "", "source_branch": "main", "source_path": ""})
        elif isinstance(item, dict):
            pid = str(item.get("id") or "").strip()
            if pid and pid not in seen:
                seen.add(pid)
                out.append(
                    {
                        "id": pid,
                        "source_repo": str(item.get("source_repo") or "").strip(),
                        "source_branch": str(item.get("source_branch") or "main").strip() or "main",
                        "source_path": str(item.get("source_path") or "").strip(),
                    }
                )
    return out


def compute_pack_dependencies(
    packs: dict[str, dict[str, Any]],
    domains: dict[str, dict[str, Any]],
    skills: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Compute hard (requires/required_by) and soft (recommends/recommended_by) relationships."""
    deps: dict[str, dict[str, Any]] = {}
    for pid, pmeta in packs.items():
        reqs = normalize_pack_deps(pmeta.get("requires"))
        recs = normalize_pack_deps(pmeta.get("recommends"))
        deps[pid] = {
            "requires": reqs,
            "recommends": recs,
            "required_by": [],
            "recommended_by": [],
            "missing_requires": [],
        }

    # Implicit hard dependency: if a pack injects skills into a domain owned by another pack
    domain_owner = {did: str(d.get("pack_id") or "") for did, d in domains.items()}
    for sk in skills.values():
        spack = str(sk.get("pack_id") or "")
        if not spack or spack == "local-custom" or spack not in deps:
            continue
        owner = domain_owner.get(str(sk.get("domain_id") or ""), "")
        if owner and owner != spack and owner in deps:
            existing_ids = {r["id"] for r in deps[spack]["requires"]}
            if owner not in existing_ids:
                deps[spack]["requires"].append(
                    {"id": owner, "source_repo": "", "source_branch": "main", "source_path": ""}
                )

    for pid, info in deps.items():
        for req in info["requires"]:
            rid = req["id"]
            if rid in deps:
                if pid not in deps[rid]["required_by"]:
                    deps[rid]["required_by"].append(pid)
                if packs[rid].get("disabled") and not packs[pid].get("disabled"):
                    info["missing_requires"].append(rid)
            else:
                info["missing_requires"].append(rid)
        for rec in info["recommends"]:
            rid = rec["id"]
            if rid in deps and pid not in deps[rid]["recommended_by"]:
                deps[rid]["recommended_by"].append(pid)

    for info in deps.values():
        info["required_by"].sort()
        info["recommended_by"].sort()
        info["missing_requires"] = sorted(set(info["missing_requires"]))

    return deps


def compute_trees(
    packs: dict[str, dict[str, Any]],
    domains: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group enabled packs into independent skill trees via tree_id and dependency links."""
    enabled_pack_ids = [
        pid for pid, p in packs.items() if not p.get("disabled") and pid != "local-custom"
    ]
    if not enabled_pack_ids:
        return []

    parent: dict[str, str] = {pid: pid for pid in enabled_pack_ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        if a in parent and b in parent:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

    # 1. Union packs sharing explicit tree_id
    by_tree_id: dict[str, list[str]] = {}
    for pid in enabled_pack_ids:
        tid = str(packs[pid].get("tree_id") or "").strip()
        if tid:
            by_tree_id.setdefault(tid, []).append(pid)
    for group in by_tree_id.values():
        for other in group[1:]:
            union(group[0], other)

    # 2. Union packs linked by hard requires (never fuse distinct trees on soft recommends)
    for pid in enabled_pack_ids:
        pmeta = packs[pid]
        for dep in normalize_pack_deps(pmeta.get("requires")):
            if dep["id"] in parent:
                union(pid, dep["id"])

    components: dict[str, list[str]] = {}
    for pid in enabled_pack_ids:
        components.setdefault(find(pid), []).append(pid)

    trees: list[dict[str, Any]] = []
    for root, member_pids in components.items():
        member_pids.sort()
        explicit_tid = ""
        explicit_tname = ""
        explicit_tdesc = ""
        fallback_desc = ""
        ring_titles: dict[str, str] = {}
        ring_horizon_label = ""
        for pid in member_pids:
            pm = packs[pid]
            if not explicit_tid and str(pm.get("tree_id") or "").strip():
                explicit_tid = str(pm["tree_id"]).strip()
            if not explicit_tname and str(pm.get("tree_name") or "").strip():
                explicit_tname = str(pm["tree_name"]).strip()
            if not explicit_tdesc and str(pm.get("tree_description") or "").strip():
                explicit_tdesc = str(pm["tree_description"]).strip()
            if not fallback_desc and str(pm.get("description") or "").strip():
                fallback_desc = str(pm["description"]).strip()
            if isinstance(pm.get("ring_titles"), dict):
                for rk, rv in pm["ring_titles"].items():
                    ks = str(rk).strip()
                    vs = str(rv).strip()
                    if ks and vs and ks not in ring_titles:
                        ring_titles[ks] = vs
            if not ring_horizon_label and str(pm.get("ring_horizon_label") or "").strip():
                ring_horizon_label = str(pm["ring_horizon_label"]).strip()

        tree_id = explicit_tid or member_pids[0]
        tree_name = explicit_tname or str(packs[member_pids[0]].get("name") or tree_id)
        tree_description = explicit_tdesc or fallback_desc
        member_set = set(member_pids)
        tree_domain_ids = [
            did for did, dom in domains.items() if str(dom.get("pack_id") or "") in member_set
        ]
        if not tree_domain_ids:
            continue
        pack_scopes = sorted(
            {str(packs[pid].get("pack_scope") or "filesystem") for pid in member_pids}
        )
        has_individual_packs = any(bool(packs[pid].get("is_individual")) for pid in member_pids)
        trees.append(
            {
                "id": tree_id,
                "name": tree_name,
                "description": tree_description,
                "pack_ids": member_pids,
                "domain_ids": tree_domain_ids,
                "domain_count": len(tree_domain_ids),
                "ring_titles": ring_titles,
                "ring_horizon_label": ring_horizon_label,
                "pack_scopes": pack_scopes,
                "has_individual_packs": has_individual_packs,
            }
        )

    trees.sort(key=lambda t: (0 if t["id"] == "life-curriculum" else 1, t["name"].lower(), t["id"]))
    return trees


def _iter_pack_dirs(base_dir: Path) -> list[Path]:
    if not base_dir.is_dir():
        return []
    candidates = [
        p
        for p in base_dir.iterdir()
        if p.is_dir() and not p.name.startswith(".") and (p / "pack.json").is_file()
    ]

    def _sort_key(p: Path) -> tuple[int, str]:
        if p.name == "local-custom":
            return (2, p.name)
        return (1, p.name)

    return sorted(candidates, key=_sort_key)


def _iter_search_pack_dirs(search_dirs: list[tuple[Path, str]]) -> list[tuple[Path, str, int]]:
    """Return ``(pack_dir, storage, dir_index)`` across all search dirs, ``local-custom`` last overall."""
    regular: list[tuple[Path, str, int]] = []
    custom: list[tuple[Path, str, int]] = []
    for idx, (base_dir, storage) in enumerate(search_dirs):
        for pdir in _iter_pack_dirs(base_dir):
            (custom if pdir.name == "local-custom" else regular).append((pdir, storage, idx))
    return regular + custom


def _find_entity_disk_info(
    base_dir: Union[Path, list[Path]],
    entity_type: str,
    entity_id: str,
    pack_id: Optional[str] = None,
) -> Optional[tuple[str, str]]:
    base_dirs = list(base_dir) if isinstance(base_dir, (list, tuple)) else [base_dir]
    pack_dirs = [
        pdir for pdir, _, _ in _iter_search_pack_dirs([(Path(b), STORAGE_LOCAL) for b in base_dirs])
    ]
    if pack_id:
        pack_dirs = [p for p in pack_dirs if p.name == pack_id or _safe_pack_id(p) == pack_id] + [
            p for p in pack_dirs if p.name != pack_id and _safe_pack_id(p) != pack_id
        ]
    for pdir in pack_dirs:
        domains_root = pdir / "domains"
        if not domains_root.is_dir():
            continue
        owner_pid = _safe_pack_id(pdir)
        for ddir in sorted(domains_root.iterdir()):
            if not ddir.is_dir():
                continue
            if entity_type == "domain":
                dfile = ddir / "domain.json"
                if dfile.is_file():
                    try:
                        raw = _read_json_file(dfile)
                    except Exception:
                        continue
                    did = str(raw.get("id") or ddir.name)
                    if did == entity_id:
                        return (owner_pid, compute_content_hash(raw))
            elif entity_type == "skill":
                sdir = ddir / "skills"
                if not sdir.is_dir():
                    continue
                for sfile in sorted(sdir.glob("*.json")):
                    try:
                        raw = _read_json_file(sfile)
                    except Exception:
                        continue
                    sid = str(raw.get("id") or f"{ddir.name}.{sfile.stem}")
                    if sid == entity_id:
                        return (owner_pid, compute_content_hash(raw))
    return None


def _find_entity_disk_hash(
    base_dir: Union[Path, list[Path]],
    entity_type: str,
    entity_id: str,
    pack_id: Optional[str] = None,
) -> Optional[str]:
    info = _find_entity_disk_info(base_dir, entity_type, entity_id, pack_id=pack_id)
    return info[1] if info is not None else None


def _safe_pack_id(pack_dir: Path) -> str:
    try:
        raw = _read_json_file(pack_dir / "pack.json")
        return str(raw.get("id") or pack_dir.name)
    except Exception:
        return pack_dir.name


_RAW_CATALOG_CACHE_LOCK = threading.Lock()
_RAW_CATALOG_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], dict[str, Any]]] = {}
_SearchDirs = list[tuple[Path, str]]
_RAW_CATALOG_CACHE_MAX_DIRS = 16


def clear_catalog_cache() -> None:
    """Clear the in-memory mtime-keyed raw pack catalog cache and derived performance caches."""
    with _RAW_CATALOG_CACHE_LOCK:
        _RAW_CATALOG_CACHE.clear()
    try:
        from lc_engine import perf_cache

        perf_cache.clear_caches()
    except Exception:
        pass


def _compute_packs_fingerprint(search_dirs: _SearchDirs) -> tuple[tuple[str, int, int], ...]:
    """Return a fast os.scandir() fingerprint (rel_key, mtime_ns, size) for all pack JSON/SVG files."""
    regular: list[tuple[str, str, int]] = []
    custom: list[tuple[str, str, int]] = []
    for idx, (base_dir, _storage) in enumerate(search_dirs):
        base_str = str(base_dir)
        try:
            with os.scandir(base_str) as it:
                dir_entries = [
                    e for e in it if not e.name.startswith(".") and e.is_dir()
                ]
        except OSError:
            continue
        dir_entries.sort(key=lambda e: e.name)
        for e in dir_entries:
            pjson = os.path.join(e.path, "pack.json")
            if os.path.isfile(pjson):
                item = (e.path, e.name, idx)
                (custom if e.name == "local-custom" else regular).append(item)

    entries: list[tuple[str, int, int]] = []
    for pdir_path, pname, idx in regular + custom:
        prefix = f"{idx}:{pname}"
        pjson = os.path.join(pdir_path, "pack.json")
        try:
            st = os.stat(pjson)
            entries.append((f"{prefix}/pack.json", st.st_mtime_ns, st.st_size))
        except OSError:
            pass

        domains_root = os.path.join(pdir_path, "domains")
        try:
            with os.scandir(domains_root) as dit:
                dom_entries = [
                    de for de in dit if not de.name.startswith(".") and de.is_dir()
                ]
        except OSError:
            dom_entries = []
        dom_entries.sort(key=lambda e: e.name)

        for de in dom_entries:
            dname = de.name
            dpath = de.path
            for fname in ("domain.json", "quiz.json"):
                fpath = os.path.join(dpath, fname)
                try:
                    st = os.stat(fpath)
                    entries.append((f"{prefix}/domains/{dname}/{fname}", st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
            sdir = os.path.join(dpath, "skills")
            try:
                with os.scandir(sdir) as sit:
                    s_entries = [
                        se
                        for se in sit
                        if not se.name.startswith(".") and se.name.endswith(".json") and se.is_file()
                    ]
            except OSError:
                s_entries = []
            s_entries.sort(key=lambda e: e.name)
            for se in s_entries:
                try:
                    st = se.stat()
                    entries.append(
                        (f"{prefix}/domains/{dname}/skills/{se.name}", st.st_mtime_ns, st.st_size)
                    )
                except OSError:
                    pass

        icons_root = os.path.join(pdir_path, "icons")
        try:
            with os.scandir(icons_root) as iit:
                i_entries = [
                    ie
                    for ie in iit
                    if not ie.name.startswith(".") and ie.name.endswith(".svg") and ie.is_file()
                ]
        except OSError:
            i_entries = []
        i_entries.sort(key=lambda e: e.name)
        for ie in i_entries:
            try:
                st = ie.stat()
                entries.append((f"{prefix}/icons/{ie.name}", st.st_mtime_ns, st.st_size))
            except OSError:
                pass

    return tuple(entries)


def _scan_raw_packs_from_disk(search_dirs: _SearchDirs) -> dict[str, Any]:
    """Read and parse all pack JSON files from disk once (no SQLite state)."""
    parsed_packs: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen_domains: dict[str, str] = {}
    seen_quizzes: dict[str, str] = {}
    seen_skills: dict[str, str] = {}
    seen_pack_dir_idx: dict[str, int] = {}

    for pdir, storage, dir_idx in _iter_search_pack_dirs(search_dirs):
        try:
            pack_raw = _read_json_file(pdir / "pack.json")
            if not isinstance(pack_raw, dict):
                raise ValueError("pack.json must be a JSON object.")
            pack_id = str(pack_raw.get("id") or pdir.name)
            pack_hash = compute_content_hash(pack_raw)
            prior_idx = seen_pack_dir_idx.get(pack_id)
            if pack_id != "local-custom" and prior_idx is not None and prior_idx != dir_idx:
                # Same pack id in an earlier search dir (core wins): skip the shadowed copy.
                warnings.append(
                    {
                        "code": "pack_id_collision",
                        "pack_id": pack_id,
                        "entity_id": pack_id,
                        "message": (
                            f"Skipped {storage} pack '{pack_id}' at '{pdir}' "
                            f"(already provided by {search_dirs[prior_idx][1]} packs)."
                        ),
                    }
                )
                continue

            # Stage pack items first so a malformed pack never leaves partial data
            staged_domains: list[tuple[str, dict[str, Any], str]] = []
            staged_quizzes: list[tuple[str, dict[str, Any], str]] = []
            staged_skills: list[tuple[str, str, dict[str, Any], str]] = []
            staged_icons: dict[str, dict[str, Any]] = {}
            staged_icon_errors: list[str] = []
            staged_domain_ids: set[str] = set()
            staged_quiz_ids: set[str] = set()
            staged_skill_ids: set[str] = set()
            pack_warnings: list[dict[str, Any]] = []

            domains_root = pdir / "domains"
            if domains_root.is_dir():
                for ddir in sorted(domains_root.iterdir()):
                    if not ddir.is_dir() or ddir.name.startswith("."):
                        continue

                    domain_file = ddir / "domain.json"
                    if domain_file.is_file():
                        d_raw = _read_json_file(domain_file)
                        if not isinstance(d_raw, dict):
                            raise ValueError(f"{domain_file.name} must be a JSON object.")
                        disk_hash = compute_content_hash(d_raw)
                        domain_id = str(d_raw.get("id") or ddir.name)
                        if domain_id in seen_domains or domain_id in staged_domain_ids:
                            existing_pack = seen_domains.get(domain_id, pack_id)
                            pack_warnings.append(
                                {
                                    "code": "domain_id_collision",
                                    "pack_id": pack_id,
                                    "entity_id": domain_id,
                                    "message": f"Pack '{pack_id}' skipped duplicate domain '{domain_id}' (already defined by '{existing_pack}').",
                                }
                            )
                        else:
                            staged_domain_ids.add(domain_id)
                            staged_domains.append((domain_id, d_raw, disk_hash))

                    quiz_file = ddir / "quiz.json"
                    if quiz_file.is_file():
                        q_raw = _read_json_file(quiz_file)
                        if not isinstance(q_raw, dict):
                            raise ValueError(f"{quiz_file.name} must be a JSON object.")
                        q_domain_id = str(q_raw.get("domain_id") or ddir.name)
                        if q_domain_id in seen_quizzes or q_domain_id in staged_quiz_ids:
                            existing_pack = seen_quizzes.get(q_domain_id, pack_id)
                            pack_warnings.append(
                                {
                                    "code": "quiz_id_collision",
                                    "pack_id": pack_id,
                                    "entity_id": q_domain_id,
                                    "message": f"Pack '{pack_id}' skipped duplicate quiz for domain '{q_domain_id}' (already defined by '{existing_pack}').",
                                }
                            )
                        else:
                            staged_quiz_ids.add(q_domain_id)
                            staged_quizzes.append((q_domain_id, q_raw, compute_content_hash(q_raw)))

                    skills_dir = ddir / "skills"
                    if skills_dir.is_dir():
                        for sfile in sorted(skills_dir.glob("*.json")):
                            if sfile.name.startswith("."):
                                continue
                            s_raw = _read_json_file(sfile)
                            if not isinstance(s_raw, dict):
                                raise ValueError(f"{sfile.name} must be a JSON object.")
                            disk_hash = compute_content_hash(s_raw)
                            skill_id = str(s_raw.get("id") or f"{ddir.name}.{sfile.stem}")
                            if skill_id in seen_skills or skill_id in staged_skill_ids:
                                existing_pack = seen_skills.get(skill_id, pack_id)
                                pack_warnings.append(
                                    {
                                        "code": "skill_id_collision",
                                        "pack_id": pack_id,
                                        "entity_id": skill_id,
                                        "message": f"Pack '{pack_id}' skipped duplicate skill '{skill_id}' (already defined by '{existing_pack}').",
                                    }
                                )
                                continue
                            skill_domain_id = str(s_raw.get("domain_id") or ddir.name)
                            staged_skill_ids.add(skill_id)
                            staged_skills.append((skill_id, skill_domain_id, s_raw, disk_hash))

            icons_root = pdir / "icons"
            if icons_root.is_dir():
                for ifile in sorted(icons_root.glob("*.svg")):
                    if ifile.name.startswith(".") or not ifile.is_file():
                        continue
                    icon_key = normalize_icon_name(ifile.stem)
                    if not is_valid_icon_name(icon_key):
                        err_msg = (
                            f"Pack '{pack_id}' icon '{ifile.name}': filename must use "
                            "lowercase letters, digits, '.', '_', or '-'."
                        )
                        staged_icon_errors.append(err_msg)
                        pack_warnings.append(
                            {
                                "code": "invalid_pack_icon",
                                "pack_id": pack_id,
                                "entity_id": ifile.name,
                                "message": err_msg,
                            }
                        )
                        continue
                    try:
                        staged_icons[icon_key] = parse_svg_icon_file(ifile)
                    except (OSError, ValueError) as exc:
                        err_msg = f"Pack '{pack_id}' icon '{ifile.name}': {exc}"
                        staged_icon_errors.append(err_msg)
                        pack_warnings.append(
                            {
                                "code": "invalid_pack_icon",
                                "pack_id": pack_id,
                                "entity_id": ifile.name,
                                "message": err_msg,
                            }
                        )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            warnings.append(
                {
                    "code": "pack_load_error",
                    "pack_id": pdir.name,
                    "entity_id": pdir.name,
                    "message": f"Skipped malformed pack '{pdir.name}': {exc}",
                }
            )
            continue

        seen_pack_dir_idx.setdefault(pack_id, dir_idx)
        for did in staged_domain_ids:
            seen_domains[did] = pack_id
        for qid in staged_quiz_ids:
            seen_quizzes[qid] = pack_id
        for sid in staged_skill_ids:
            seen_skills[sid] = pack_id
        warnings.extend(pack_warnings)
        parsed_packs.append(
            {
                "pack_id": pack_id,
                "dir_name": pdir.name,
                "storage": storage,
                "pack_raw": pack_raw,
                "pack_hash": pack_hash,
                "domains": staged_domains,
                "quizzes": staged_quizzes,
                "skills": staged_skills,
                "icons": staged_icons,
                "icon_errors": staged_icon_errors,
            }
        )

    return {"packs": parsed_packs, "warnings": warnings}


def _load_raw_packs_cached(
    search_dirs: _SearchDirs,
    *,
    cache_key: Optional[str] = None,
    fingerprint: Optional[tuple[tuple[str, int, int], ...]] = None,
) -> dict[str, Any]:
    """Return cached parsed pack JSONs when filesystem mtime/size fingerprint is unchanged."""
    ck = cache_key if cache_key is not None else "|".join(f"{storage}={_resolved_key(d)}" for d, storage in search_dirs)
    fp = fingerprint if fingerprint is not None else _compute_packs_fingerprint(search_dirs)
    with _RAW_CATALOG_CACHE_LOCK:
        cached = _RAW_CATALOG_CACHE.get(ck)
        if cached is not None and cached[0] == fp:
            return cached[1]
    raw_data = _scan_raw_packs_from_disk(search_dirs)
    with _RAW_CATALOG_CACHE_LOCK:
        if len(_RAW_CATALOG_CACHE) >= _RAW_CATALOG_CACHE_MAX_DIRS and ck not in _RAW_CATALOG_CACHE:
            _RAW_CATALOG_CACHE.pop(next(iter(_RAW_CATALOG_CACHE)))
        _RAW_CATALOG_CACHE[ck] = (fp, raw_data)
    return raw_data


def _load_base_catalog_entry(
    conn: Optional[sqlite3.Connection],
    packs_dir: Optional[Union[str, Path]] = None,
    include_disabled: bool = False,
) -> tuple[dict[str, Any], str, tuple[tuple[str, int, int], ...], str, tuple[int, int]]:
    """Build or fetch the cached merged filesystem catalog entry (read-only template + json_blob)."""
    from lc_engine import perf_cache

    search_dirs = _search_dirs_with_storage(packs_dir)
    search_dirs_key = "|".join(f"{storage}={_resolved_key(d)}" for d, storage in search_dirs)
    fs_fingerprint = _compute_packs_fingerprint(search_dirs)
    overrides_rows = _load_overrides_rows(conn)
    pack_settings_rows = _load_pack_settings_rows(conn)
    db_key = perf_cache.get_db_identity(conn)
    catalog_gen = perf_cache.get_catalog_gen(conn)

    base_cache_key = (
        db_key,
        catalog_gen,
        search_dirs_key,
        fs_fingerprint,
        bool(include_disabled),
        overrides_rows,
        pack_settings_rows,
    )
    cached_entry = perf_cache.get_base_catalog_entry(base_cache_key)
    if cached_entry is not None:
        return cached_entry, search_dirs_key, fs_fingerprint, db_key, catalog_gen

    overrides = _overrides_map_from_rows(overrides_rows)
    pack_settings = {pid: bool(dis) for pid, dis in pack_settings_rows}

    raw_data = _load_raw_packs_cached(
        search_dirs, cache_key=search_dirs_key, fingerprint=fs_fingerprint
    )
    packs_all: dict[str, dict[str, Any]] = {}
    domains_raw: dict[str, dict[str, Any]] = {}
    skills_raw: dict[str, dict[str, Any]] = {}
    quizzes_raw: dict[str, dict[str, Any]] = {}
    warnings: list[dict[str, Any]] = copy.deepcopy(raw_data["warnings"])

    for pinfo in raw_data["packs"]:
        pack_id = pinfo["pack_id"]
        pack_raw = pinfo["pack_raw"]
        default_disabled = bool(pack_raw.get("default_disabled", False))
        pack_disabled = pack_settings.get(pack_id, default_disabled)

        for domain_id, d_raw, disk_hash in pinfo["domains"]:
            ov = overrides.get(("domain", domain_id))
            disabled = bool(ov["disabled"]) if ov else False
            override_data = ov["override_data"] if ov else None
            is_overridden = override_data is not None

            merged_domain = copy.deepcopy(d_raw)
            if isinstance(override_data, dict):
                merged_domain.update(copy.deepcopy(override_data))
            merged_domain["id"] = domain_id
            merged_domain["pack_id"] = pack_id
            merged_domain["pack_scope"] = "filesystem"
            merged_domain["is_individual"] = False
            merged_domain["owner_user_id"] = None
            merged_domain["pack_disabled"] = pack_disabled
            merged_domain["disabled"] = disabled or pack_disabled
            merged_domain["is_overridden"] = is_overridden
            merged_domain["base_hash"] = disk_hash
            domains_raw[domain_id] = merged_domain

        for q_domain_id, q_raw, q_hash in pinfo["quizzes"]:
            quiz_entry = copy.deepcopy(q_raw)
            quiz_entry["domain_id"] = q_domain_id
            quiz_entry["pack_id"] = pack_id
            quiz_entry["base_hash"] = q_hash
            quizzes_raw[q_domain_id] = quiz_entry

        for skill_id, skill_domain_id, s_raw, disk_hash in pinfo["skills"]:
            ov = overrides.get(("skill", skill_id))
            disabled = bool(ov["disabled"]) if ov else False
            override_data = ov["override_data"] if ov else None
            is_overridden = override_data is not None

            merged_skill = copy.deepcopy(s_raw)
            if isinstance(override_data, dict):
                merged_skill.update(copy.deepcopy(override_data))
            merged_skill["id"] = skill_id
            merged_skill["domain_id"] = str(merged_skill.get("domain_id") or skill_domain_id)
            if "skill_type" not in merged_skill or merged_skill["skill_type"] is None:
                merged_skill["skill_type"] = "capability"
            if "resources" not in merged_skill or merged_skill["resources"] is None:
                merged_skill["resources"] = []
            if "work_context" not in merged_skill or merged_skill["work_context"] is None:
                merged_skill["work_context"] = []
            merged_skill["peer_mentorable"] = (
                False if merged_skill.get("peer_mentorable") is False else True
            )
            if "experience_level" not in merged_skill:
                merged_skill["experience_level"] = None
            merged_skill["pack_id"] = pack_id
            merged_skill["pack_scope"] = "filesystem"
            merged_skill["is_individual"] = False
            merged_skill["owner_user_id"] = None
            merged_skill["pack_disabled"] = pack_disabled
            merged_skill["disabled"] = disabled or pack_disabled
            merged_skill["is_overridden"] = is_overridden
            merged_skill["base_hash"] = disk_hash
            skills_raw[skill_id] = merged_skill

        pack_entry = copy.deepcopy(pack_raw)
        pack_entry["id"] = pack_id
        pack_entry["pack_id"] = pack_id
        pack_entry["pack_scope"] = "filesystem"
        pack_entry["is_individual"] = False
        pack_entry["owner_user_id"] = None
        pack_entry["dir_name"] = pinfo["dir_name"]
        pack_entry["storage"] = pinfo.get("storage") or STORAGE_LOCAL
        pack_entry["default_disabled"] = default_disabled
        pack_entry["disabled"] = pack_disabled
        pack_entry["requires"] = normalize_pack_deps(pack_raw.get("requires"))
        pack_entry["recommends"] = normalize_pack_deps(pack_raw.get("recommends"))
        pack_entry["tree_id"] = str(pack_raw.get("tree_id") or "").strip()
        pack_entry["tree_name"] = str(pack_raw.get("tree_name") or "").strip()
        pack_entry["ring_titles"] = (
            {
                str(k).strip(): str(v).strip()
                for k, v in pack_raw["ring_titles"].items()
                if str(k).strip() and str(v).strip()
            }
            if isinstance(pack_raw.get("ring_titles"), dict)
            else {}
        )
        pack_entry["ring_horizon_label"] = str(pack_raw.get("ring_horizon_label") or "").strip()
        pack_entry["domain_count"] = len(pinfo["domains"])
        pack_entry["skill_count"] = len(pinfo["skills"])
        pack_entry["icon_count"] = len(pinfo.get("icons") or {})
        pack_entry["icon_errors"] = list(pinfo.get("icon_errors") or [])
        pack_entry["base_hash"] = pinfo["pack_hash"]
        packs_all[pack_id] = pack_entry

    dep_map = compute_pack_dependencies(packs_all, domains_raw, skills_raw)
    for pid, info in dep_map.items():
        packs_all[pid]["requires"] = info["requires"]
        packs_all[pid]["recommends"] = info["recommends"]
        packs_all[pid]["required_by"] = info["required_by"]
        packs_all[pid]["recommended_by"] = info["recommended_by"]
        packs_all[pid]["missing_requires"] = info["missing_requires"]

    disabled_pack_ids = sorted(
        pid for pid, p in packs_all.items() if p.get("disabled")
    )

    disabled_domain_ids = sorted(
        did for did, dom in domains_raw.items() if dom.get("disabled")
    )
    disabled_domain_set = set(disabled_domain_ids)

    disabled_skill_ids = sorted(
        sid
        for sid, sk in skills_raw.items()
        if sk.get("disabled") or sk.get("domain_id") in disabled_domain_set
    )
    disabled_skill_set = set(disabled_skill_ids)

    # Also capture any explicitly disabled override IDs whose underlying file may be absent
    for (etype, eid), ov in overrides.items():
        if ov["disabled"]:
            if etype == "domain" and eid not in disabled_domain_set:
                disabled_domain_set.add(eid)
            elif etype == "skill" and eid not in disabled_skill_set:
                disabled_skill_set.add(eid)
    disabled_domain_ids = sorted(disabled_domain_set)
    disabled_skill_ids = sorted(disabled_skill_set)

    def _domain_sort_key(item: tuple[str, dict[str, Any]]) -> tuple[int, int, str]:
        did, dom = item
        try:
            ring = int(dom.get("ring", 99))
        except (TypeError, ValueError):
            ring = 99
        try:
            order = int(dom.get("order", 999))
        except (TypeError, ValueError):
            order = 999
        return (ring, order, did)

    def _skill_sort_key(item: tuple[str, dict[str, Any]]) -> tuple[str, int, str]:
        sid, sk = item
        try:
            order = int(sk.get("order", 999))
        except (TypeError, ValueError):
            order = 999
        return (str(sk.get("domain_id", "")), order, sid)

    if include_disabled:
        packs = dict(packs_all)
        domains = dict(sorted(domains_raw.items(), key=_domain_sort_key))
        skills = dict(sorted(skills_raw.items(), key=_skill_sort_key))
        quizzes = dict(sorted(quizzes_raw.items()))
    else:
        packs = {pid: p for pid, p in packs_all.items() if not p.get("disabled")}
        domains = dict(
            sorted(
                ((did, d) for did, d in domains_raw.items() if did not in disabled_domain_set),
                key=_domain_sort_key,
            )
        )
        skills = dict(
            sorted(
                ((sid, s) for sid, s in skills_raw.items() if sid not in disabled_skill_set),
                key=_skill_sort_key,
            )
        )
        quizzes = {}
        for did, q in sorted(quizzes_raw.items()):
            if did in disabled_domain_set:
                continue
            q_copy = copy.deepcopy(q)
            if isinstance(q_copy.get("questions"), list):
                q_copy["questions"] = [
                    ques
                    for ques in q_copy["questions"]
                    if ques.get("skill_id") not in disabled_skill_set
                ]
            if isinstance(q_copy.get("skill_checks"), list):
                q_copy["skill_checks"] = [
                    sc
                    for sc in q_copy["skill_checks"]
                    if isinstance(sc, dict) and sc.get("skill_id") not in disabled_skill_set
                ]
            quizzes[did] = q_copy

    enabled_domains_for_trees = {
        did: d for did, d in domains_raw.items() if did not in disabled_domain_set
    }
    trees = compute_trees(packs_all, enabled_domains_for_trees)

    icons_out: dict[str, dict[str, Any]] = {}
    for pinfo in raw_data["packs"]:
        pid = pinfo["pack_id"]
        if not include_disabled and pid not in packs:
            continue
        for ikey, idata in (pinfo.get("icons") or {}).items():
            icons_out[ikey] = copy.deepcopy(idata)

    catalog_obj = {
        "packs": packs,
        "domains": domains,
        "skills": skills,
        "quizzes": quizzes,
        "icons": icons_out,
        "trees": trees,
        "disabled_pack_ids": disabled_pack_ids,
        "disabled_domain_ids": disabled_domain_ids,
        "disabled_skill_ids": disabled_skill_ids,
        "warnings": warnings,
    }
    entry = perf_cache.build_cached_catalog_entry(catalog_obj)
    perf_cache.put_base_catalog_entry(base_cache_key, entry)
    return entry, search_dirs_key, fs_fingerprint, db_key, catalog_gen


def load_catalog(
    conn: Optional[sqlite3.Connection],
    packs_dir: Optional[Union[str, Path]] = None,
    include_disabled: bool = False,
) -> dict[str, Any]:
    """Auto-discover packs, domains, skills, and quizzes, merging SQLite overrides.

    Packs are read from ``get_pack_search_dirs(packs_dir)`` (core first, then writable);
    each pack entry carries ``storage``: ``"core"`` (read-only image packs) or ``"local"``.
    """
    from lc_engine import perf_cache

    entry, _, _, _, _ = _load_base_catalog_entry(
        conn, packs_dir=packs_dir, include_disabled=include_disabled
    )
    return perf_cache.materialize_catalog(entry)


def save_override(
    conn: sqlite3.Connection,
    entity_type: str,
    entity_id: str,
    pack_id: str,
    disabled: Optional[bool] = None,
    override_data: Optional[dict[str, Any]] = None,
    base_hash: Optional[str] = None,
    packs_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Save, update, or clear a non-destructive local override or hide toggle in SQLite."""
    if entity_type not in ("domain", "skill"):
        raise ValueError(f"Invalid entity_type {entity_type!r}; must be 'domain' or 'skill'.")
    clean_eid = str(entity_id or "").strip()
    clean_pid = str(pack_id or "").strip()
    if not clean_eid:
        raise ValueError("entity_id is required.")
    if not clean_pid:
        raise ValueError("pack_id is required.")
    if clean_eid.startswith("ind-") or clean_pid.startswith("ind-"):
        raise ForbiddenError(
            "Individual ('ind-') curriculum entities cannot be modified via filesystem overrides."
        )
    entity_id = clean_eid
    pack_id = clean_pid

    # Verify (entity_type, entity_id) actually exists in a filesystem pack; reject DB-pack / unknown IDs.
    disk_info = _find_entity_disk_info(
        get_pack_search_dirs(packs_dir), entity_type, entity_id, pack_id=pack_id
    )
    if disk_info is None:
        with DB_LOCK:
            try:
                is_db_ent = conn.execute(
                    "SELECT 1 FROM db_pack_entities WHERE entity_type = ? AND entity_id = ? LIMIT 1",
                    (entity_type, entity_id),
                ).fetchone()
            except DB_OPERATIONAL_ERRORS:
                is_db_ent = None
        if is_db_ent is not None:
            raise ValidationError(
                f"DB pack {entity_type} '{entity_id}' cannot be modified via filesystem overrides."
            )
        raise NotFoundError(f"Filesystem {entity_type} '{entity_id}' not found.")
    owner_pack_id, disk_hash = disk_info
    if pack_id != owner_pack_id:
        with DB_LOCK:
            try:
                is_db_pack = conn.execute(
                    "SELECT 1 FROM db_packs WHERE pack_id = ? LIMIT 1", (pack_id,)
                ).fetchone()
            except DB_OPERATIONAL_ERRORS:
                is_db_pack = None
        if is_db_pack is not None:
            raise ValidationError(
                f"pack_id '{pack_id}' belongs to a DB pack, not filesystem pack '{owner_pack_id}'."
            )
        pack_id = owner_pack_id

    now = _utc_now_iso()
    with DB_LOCK:
        cur = conn.execute(
            """
            SELECT pack_id, disabled, override_json, base_hash
            FROM curriculum_overrides
            WHERE entity_type = ? AND entity_id = ?
            """,
            (entity_type, entity_id),
        )
        existing = cur.fetchone()

        if disabled is not None:
            new_disabled = 1 if disabled else 0
        elif existing is not None:
            new_disabled = int(existing[1])
        else:
            new_disabled = 0

        parsed_override: Optional[dict[str, Any]] = None
        if override_data is None:
            new_override_json = existing[2] if existing is not None else None
        elif isinstance(override_data, dict):
            if len(override_data) == 0:
                new_override_json = None
            else:
                parsed_override = override_data
        elif isinstance(override_data, str):
            stripped = override_data.strip()
            if not stripped:
                new_override_json = None
            else:
                parsed = json.loads(stripped)
                if not isinstance(parsed, dict):
                    raise ValueError("override_data must be a JSON object.")
                if parsed:
                    parsed_override = parsed
                else:
                    new_override_json = None
        else:
            raise ValueError("override_data must be a dict or None.")

        if parsed_override is not None:
            sanitized_override = {
                k: v for k, v in parsed_override.items() if k not in ("id", "pack_id", "domain_id")
            }
            if not sanitized_override:
                new_override_json = None
            else:
                if entity_type == "skill":
                    if "skill_type" in sanitized_override and sanitized_override["skill_type"] is not None:
                        st_errs = validate_skill_type(
                            sanitized_override["skill_type"], f"override '{entity_id}'"
                        )
                        if st_errs:
                            raise ValueError(st_errs[0])
                    if "resources" in sanitized_override and sanitized_override["resources"] is not None:
                        res_errs = validate_skill_resources(
                            sanitized_override["resources"], f"override '{entity_id}'"
                        )
                        if res_errs:
                            raise ValueError(res_errs[0])
                    if "work_context" in sanitized_override and sanitized_override["work_context"] is not None:
                        wc_errs = validate_work_context(
                            sanitized_override["work_context"], f"override '{entity_id}'"
                        )
                        if wc_errs:
                            raise ValueError(wc_errs[0])
                    if "peer_mentorable" in sanitized_override and sanitized_override["peer_mentorable"] is not None:
                        pm_errs = validate_peer_mentorable(
                            sanitized_override["peer_mentorable"], f"override '{entity_id}'"
                        )
                        if pm_errs:
                            raise ValueError(pm_errs[0])
                    if "experience_level" in sanitized_override and sanitized_override["experience_level"] is not None:
                        el_errs = validate_experience_level(
                            sanitized_override["experience_level"], f"override '{entity_id}'"
                        )
                        if el_errs:
                            raise ValueError(el_errs[0])
                new_override_json = json.dumps(sanitized_override, ensure_ascii=False)

        if base_hash is not None:
            new_base_hash = base_hash
        elif existing is not None and existing[3]:
            new_base_hash = existing[3]
        else:
            new_base_hash = disk_hash

        if new_disabled == 0 and new_override_json is None:
            with conn:
                conn.execute(
                    "DELETE FROM curriculum_overrides WHERE entity_type = ? AND entity_id = ?",
                    (entity_type, entity_id),
                )
            from lc_engine import perf_cache

            perf_cache.bump_catalog(conn)
            return {
                "entity_type": entity_type,
                "entity_id": entity_id,
                "pack_id": pack_id,
                "disabled": False,
                "override_data": None,
                "base_hash": new_base_hash,
                "updated_at": now,
            }

        with conn:
            conn.execute(
                """
                INSERT INTO curriculum_overrides (
                    entity_type, entity_id, pack_id, disabled, override_json, base_hash, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(entity_type, entity_id) DO UPDATE SET
                    pack_id = excluded.pack_id,
                    disabled = excluded.disabled,
                    override_json = excluded.override_json,
                    base_hash = COALESCE(excluded.base_hash, curriculum_overrides.base_hash),
                    updated_at = excluded.updated_at
                """,
                (entity_type, entity_id, pack_id, new_disabled, new_override_json, new_base_hash, now),
            )
        from lc_engine import perf_cache

        perf_cache.bump_catalog(conn)

    return {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "pack_id": pack_id,
        "disabled": bool(new_disabled),
        "override_data": json.loads(new_override_json) if new_override_json else None,
        "base_hash": new_base_hash,
        "updated_at": now,
    }


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "custom-skill"


def _normalize_scale(scale: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(scale, dict):
        raise ValueError("scale must be a dictionary with keys '2.0', '3.0', '4.0'.")
    normalized: dict[str, dict[str, Any]] = {}
    for lvl in _REQUIRED_SCALE_KEYS:
        entry = scale.get(lvl)
        if not isinstance(entry, dict):
            raise ValueError(f"scale['{lvl}'] must be an object with 'label' and 'criteria'.")
        raw_criteria = entry.get("criteria")
        if not isinstance(raw_criteria, list):
            raise ValueError(f"scale['{lvl}'].criteria must be a non-empty list of strings.")
        criteria = [str(c).strip() for c in raw_criteria if isinstance(c, str) and c.strip()]
        if not criteria:
            raise ValueError(f"scale['{lvl}'].criteria must contain at least one criterion.")
        label = str(entry.get("label") or _DEFAULT_SCALE_LABELS[lvl]).strip()
        normalized[lvl] = {"label": label, "criteria": criteria}
    extra_keys = set(scale.keys()) - set(_REQUIRED_SCALE_KEYS)
    if extra_keys:
        raise ValueError(
            f"scale may only contain keys '2.0', '3.0', '4.0'; unexpected: {sorted(extra_keys)}"
        )
    return normalized


def create_custom_skill(
    conn: Optional[sqlite3.Connection],
    domain_id: str,
    name: str,
    summary: str,
    unlock_rules: Optional[dict[str, Any]],
    scale: dict[str, Any],
    packs_dir: Optional[Union[str, Path]] = None,
    skill_type: Optional[str] = None,
    resources: Optional[list[dict[str, Any]]] = None,
    work_context: Optional[list[str]] = None,
    peer_mentorable: Optional[bool] = None,
    experience_level: Optional[str] = None,
) -> dict[str, Any]:
    """Create a local team skill in packs/local-custom/domains/<domain_id>/skills/<slug>.json."""
    domain_id_clean = str(domain_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", domain_id_clean):
        raise ValueError("Invalid domain_id.")

    name_clean = str(name or "").strip()
    summary_clean = str(summary or "").strip()
    if not name_clean:
        raise ValueError("Skill name is required.")
    if not summary_clean:
        raise ValueError("Skill summary is required.")

    normalized_scale = _normalize_scale(scale)
    if unlock_rules is not None and not isinstance(unlock_rules, dict):
        raise ValueError("unlock_rules must be a dict or None.")

    clean_skill_type = "capability" if skill_type is None else skill_type
    st_errs = validate_skill_type(clean_skill_type, "custom skill")
    if st_errs:
        raise ValueError(st_errs[0])

    clean_resources = [] if resources is None else copy.deepcopy(resources)
    res_errs = validate_skill_resources(clean_resources, "custom skill")
    if res_errs:
        raise ValueError(res_errs[0])

    clean_work_context = [] if work_context is None else copy.deepcopy(work_context)
    wc_errs = validate_work_context(clean_work_context, "custom skill")
    if wc_errs:
        raise ValueError(wc_errs[0])
    clean_work_context = [item.strip() for item in clean_work_context]

    pm_errs = validate_peer_mentorable(peer_mentorable, "custom skill")
    if pm_errs:
        raise ValueError(pm_errs[0])
    clean_peer_mentorable = True if peer_mentorable is None else bool(peer_mentorable)

    el_errs = validate_experience_level(experience_level, "custom skill")
    if el_errs:
        raise ValueError(el_errs[0])

    base_dir = get_packs_dir(packs_dir)
    catalog = load_catalog(conn, packs_dir=base_dir, include_disabled=True)

    dom_obj = catalog["domains"].get(domain_id_clean)
    if not isinstance(dom_obj, dict):
        raise ValueError(f"Domain '{domain_id_clean}' not found.")
    if (
        dom_obj.get("ring") == 1
        and is_empty_unlock_rule(unlock_rules)
        and clean_skill_type == "habit"
    ):
        raise ValueError("Ring 1 Day-1 root skills cannot have skill_type='habit'.")

    # Pick next order within the domain
    domain_skills = [
        s for s in catalog["skills"].values() if s.get("domain_id") == domain_id_clean
    ]
    max_order = 0
    for s in domain_skills:
        try:
            max_order = max(max_order, int(s.get("order", 0)))
        except (TypeError, ValueError):
            pass
    next_order = max_order + 1

    local_pack_dir = base_dir / "local-custom"
    pack_manifest_path = local_pack_dir / "pack.json"
    if not pack_manifest_path.is_file():
        pack_manifest = {
            "id": "local-custom",
            "name": "Local Team Skills",
            "version": "1.0.0",
            "description": "Custom team and community skills created locally.",
            "author": "Team",
            "source_repo": "",
            "source_branch": "main",
            "source_path": "",
        }
        _atomic_write_json(pack_manifest_path, pack_manifest)

    skills_dir = local_pack_dir / "domains" / domain_id_clean / "skills"
    base_slug = _slugify(name_clean)
    slug = base_slug
    counter = 2
    while (skills_dir / f"{slug}.json").exists() or f"{domain_id_clean}.{slug}" in catalog["skills"]:
        slug = f"{base_slug}-{counter}"
        counter += 1

    skill_id = f"{domain_id_clean}.{slug}"
    skill_disk_obj: dict[str, Any] = {
        "id": skill_id,
        "domain_id": domain_id_clean,
        "name": name_clean,
        "summary": summary_clean,
        "order": next_order,
        "skill_type": clean_skill_type,
        "resources": clean_resources,
        "work_context": clean_work_context,
        "peer_mentorable": clean_peer_mentorable,
        "unlock_rules": copy.deepcopy(unlock_rules) if unlock_rules is not None else None,
        "scale": normalized_scale,
    }
    if experience_level is not None:
        skill_disk_obj["experience_level"] = experience_level

    skill_path = skills_dir / f"{slug}.json"
    _atomic_write_json(skill_path, skill_disk_obj)
    from lc_engine import perf_cache

    perf_cache.bump_catalog(conn)

    result = copy.deepcopy(skill_disk_obj)
    result["pack_id"] = "local-custom"
    result["pack_scope"] = "filesystem"
    result["is_individual"] = False
    result["owner_user_id"] = None
    result["experience_level"] = experience_level
    result["disabled"] = False
    result["is_overridden"] = False
    result["base_hash"] = compute_content_hash(skill_disk_obj)
    return result


def set_pack_disabled(
    conn: sqlite3.Connection,
    pack_id: str,
    disabled: bool,
    cascade: bool = False,
    packs_dir: Optional[Union[str, Path]] = None,
) -> dict[str, Any]:
    """Enable or disable an installed pack, honoring hard dependencies (requires/required_by)."""
    pid = str(pack_id or "").strip()
    if not pid:
        raise ValueError("pack_id is required.")

    catalog = load_catalog(conn, packs_dir=packs_dir, include_disabled=True)
    packs = catalog["packs"]
    if pid not in packs:
        raise ValueError(f"Pack '{pid}' is not installed.")

    target_ids: list[str] = [pid]
    seen: set[str] = {pid}

    if disabled:
        # Walk transitive enabled required_by dependents
        queue = [pid]
        while queue:
            cur = queue.pop(0)
            for dep_id in packs[cur].get("required_by", []):
                if dep_id in packs and not packs[dep_id].get("disabled") and dep_id not in seen:
                    seen.add(dep_id)
                    target_ids.append(dep_id)
                    queue.append(dep_id)
    else:
        # Walk transitive requires dependencies
        missing: list[str] = []
        queue = [pid]
        while queue:
            cur = queue.pop(0)
            for req in packs[cur].get("requires", []):
                rid = req["id"]
                if rid not in packs:
                    if rid not in missing:
                        missing.append(rid)
                elif packs[rid].get("disabled") and rid not in seen:
                    seen.add(rid)
                    target_ids.append(rid)
                    queue.append(rid)
        if missing:
            raise ValueError(
                f"Cannot enable '{packs[pid].get('name', pid)}': required pack(s) not installed: {', '.join(missing)}."
            )

    extra_ids = [x for x in target_ids if x != pid]
    if extra_ids and not cascade:
        return {
            "ok": False,
            "requires_confirmation": True,
            "action": "disable" if disabled else "enable",
            "pack_id": pid,
            "affected_packs": [
                {"id": x, "name": str(packs[x].get("name") or x)} for x in extra_ids
            ],
        }

    now = _utc_now_iso()
    with DB_LOCK:
        with conn:
            for tid in target_ids:
                conn.execute(
                    """
                    INSERT INTO pack_settings (pack_id, disabled, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(pack_id) DO UPDATE SET
                      disabled = excluded.disabled,
                      updated_at = excluded.updated_at
                    """,
                    (tid, 1 if disabled else 0, now),
                )
    from lc_engine import perf_cache

    perf_cache.bump_catalog(conn)

    soft_dependents = (
        [
            {"id": x, "name": str(packs[x].get("name") or x)}
            for x in packs[pid].get("recommended_by", [])
            if x in packs and not packs[x].get("disabled")
        ]
        if disabled
        else []
    )
    return {
        "ok": True,
        "pack_id": pid,
        "disabled": bool(disabled),
        "updated_pack_ids": target_ids,
        "soft_dependents": soft_dependents,
    }
