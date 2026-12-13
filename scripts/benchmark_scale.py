#!/usr/bin/env python3
"""Realistic 300-user x CyberCurriculum (15 domains, 150 skills) latency benchmark.

Measures p50 / p95 / p99 / max latency (ms) on core WorkCurriculum hot paths:
- `catalog_for(conn, subject_id)` (cold & warm)
- `build_learner_state` (self `GET /api/state`)
- `build_learner_state` (manager `GET /api/state?learner_id=...`)
- `build_team_view` (`GET /api/team?root=...`)
- `search_people(..., scope='mentors', skill_id=...)`

Usage:
    .venv/bin/python scripts/benchmark_scale.py [--encrypted | --plaintext] [--samples 60]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import secrets
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine import crypto, db, db_packs, graph, ledger, org, packs


CYBER_DOMAINS: List[Tuple[str, str, str, int, int]] = [
    # Ring 1 (5 domains)
    ("sec-foundations", "Security Foundations", "Foundations", 1, 1),
    ("network-defense", "Network Defense", "Net Defense", 1, 2),
    ("identity-access", "Identity & Access", "IAM", 1, 3),
    ("os-hardening", "OS & Endpoint Hardening", "Endpoint", 1, 4),
    ("alert-triage", "SOC Alert Triage", "Triage", 1, 5),
    # Ring 2 (5 domains)
    ("incident-response", "Incident Response", "IR", 2, 1),
    ("detection-eng", "Detection Engineering", "Detection", 2, 2),
    ("cloud-security", "Cloud Security", "Cloud Sec", 2, 3),
    ("appsec-review", "Application Security", "AppSec", 2, 4),
    ("vuln-mgmt", "Vulnerability Management", "Vuln Mgmt", 2, 5),
    # Ring 3 (5 domains)
    ("threat-hunting", "Threat Hunting", "Hunting", 3, 1),
    ("dfir-forensics", "DFIR & Forensics", "DFIR", 3, 2),
    ("purple-teaming", "Purple Teaming", "Purple Team", 3, 3),
    ("sec-architecture", "Security Architecture", "Sec Arch", 3, 4),
    ("crisis-leadership", "Cyber Crisis Leadership", "Crisis Ops", 3, 5),
]

_RESOURCE_TYPES = ("runbook", "sandbox", "internal", "guide")
_EXPERIENCE_LEVELS = ("foundational", "practitioner", "senior", "all-levels")


def _sample_scale(skill_name: str, skill_type: str) -> Dict[str, Any]:
    if skill_type == "work_activity":
        return {
            "2.0": {
                "label": "Foundations",
                "criteria": [
                    f"Explains standard workflow and safety boundaries for {skill_name}.",
                    f"Identifies escalation triggers and required telemetry for {skill_name}.",
                    f"Documents findings using the team template for {skill_name}.",
                ],
            },
            "3.0": {
                "label": "Entrusted",
                "criteria": [
                    f"Executes {skill_name} independently in production under normal conditions.",
                    f"Verifies containment and clean handoff without regressions.",
                ],
            },
            "4.0": {
                "label": "Advanced",
                "criteria": [
                    f"Improves team runbooks for {skill_name} and mentors peers through complex cases.",
                ],
            },
        }
    return {
        "2.0": {
            "label": "Foundational Knowledge",
            "criteria": [
                f"Defines core concepts and threat models behind {skill_name}.",
                f"Recognizes common misconfigurations and failure modes in {skill_name}.",
                f"Applies baseline verification steps for {skill_name} in a lab.",
            ],
        },
        "3.0": {
            "label": "Proficient (Target)",
            "criteria": [
                f"Applies {skill_name} reliably across real team systems without prompting.",
                f"Reviews peer changes for {skill_name} accuracy and completeness.",
            ],
        },
        "4.0": {
            "label": "Advanced (Complete at least one)",
            "criteria": [
                f"Designs reusable patterns for {skill_name} and coaches colleagues across teams.",
            ],
        },
    }


def _build_resources(skill_id: str, skill_name: str, idx: int) -> List[Dict[str, Any]]:
    rtype = _RESOURCE_TYPES[idx % len(_RESOURCE_TYPES)]
    exp = _EXPERIENCE_LEVELS[idx % len(_EXPERIENCE_LEVELS)]
    res: Dict[str, Any] = {
        "title": f"{skill_name} — Team {rtype.title()}",
        "type": rtype,
        "author_or_source": "Security Operations Engineering",
        "experience_level": exp,
        "covers_levels": ["2.0", "3.0"],
        "duration_or_scope": "20-minute walkthrough",
        "notes": f"Operational guidance and checklist for {skill_name}.",
    }
    if rtype == "guide":
        res["url"] = f"https://docs.cybercurriculum.example/guides/{skill_id.replace('.', '/')}"
    elif idx % 2 == 0:
        res["url"] = f"https://wiki.corp.example/{rtype}/{skill_id.replace('.', '/')}"
    return [res]


def generate_cyber_curriculum_pack(packs_dir: Path) -> Dict[str, Any]:
    """Generate a realistic 15-domain, 150-skill CyberCurriculum pack on disk.

    Composition:
    - 5 Ring 1, 5 Ring 2, 5 Ring 3 domains
    - 10 skills per domain = 150 skills:
      - 60 `work_activity` (with `work_context[]`)
      - 75 `capability`
      - 15 `habit` (never Day-1 Ring 1 roots)
    - Realistic `unlock_rules` (`skill_min`, `domain_count`, `ring_breadth`, `all_of`, `any_of`)
    - `quiz.json` v2 per domain (6 skill checks per domain)
    """
    pack_id = "cyber-curriculum"
    pack_dir = packs_dir / pack_id
    pack_dir.mkdir(parents=True, exist_ok=True)

    pack_manifest = {
        "id": pack_id,
        "name": "CyberCurriculum (Enterprise Security Operations)",
        "version": "1.0.0",
        "description": "15-domain, 150-skill cybersecurity curriculum spanning SOC foundations, IR/detection, and architecture.",
        "author": "Security Engineering",
        "tree_id": "cyber-curriculum",
        "tree_name": "CyberCurriculum",
        "tree_description": "Operational cybersecurity capability tree from triage foundations to crisis leadership.",
        "ring_titles": {
            "1": "RING 1 · CORE SECURITY FOUNDATIONS",
            "2": "RING 2 · PRACTITIONER OPERATIONS",
            "3": "RING 3 · SENIOR DEFENSE & ARCHITECTURE",
        },
        "ring_horizon_label": "Senior Defense Domains Ahead",
    }
    (pack_dir / "pack.json").write_text(json.dumps(pack_manifest, indent=2), encoding="utf-8")

    ring1_ids = [d[0] for d in CYBER_DOMAINS if d[3] == 1]
    ring2_ids = [d[0] for d in CYBER_DOMAINS if d[3] == 2]

    # Exact per-domain type layout (10 skills): 4 work_activity, 5 capability, 1 habit
    # Positions 0, 1 are Day-1 roots (never habit).
    slot_types = [
        "capability",     # 1 (root)
        "work_activity",  # 2 (root)
        "capability",     # 3
        "work_activity",  # 4
        "capability",     # 5
        "work_activity",  # 6
        "capability",     # 7
        "work_activity",  # 8
        "capability",     # 9
        "habit",          # 10 (depends on earlier skill)
    ]

    domain_skill_ids: Dict[str, List[str]] = {}
    all_skill_ids: List[str] = []
    skill_meta: Dict[str, Dict[str, Any]] = {}

    for d_idx, (did, dname, short_name, ring, order) in enumerate(CYBER_DOMAINS):
        dom_dir = pack_dir / "domains" / did
        skills_dir = dom_dir / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)

        if ring == 1:
            dom_unlock: Any = None
        elif ring == 2:
            anchor_r1 = ring1_ids[d_idx % len(ring1_ids)]
            dom_unlock = {
                "all_of": [
                    {
                        "type": "ring_breadth",
                        "ring": 1,
                        "min_level": 2.0,
                        "count_per_domain": 2,
                        "core_only": False,
                        "pack_id": pack_id,
                    },
                    {
                        "type": "domain_count",
                        "domain_id": anchor_r1,
                        "min_level": 3.0,
                        "count": 2,
                    },
                ]
            }
        else:
            anchor_r2 = ring2_ids[d_idx % len(ring2_ids)]
            dom_unlock = {
                "all_of": [
                    {
                        "type": "ring_breadth",
                        "ring": 2,
                        "min_level": 2.0,
                        "count_per_domain": 1,
                        "core_only": False,
                        "pack_id": pack_id,
                    },
                    {
                        "type": "domain_count",
                        "domain_id": anchor_r2,
                        "min_level": 3.0,
                        "count": 2,
                    },
                ]
            }

        domain_obj = {
            "id": did,
            "name": dname,
            "short_name": short_name,
            "ring": ring,
            "order": order,
            "icon": "shield",
            "accent_hint": "#1F8A88",
            "description": f"Operational security competencies in {dname}.",
            "unlock_rules": dom_unlock,
        }
        (dom_dir / "domain.json").write_text(json.dumps(domain_obj, indent=2), encoding="utf-8")

        sids: List[str] = []
        quiz_checks: List[Dict[str, Any]] = []
        for s_idx in range(10):
            slug = f"skill-{s_idx + 1:02d}"
            sid = f"{did}.{slug}"
            stype = slot_types[s_idx]
            sname = f"{short_name} {stype.replace('_', ' ').title()} {s_idx + 1}"

            if s_idx in (0, 1):
                sk_unlock: Any = None
            elif s_idx in (2, 3):
                sk_unlock = {"type": "skill_min", "skill_id": f"{did}.skill-01", "min_level": 2.0}
            elif s_idx in (4, 5):
                sk_unlock = {
                    "any_of": [
                        {"type": "skill_min", "skill_id": f"{did}.skill-02", "min_level": 2.0},
                        {"type": "skill_min", "skill_id": f"{did}.skill-03", "min_level": 2.0},
                    ]
                }
            elif s_idx in (6, 7):
                sk_unlock = {
                    "all_of": [
                        {"type": "skill_min", "skill_id": f"{did}.skill-04", "min_level": 2.5},
                        {"type": "domain_count", "domain_id": did, "min_level": 2.0, "count": 4},
                    ]
                }
            else:
                sk_unlock = {
                    "all_of": [
                        {"type": "skill_min", "skill_id": f"{did}.skill-06", "min_level": 3.0},
                        {"type": "domain_count", "domain_id": did, "min_level": 2.5, "count": 5},
                    ]
                }

            work_context = (
                [
                    f"Handle live {short_name.lower()} queue item #{s_idx + 1} with peer review",
                    f"Update {short_name.lower()} operational runbook after incident debrief",
                ]
                if stype == "work_activity"
                else []
            )
            skill_obj: Dict[str, Any] = {
                "id": sid,
                "domain_id": did,
                "name": sname,
                "summary": f"Apply {sname} reliably in production security operations.",
                "order": s_idx + 1,
                "skill_type": stype,
                "work_context": work_context,
                "experience_level": _EXPERIENCE_LEVELS[(d_idx + s_idx) % len(_EXPERIENCE_LEVELS)],
                "peer_mentorable": True,
                "unlock_rules": sk_unlock,
                "scale": _sample_scale(sname, stype),
                "resources": _build_resources(sid, sname, d_idx * 10 + s_idx),
            }
            (skills_dir / f"{slug}.json").write_text(json.dumps(skill_obj, indent=2), encoding="utf-8")
            sids.append(sid)
            all_skill_ids.append(sid)
            skill_meta[sid] = skill_obj

            if s_idx < 6:
                quiz_checks.append(
                    {
                        "skill_id": sid,
                        "questions": [
                            {
                                "id": f"{sid}-q{q_i + 1}",
                                "criterion_index": q_i,
                                "critical_safety": q_i == 0,
                                "prompt": f"Scenario {q_i + 1} for {sname}: choose the safest response.",
                                "options": [
                                    {"id": "a", "label": "Follow verified containment runbook", "correct": True},
                                    {"id": "b", "label": "Bypass change control immediately", "correct": False},
                                    {"id": "c", "label": "Ignore alert telemetry", "correct": False},
                                    {"id": "u", "label": "I'm not sure yet", "correct": False, "is_unsure": True},
                                ],
                                "explanation": "Verified containment preserves forensic evidence and prevents outage.",
                            }
                            for q_i in range(3)
                        ],
                    }
                )

        quiz_obj = {
            "schema_version": 2,
            "domain_id": did,
            "title": f"{dname} Knowledge Check",
            "intro": f"Check foundational readiness (up to 2.0) across {dname}.",
            "max_proposed_level": 2.0,
            "skill_checks": quiz_checks,
        }
        (dom_dir / "quiz.json").write_text(json.dumps(quiz_obj, indent=2), encoding="utf-8")
        domain_skill_ids[did] = sids

    return {
        "pack_id": pack_id,
        "domains": CYBER_DOMAINS,
        "domain_skill_ids": domain_skill_ids,
        "all_skill_ids": all_skill_ids,
        "skill_meta": skill_meta,
    }


def seed_scale_fixture(
    conn: Any,
    packs_dir: Path,
    *,
    num_directors: int = 5,
    managers_per_director: int = 6,
    total_users: int = 300,
    mentor_count: int = 45,
    individual_pack_users: int = 30,
    seed: int = 42,
) -> Dict[str, Any]:
    """Seed a deterministic 300-user org, ~6,000+ endorsements, DB packs, and active focus skills."""
    rng = random.Random(seed)
    pack_info = generate_cyber_curriculum_pack(packs_dir)
    all_skill_ids: List[str] = pack_info["all_skill_ids"]
    domain_skill_ids: Dict[str, List[str]] = pack_info["domain_skill_ids"]
    skill_meta: Dict[str, Dict[str, Any]] = pack_info["skill_meta"]

    ring1_domains = [d[0] for d in CYBER_DOMAINS if d[3] == 1]
    ring2_domains = [d[0] for d in CYBER_DOMAINS if d[3] == 2]
    ring3_domains = [d[0] for d in CYBER_DOMAINS if d[3] == 3]

    # Precompute skill hashes once
    skill_hashes = {sid: packs.compute_skill_hash(meta) for sid, meta in skill_meta.items()}

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    exp_iso = (now_dt + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Create org hierarchy: 1 Admin -> 5 Directors -> 30 Managers -> 264 ICs (= 300 users)
    num_managers = num_directors * managers_per_director
    num_ics = max(0, total_users - 1 - num_directors - num_managers)

    admin = org.create_user(
        conn,
        "Org Admin Root",
        email="admin@cyber.example",
        job_title="CISO",
        is_super_admin=True,
        can_author_curricula=True,
    )
    admin_id = int(admin["id"])

    director_ids: List[int] = []
    manager_ids: List[int] = []
    ic_ids: List[int] = []
    manager_to_ics: Dict[int, List[int]] = {}
    user_to_manager: Dict[int, int] = {}

    with db.DB_LOCK:
        with conn:
            for d_i in range(num_directors):
                cur = conn.execute(
                    """
                    INSERT INTO users
                      (display_name, email, job_title, manager_id, is_super_admin,
                       can_author_curricula, mentor_listing_opt_in, celebrations_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, ?, 0, NULL, ?, ?)
                    """,
                    (
                        f"Director {d_i + 1:02d}",
                        f"director{d_i + 1:02d}@cyber.example",
                        "Security Director",
                        admin_id,
                        1 if d_i == 0 else 0,
                        now_iso,
                        now_iso,
                    ),
                )
                did = int(cur.lastrowid)
                director_ids.append(did)
                user_to_manager[did] = admin_id

            for d_i, did in enumerate(director_ids):
                for m_i in range(managers_per_director):
                    m_num = d_i * managers_per_director + m_i + 1
                    cur = conn.execute(
                        """
                        INSERT INTO users
                          (display_name, email, job_title, manager_id, is_super_admin,
                           can_author_curricula, mentor_listing_opt_in, celebrations_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 0, 0, 0, NULL, ?, ?)
                        """,
                        (
                            f"Manager {m_num:02d}",
                            f"manager{m_num:02d}@cyber.example",
                            "Engineering Manager",
                            did,
                            now_iso,
                            now_iso,
                        ),
                    )
                    mid = int(cur.lastrowid)
                    manager_ids.append(mid)
                    manager_to_ics[mid] = []
                    user_to_manager[mid] = did

            for ic_i in range(num_ics):
                mgr_id = manager_ids[ic_i % len(manager_ids)] if manager_ids else admin_id
                cur = conn.execute(
                    """
                    INSERT INTO users
                      (display_name, email, job_title, manager_id, is_super_admin,
                       can_author_curricula, mentor_listing_opt_in, celebrations_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, 0, 0, NULL, ?, ?)
                    """,
                    (
                        f"Engineer {ic_i + 1:03d}",
                        f"eng{ic_i + 1:03d}@cyber.example",
                        rng.choice(["Security Analyst", "SOC Engineer", "Detection Engineer", "Cloud Sec Engineer"]),
                        mgr_id,
                        now_iso,
                        now_iso,
                    ),
                )
                uid = int(cur.lastrowid)
                ic_ids.append(uid)
                if mgr_id in manager_to_ics:
                    manager_to_ics[mgr_id].append(uid)
                user_to_manager[uid] = mgr_id

    all_user_ids = [admin_id] + director_ids + manager_ids + ic_ids

    # Pick ~45 opted-in L4 mentors (mix of managers and senior ICs)
    mentor_pool = manager_ids[:10] + ic_ids[: max(0, mentor_count - min(10, len(manager_ids)))]
    mentor_ids = mentor_pool[:mentor_count]
    mentor_set = set(mentor_ids)

    # 2. Seed ~6,000+ active endorsements + active focus skills + pending sign-off requests
    endorsement_rows: List[Tuple[int, str, int, int, str, str, Optional[str]]] = []
    active_skill_rows: List[Tuple[int, str, str]] = []
    signoff_rows: List[Tuple[int, str, int, int, str, str, str]] = []

    mentor_focus_skills = [domain_skill_ids[d][0] for d in ring1_domains] + [
        domain_skill_ids[d][1] for d in ring1_domains
    ] + [domain_skill_ids[d][2] for d in ring1_domains]

    def _ts(days_ago: int) -> str:
        return (now_dt - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

    for u_idx, uid in enumerate(all_user_ids):
        approver_id = user_to_manager.get(uid, admin_id)
        authority = "line" if uid != admin_id else "guide"
        if uid == admin_id:
            approver_id = director_ids[0] if director_ids else admin_id

        # Give everyone Ring 1 foundation endorsements (20-26 skills -> ~6,500+ rows across 300 users)
        is_mentor = uid in mentor_set
        r1_base_level = 6 if is_mentor else rng.choice([4, 5, 6])

        # Every user gets first 3-4 skills across all 5 Ring 1 domains (15-20 skills)
        for d_idx, did in enumerate(ring1_domains):
            sids = domain_skill_ids[did]
            depth = 6 if is_mentor else rng.randint(3, 5)
            for s_pos in range(depth):
                sid = sids[s_pos]
                lvl_x2 = r1_base_level if s_pos < 2 else rng.choice([4, 5, 6])
                if is_mentor and s_pos < 3 and (u_idx + d_idx + s_pos) % 2 == 0:
                    lvl_x2 = 8  # Active unlocked 4.0!
                endorsement_rows.append(
                    (uid, sid, lvl_x2, approver_id, authority, _ts(rng.randint(5, 180)), skill_hashes[sid])
                )

        # Guarantee opted-in mentors have unlocked 4.0 on at least 4 shared Ring 1 skills
        if is_mentor:
            for m_sk_idx in range(4):
                sid = mentor_focus_skills[(u_idx + m_sk_idx) % len(mentor_focus_skills)]
                endorsement_rows.append(
                    (uid, sid, 8, approver_id, authority, _ts(rng.randint(2, 60)), skill_hashes[sid])
                )
            # Also give mentors Ring 2 progress
            for did in ring2_domains[:3]:
                for sid in domain_skill_ids[did][:3]:
                    endorsement_rows.append(
                        (uid, sid, rng.choice([6, 8]), approver_id, authority, _ts(rng.randint(2, 90)), skill_hashes[sid])
                    )
        elif u_idx % 3 == 0:
            # A third of non-mentors also have Ring 2 progress
            did = ring2_domains[u_idx % len(ring2_domains)]
            for sid in domain_skill_ids[did][:4]:
                endorsement_rows.append(
                    (uid, sid, rng.choice([4, 5, 6]), approver_id, authority, _ts(rng.randint(3, 120)), skill_hashes[sid])
                )

        # Pin 3 active focus skills per user
        focus_candidates = [
            domain_skill_ids[ring1_domains[u_idx % len(ring1_domains)]][3],
            domain_skill_ids[ring1_domains[(u_idx + 1) % len(ring1_domains)]][4],
            domain_skill_ids[ring2_domains[u_idx % len(ring2_domains)]][0],
        ]
        for fsid in focus_candidates:
            active_skill_rows.append((uid, fsid, now_iso))

    # Pending sign-off requests: ~60 across ICs to their managers or opted-in mentors
    for idx, uid in enumerate(ic_ids[:60]):
        target_sid = mentor_focus_skills[idx % len(mentor_focus_skills)]
        if idx % 2 == 0:
            approver = user_to_manager[uid]
            target_x2 = 6
        else:
            approver = mentor_ids[idx % len(mentor_ids)] if mentor_ids else user_to_manager[uid]
            if approver == uid:
                approver = user_to_manager[uid]
            target_x2 = 6
        signoff_rows.append((uid, target_sid, target_x2, approver, "pending", now_iso, exp_iso))

    with db.DB_LOCK:
        with conn:
            if mentor_ids:
                placeholders = ",".join("?" for _ in mentor_ids)
                conn.execute(
                    f"UPDATE users SET mentor_listing_opt_in = 1 WHERE id IN ({placeholders})",
                    tuple(mentor_ids),
                )
            conn.executemany(
                """
                INSERT INTO endorsements
                  (learner_id, skill_id, level_x2, approver_id, approver_authority, created_at, revoked_by_batch_id, skill_hash)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                endorsement_rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO active_skills (user_id, skill_id, pinned_at) VALUES (?, ?, ?)",
                active_skill_rows,
            )
            conn.executemany(
                """
                INSERT INTO signoff_requests
                  (learner_id, skill_id, target_level_x2, approver_id, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                signoff_rows,
            )

    # 3. Create 1 shared_db pack assigned to Director 1's subtree
    admin_fresh = org.get_user_by_id(conn, admin_id)
    dir1_id = director_ids[0] if director_ids else admin_id
    shared_pack = db_packs.create_db_pack(
        conn,
        admin_fresh,
        {
            "pack_id": "soc-team-playbook",
            "scope": "shared_db",
            "name": "SOC Team Custom Playbook",
            "description": "Subtree-assigned shared DB pack for Director 1 org.",
            "tree_id": "cyber-curriculum",
            "tree_name": "CyberCurriculum",
        },
    )
    rev = shared_pack["revision"]
    res = db_packs.upsert_db_pack_entity(
        conn,
        admin_fresh,
        "soc-team-playbook",
        "domain",
        "soc-custom-ops",
        {
            "id": "soc-custom-ops",
            "name": "SOC Custom Operations",
            "short_name": "SOC Custom",
            "ring": 1,
            "order": 99,
            "icon": "shield",
            "description": "Internal SOC team playbooks.",
            "unlock_rules": None,
        },
        expected_revision=rev,
    )
    rev = res["revision"]
    for sk_i in range(4):
        sid = f"soc-custom-ops.playbook-{sk_i + 1}"
        res = db_packs.upsert_db_pack_entity(
            conn,
            admin_fresh,
            "soc-team-playbook",
            "skill",
            sid,
            {
                "id": sid,
                "domain_id": "soc-custom-ops",
                "name": f"SOC Playbook Drill {sk_i + 1}",
                "summary": "Execute team-specific SOC escalation playbook.",
                "order": sk_i + 1,
                "skill_type": "work_activity",
                "work_context": ["Run weekly tabletop drill with shift lead"],
                "peer_mentorable": True,
                "unlock_rules": None,
                "scale": _sample_scale(f"SOC Playbook Drill {sk_i + 1}", "work_activity"),
                "resources": [],
            },
            expected_revision=rev,
        )
        rev = res["revision"]

    db_packs.create_assignment(
        conn,
        admin_fresh,
        "soc-team-playbook",
        target_type="subtree",
        target_user_id=dir1_id,
    )

    # 4. Create 30 individual (`ind-*`) bespoke tracks across 30 users (1-2 skills each)
    ind_target_users = ic_ids[:individual_pack_users]
    for i_idx, uid in enumerate(ind_target_users):
        p_res = db_packs.create_db_pack(
            conn,
            admin_fresh,
            {
                "pack_id": f"ind-u{uid}-plan",
                "scope": "individual",
                "owner_user_id": uid,
                "name": f"Growth Track {i_idx + 1}",
                "description": "Bespoke 1-on-1 growth track.",
                "tree_id": f"ind-u{uid}-plan",
                "tree_name": f"Growth Track {i_idx + 1}",
            },
        )
        irev = p_res["revision"]
        ind_dom = f"ind-dom-u{uid}"
        r = db_packs.upsert_db_pack_entity(
            conn,
            admin_fresh,
            p_res["pack_id"],
            "domain",
            ind_dom,
            {
                "id": ind_dom,
                "name": f"Focus Track {i_idx + 1}",
                "short_name": f"Track {i_idx + 1}",
                "ring": 1,
                "order": 1,
                "icon": "target",
                "description": "Individual growth domain.",
                "unlock_rules": None,
            },
            expected_revision=irev,
        )
        irev = r["revision"]
        n_skills = 1 + (i_idx % 2)
        for k in range(n_skills):
            ind_sid = f"{ind_dom}.goal-{k + 1}"
            r = db_packs.upsert_db_pack_entity(
                conn,
                admin_fresh,
                p_res["pack_id"],
                "skill",
                ind_sid,
                {
                    "id": ind_sid,
                    "domain_id": ind_dom,
                    "name": f"Bespoke Goal {k + 1}",
                    "summary": "Targeted role capability milestone.",
                    "order": k + 1,
                    "skill_type": "work_activity",
                    "work_context": ["Review progress during bi-weekly 1-on-1"],
                    "peer_mentorable": False,
                    "unlock_rules": None,
                    "scale": _sample_scale(f"Bespoke Goal {k + 1}", "work_activity"),
                    "resources": [],
                },
                expected_revision=irev,
            )
            irev = r["revision"]

    return {
        "pack_info": pack_info,
        "admin_id": admin_id,
        "director_ids": director_ids,
        "manager_ids": manager_ids,
        "ic_ids": ic_ids,
        "manager_to_ics": manager_to_ics,
        "mentor_ids": mentor_ids,
        "ind_user_ids": ind_target_users,
        "mentor_focus_skills": mentor_focus_skills,
        "endorsement_count": len(endorsement_rows),
        "user_count": len(all_user_ids),
    }


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


def summarize_samples(samples_ms: List[float]) -> Dict[str, float]:
    s = sorted(samples_ms)
    return {
        "n": float(len(s)),
        "p50": _percentile(s, 50.0),
        "p95": _percentile(s, 95.0),
        "p99": _percentile(s, 99.0),
        "max": s[-1] if s else 0.0,
        "mean": (sum(s) / len(s)) if s else 0.0,
    }


def _clear_all_caches() -> None:
    packs.clear_catalog_cache()
    try:
        from lc_engine import perf_cache

        perf_cache.clear_caches()
    except ImportError:
        pass


def run_benchmark(
    *,
    encrypted: bool = True,
    samples: int = 60,
    cold_samples: int = 10,
    seed: int = 42,
    verbose: bool = True,
) -> Dict[str, Dict[str, float]]:
    with tempfile.TemporaryDirectory(prefix="wc_bench_") as td:
        tmp = Path(td)
        packs_dir = tmp / "packs"
        packs_dir.mkdir()
        db_dir = tmp / "data"
        db_dir.mkdir()
        db_path = db_dir / ("bench_enc.db" if encrypted else "bench_plain.db")

        key_file: Optional[Path] = None
        if encrypted:
            secrets_dir = tmp / "secrets"
            secrets_dir.mkdir()
            key_file = secrets_dir / "bench.key"
            key_file.write_text(secrets.token_hex(32) + "\n", encoding="utf-8")
            os.chmod(key_file, 0o600)

        t_setup = time.perf_counter()
        conn = db.init_db(
            db.get_connection(
                db_path,
                key_file=key_file,
                require_encryption=encrypted,
            )
        )
        try:
            fx = seed_scale_fixture(conn, packs_dir, seed=seed)
            setup_s = time.perf_counter() - t_setup

            # Validate generated catalog structure once
            sample_cat = db_packs.catalog_for(conn, fx["ic_ids"][0], packs_dir=packs_dir)
            n_domains = len(sample_cat["domains"])
            n_skills = len(sample_cat["skills"])

            if verbose:
                mode_str = "SQLCipher AES-256" if db.is_connection_encrypted(conn) else "SQLite plaintext"
                print(
                    f"=== WorkCurriculum Scale Benchmark ({mode_str}) ===\n"
                    f"Fixture: {fx['user_count']} users (1 admin, {len(fx['director_ids'])} directors, "
                    f"{len(fx['manager_ids'])} managers, {len(fx['ic_ids'])} ICs), "
                    f"{len(fx['mentor_ids'])} opted-in L4 mentors, {fx['endorsement_count']} endorsements, "
                    f"1 shared_db subtree pack, {len(fx['ind_user_ids'])} individual packs\n"
                    f"Catalog (sample IC): {n_domains} domains, {n_skills} skills "
                    f"(setup took {setup_s:.2f}s)\n"
                )

            # Pick deterministic rotating test targets (covering users with/without shared_db & ind-* packs)
            ic_targets = [
                fx["ic_ids"][i % len(fx["ic_ids"])] for i in range(samples)
            ]
            # Ensure mix of users in Director 1 subtree, users with individual packs, and plain ICs
            mgr_ids = fx["manager_ids"]
            mgr_users = {mid: org.get_user_by_id(conn, mid) for mid in mgr_ids}
            ic_users = {uid: org.get_user_by_id(conn, uid) for uid in set(ic_targets)}
            mentor_skills = fx["mentor_focus_skills"]

            results: Dict[str, Dict[str, float]] = {}

            # 1. catalog_for (cold)
            cold_ms: List[float] = []
            for i in range(cold_samples):
                _clear_all_caches()
                uid = ic_targets[i % len(ic_targets)]
                t0 = time.perf_counter()
                db_packs.catalog_for(conn, uid, packs_dir=packs_dir)
                cold_ms.append((time.perf_counter() - t0) * 1000.0)
            results["catalog_for (cold)"] = summarize_samples(cold_ms)

            # Warm caches once
            db_packs.catalog_for(conn, ic_targets[0], packs_dir=packs_dir)

            # 2. catalog_for (warm)
            warm_ms: List[float] = []
            for i in range(samples):
                uid = ic_targets[i]
                t0 = time.perf_counter()
                db_packs.catalog_for(conn, uid, packs_dir=packs_dir)
                warm_ms.append((time.perf_counter() - t0) * 1000.0)
            results["catalog_for (warm)"] = summarize_samples(warm_ms)

            # 3. build_learner_state (self GET /api/state)
            self_state_ms: List[float] = []
            for i in range(samples):
                uid = ic_targets[i]
                viewer = ic_users[uid]
                t0 = time.perf_counter()
                cat = db_packs.catalog_for(conn, uid, packs_dir=packs_dir)
                ledger.build_learner_state(conn, uid, cat, viewer=viewer, include_approvers=True)
                self_state_ms.append((time.perf_counter() - t0) * 1000.0)
            results["build_learner_state (self)"] = summarize_samples(self_state_ms)

            # 4. build_learner_state (manager GET /api/state?learner_id=...)
            mgr_state_ms: List[float] = []
            for i in range(samples):
                mid = mgr_ids[i % len(mgr_ids)]
                reports = fx["manager_to_ics"][mid]
                rid = reports[i % len(reports)]
                viewer = mgr_users[mid]
                t0 = time.perf_counter()
                cat = db_packs.catalog_for(conn, rid, packs_dir=packs_dir)
                ledger.build_learner_state(conn, rid, cat, viewer=viewer, include_approvers=True)
                mgr_state_ms.append((time.perf_counter() - t0) * 1000.0)
            results["build_learner_state (manager)"] = summarize_samples(mgr_state_ms)

            # 5. build_team_view (GET /api/team?root=...)
            team_ms: List[float] = []
            for i in range(samples):
                mid = mgr_ids[i % len(mgr_ids)]
                viewer = mgr_users[mid]
                t0 = time.perf_counter()
                root_cat = db_packs.catalog_for(conn, mid, packs_dir=packs_dir)
                ledger.build_team_view(
                    conn,
                    viewer,
                    mid,
                    root_cat,
                    catalog_resolver=lambda sid: db_packs.catalog_for(conn, sid, packs_dir=packs_dir),
                )
                team_ms.append((time.perf_counter() - t0) * 1000.0)
            results["build_team_view (manager)"] = summarize_samples(team_ms)

            # 6. search_people(scope='mentors')
            mentors_ms: List[float] = []
            for i in range(samples):
                uid = ic_targets[i]
                viewer = ic_users[uid]
                sk_id = mentor_skills[i % len(mentor_skills)]
                t0 = time.perf_counter()
                cat = db_packs.catalog_for(conn, uid, packs_dir=packs_dir)
                ledger.search_people(conn, viewer, "", scope="mentors", skill_id=sk_id, catalog=cat)
                mentors_ms.append((time.perf_counter() - t0) * 1000.0)
            results["search_people (mentors)"] = summarize_samples(mentors_ms)

            if verbose:
                header = f"{'Endpoint / Operation':<34} {'p50 (ms)':>10} {'p95 (ms)':>10} {'p99 (ms)':>10} {'max (ms)':>10}"
                print(header)
                print("-" * len(header))
                for name, stats in results.items():
                    print(
                        f"{name:<34} {stats['p50']:>10.2f} {stats['p95']:>10.2f} "
                        f"{stats['p99']:>10.2f} {stats['max']:>10.2f}"
                    )
                print()

            return results
        finally:
            conn.close()
            _clear_all_caches()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="WorkCurriculum 300-user x CyberCurriculum benchmark")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--encrypted",
        action="store_true",
        help="Use SQLCipher AES-256 encrypted DB (default when sqlcipher3 is installed)",
    )
    mode.add_argument(
        "--plaintext",
        action="store_true",
        help="Use plaintext SQLite DB",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=60,
        help="Measured iterations per benchmark path (default: 60)",
    )
    parser.add_argument(
        "--cold-samples",
        type=int,
        default=10,
        help="Cold catalog_for iterations (default: 10)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic PRNG seed (default: 42)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON summary after the table",
    )
    args = parser.parse_args(argv)

    has_sqlcipher = crypto.has_sqlcipher()
    if args.plaintext:
        use_encrypted = False
    elif args.encrypted:
        if not has_sqlcipher:
            print("ERROR: --encrypted requested but sqlcipher3 is not installed.", file=sys.stderr)
            return 2
        use_encrypted = True
    else:
        use_encrypted = has_sqlcipher

    res = run_benchmark(
        encrypted=use_encrypted,
        samples=max(1, args.samples),
        cold_samples=max(1, args.cold_samples),
        seed=args.seed,
        verbose=True,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
