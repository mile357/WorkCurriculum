"""Comprehensive M4 tests: encrypted DB-stored packs, immutable `ind-*` clones, EPA `work_activity`,
resource allowlist, partial quiz coverage, `endorsements.skill_hash` / `rubric_changed`,
post-archival purge of individual packs, and SQLCipher encrypted round-trip."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server
from lc_engine import authz, crypto, db, db_packs, graph, icons, ledger, org, packs
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError


def _sample_scale(c2="Explains core triage workflow.", c3="Executes triage cleanly on real alerts.", c4="Improves team triage runbook and mentors peers."):
    return {
        "2.0": {"label": "Foundations", "criteria": [c2, "Identifies escalation thresholds.", "Documents findings clearly."]},
        "3.0": {"label": "Entrusted", "criteria": [c3, "Closes alerts with accurate root cause."]},
        "4.0": {"label": "Advanced", "criteria": [c4]},
    }


def _sample_v2_questions(prefix: str, count: int = 3):
    qs = []
    for i in range(count):
        qs.append(
            {
                "id": f"{prefix}-q{i+1}",
                "criterion_index": i,
                "critical_safety": i == 0,
                "prompt": f"Scenario question {i+1} for {prefix}?",
                "options": [
                    {"id": "a", "label": "Follow documented escalation step", "correct": True},
                    {"id": "b", "label": "Ignore the alert completely", "correct": False},
                    {"id": "c", "label": "Reboot production blindly", "correct": False},
                    {"id": "u", "label": "I'm not sure yet", "correct": False, "is_unsure": True},
                ],
                "explanation": "Following the documented step prevents escalation delays and data loss.",
            }
        )
    return qs


def _write_minimal_fs_pack(base_dir: Path) -> None:
    pdir = base_dir / "core-test"
    sdir = pdir / "domains" / "eng-core" / "skills"
    sdir.mkdir(parents=True, exist_ok=True)
    (pdir / "pack.json").write_text(
        json.dumps(
            {
                "id": "core-test",
                "name": "Core Test Pack",
                "version": "1.0.0",
                "description": "Minimal filesystem pack for M4 tests.",
                "tree_id": "work-core",
                "tree_name": "Work Core",
            }
        ),
        encoding="utf-8",
    )
    (pdir / "domains" / "eng-core" / "domain.json").write_text(
        json.dumps(
            {
                "id": "eng-core",
                "name": "Engineering Core",
                "short_name": "Eng Core",
                "ring": 1,
                "order": 1,
                "icon": "circle",
                "description": "Core engineering capabilities.",
                "unlock_rules": None,
            }
        ),
        encoding="utf-8",
    )
    (sdir / "incident-triage.json").write_text(
        json.dumps(
            {
                "id": "eng-core.incident-triage",
                "domain_id": "eng-core",
                "name": "Incident Triage",
                "summary": "Triage incoming alerts using the team runbook.",
                "order": 1,
                "skill_type": "work_activity",
                "work_context": [
                    "Handle low-severity triage queue alerts with peer review",
                    "Draft initial timeline updates during active incidents",
                ],
                "experience_level": "practitioner",
                "peer_mentorable": True,
                "unlock_rules": None,
                "scale": _sample_scale(),
                "resources": [
                    {
                        "title": "Internal Triage Runbook",
                        "type": "runbook",
                        "author_or_source": "SRE Team",
                        "experience_level": "practitioner",
                        "covers_levels": ["2.0", "3.0"],
                        "duration_or_scope": "15-minute read",
                        "notes": "Step-by-step alert triage checklist.",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


class TestM4DbPacksAndEpa(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.packs_dir = self.tmp / "packs"
        self.packs_dir.mkdir()
        _write_minimal_fs_pack(self.packs_dir)
        packs.clear_catalog_cache()

        self.db_path = self.tmp / "m4.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

        self.admin = org.create_user(self.conn, "Org Admin", is_super_admin=True)
        self.author = org.create_user(self.conn, "Curricula Author", can_author_curricula=True)
        self.vp = org.create_user(self.conn, "VP Ops")
        self.mgr_a = org.create_user(self.conn, "Manager A", manager_id=self.vp["id"])
        self.mgr_b = org.create_user(self.conn, "Manager B", manager_id=self.vp["id"])
        self.alice = org.create_user(self.conn, "Alice", manager_id=self.mgr_a["id"])
        self.bob = org.create_user(self.conn, "Bob", manager_id=self.mgr_a["id"])
        self.carol = org.create_user(self.conn, "Carol", manager_id=self.mgr_b["id"], mentor_listing_opt_in=True)

        # Refresh has_reports
        for attr in ("admin", "author", "vp", "mgr_a", "mgr_b", "alice", "bob", "carol"):
            u = getattr(self, attr)
            setattr(self, attr, org.get_user_by_id(self.conn, u["id"]))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()
        packs.clear_catalog_cache()

    def test_db_packs_assignments_and_catalog_for_strict_isolation(self) -> None:
        # 1. Create shared_db packs for org, subtree (mgr_a), and user (bob)
        org_pack = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "sec-org", "scope": "shared_db", "name": "Org Security", "assign_to": "org"},
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            org_pack["pack_id"],
            "domain",
            "sec-org-dom",
            {
                "name": "Org Security Basics",
                "short_name": "Org Sec",
                "ring": 1,
                "order": 1,
                "description": "Org-wide security fundamentals.",
            },
            expected_revision=1,
            packs_dir=self.packs_dir,
        )

        sub_pack = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "team-a-ops", "scope": "shared_db", "name": "Team A Ops"},
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            sub_pack["pack_id"],
            "domain",
            "team-a-dom",
            {
                "name": "Team A Ops",
                "short_name": "Team A",
                "ring": 1,
                "order": 2,
                "description": "Team A operational skills.",
            },
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        # VP assigns team-a-ops to Mgr A's subtree (covers Mgr A, Alice, Bob; NOT Carol!)
        asg_sub = db_packs.create_assignment(
            self.conn, self.vp, sub_pack["pack_id"], "subtree", self.mgr_a["id"]
        )

        # User-targeted shared_db pack for Bob only
        user_pack = db_packs.create_db_pack(
            self.conn,
            self.admin,
            {"pack_id": "bob-special", "scope": "shared_db", "name": "Bob Special"},
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.admin,
            user_pack["pack_id"],
            "domain",
            "bob-special-dom",
            {
                "name": "Bob Special",
                "short_name": "Special",
                "ring": 1,
                "order": 3,
                "description": "Special assignment.",
            },
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        db_packs.create_assignment(
            self.conn, self.mgr_a, user_pack["pack_id"], "user", self.bob["id"]
        )

        # Individual pack for Alice ONLY
        ind_pack = db_packs.create_db_pack(
            self.conn,
            self.mgr_a,
            {
                "pack_id": "alice-track",  # auto-namespaced to ind-u{alice_id}-alice-track
                "scope": "individual",
                "owner_user_id": self.alice["id"],
                "name": "Alice Growth Plan",
            },
        )
        self.assertEqual(ind_pack["pack_id"], f"ind-u{self.alice['id']}-alice-track")
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.mgr_a,
            ind_pack["pack_id"],
            "domain",
            "ind-alice-dom",
            {
                "name": "Alice Focus",
                "short_name": "Focus",
                "ring": 1,
                "order": 1,
                "description": "Tailored domain for Alice.",
            },
            expected_revision=1,
            packs_dir=self.packs_dir,
        )

        # Verify strict per-subject catalog_for resolution
        cat_alice = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        cat_bob = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        cat_carol = db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)
        cat_author = db_packs.catalog_for(self.conn, self.author["id"], packs_dir=self.packs_dir)

        self.assertIn("sec-org-dom", cat_alice["domains"])
        self.assertIn("team-a-dom", cat_alice["domains"])
        self.assertIn("ind-alice-dom", cat_alice["domains"])
        self.assertNotIn("bob-special-dom", cat_alice["domains"])

        self.assertIn("sec-org-dom", cat_bob["domains"])
        self.assertIn("team-a-dom", cat_bob["domains"])
        self.assertIn("bob-special-dom", cat_bob["domains"])
        self.assertNotIn("ind-alice-dom", cat_bob["domains"])  # ZERO leakage of Alice's individual pack!

        self.assertIn("sec-org-dom", cat_carol["domains"])
        self.assertNotIn("team-a-dom", cat_carol["domains"])
        self.assertNotIn("ind-alice-dom", cat_carol["domains"])

        self.assertNotIn("ind-alice-dom", cat_author["domains"])

        # Revoking subtree assignment removes team-a-dom from Alice & Bob immediately
        db_packs.revoke_assignment(self.conn, self.vp, asg_sub["id"])
        cat_alice_after = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertNotIn("team-a-dom", cat_alice_after["domains"])

    def test_immutable_ind_clone_blocks_peer_endorsement_and_mentor_search(self) -> None:
        # Carol holds unlocked 4.0 on core skill eng-core.incident-triage
        base_cat = db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)
        ledger.grant_endorsement(
            self.conn, self.carol["id"], "eng-core.incident-triage", 4.0, self.admin["id"], base_cat
        )

        # Mgr A clones eng-core.incident-triage into Alice's individual pack with custom work_context
        cloned = db_packs.clone_skill_to_individual_pack(
            self.conn,
            self.mgr_a,
            owner_user_id=self.alice["id"],
            source_skill_id="eng-core.incident-triage",
            overrides={
                "name": "Alice Custom Incident Triage",
                "work_context": ["Lead shadow triage on Billing Service P2s"],
            },
            packs_dir=self.packs_dir,
        )
        cloned_sid = cloned["skill"]["id"]
        self.assertTrue(cloned_sid.startswith(f"ind-u{self.alice['id']}-"))
        self.assertFalse(cloned["skill"]["peer_mentorable"])
        self.assertEqual(cloned["skill"]["cloned_from_skill_id"], "eng-core.incident-triage")

        # Source skill in filesystem catalog is 100% untouched
        cat_bob = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        self.assertEqual(cat_bob["skills"]["eng-core.incident-triage"]["name"], "Incident Triage")
        self.assertNotIn(cloned_sid, cat_bob["skills"])

        # Alice's catalog has the cloned skill with peer_mentorable=False, is_individual=True
        cat_alice = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertIn(cloned_sid, cat_alice["skills"])
        self.assertFalse(cat_alice["skills"][cloned_sid]["peer_mentorable"])
        self.assertTrue(cat_alice["skills"][cloned_sid]["is_individual"])

        # Even if Carol were somehow given L4 on cloned_sid, peer endorsement & mentor search MUST be strictly blocked!
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO endorsements (learner_id, skill_id, level_x2, approver_id, approver_authority, created_at)
                VALUES (?, ?, 8, ?, 'guide', ?)
                """,
                (self.carol["id"], cloned_sid, self.admin["id"], db.utc_now_iso()),
            )
        allowed, _, reason = authz.can_endorse(
            self.conn, self.carol, self.alice["id"], cloned_sid, 6, cat_alice, via_signoff_request=True
        )
        self.assertFalse(allowed)
        self.assertIn("Peer sign-off is not enabled", reason)

        # Mentor search returns [] for ind-* cloned skill, while returning Carol for the shared source skill
        mentors_ind = ledger.search_people(
            self.conn, self.alice, query="", scope="mentors", skill_id=cloned_sid, catalog=cat_alice
        )
        self.assertEqual(mentors_ind, [])
        mentors_shared = ledger.search_people(
            self.conn, self.alice, query="", scope="mentors", skill_id="eng-core.incident-triage", catalog=cat_alice
        )
        self.assertEqual([m["id"] for m in mentors_shared], [self.carol["id"]])

        # State approval chips for cloned_sid contain ONLY line chain (Mgr A, VP), zero peer mentors
        st_alice = ledger.build_learner_state(self.conn, self.alice["id"], cat_alice, viewer=self.alice)
        sk_state = next(s for s in st_alice["skills"] if s["id"] == cloned_sid)
        self.assertFalse(sk_state["peer_mentorable"])
        self.assertTrue(sk_state["is_individual"])
        self.assertEqual(sk_state["cloned_from_skill_id"], "eng-core.incident-triage")
        self.assertTrue(all(c["relation"] == "line" for c in sk_state["approval"]["chips"]))
        self.assertNotIn(self.carol["id"], {c["id"] for c in sk_state["approval"]["chips"]})

        # Mgr A CAN endorse Alice on cloned_sid unilaterally
        end = ledger.grant_endorsement(
            self.conn, self.alice["id"], cloned_sid, 3.0, self.mgr_a["id"], cat_alice
        )
        self.assertEqual(end["approver_authority"], "line")

    def test_optimistic_concurrency_409_with_current_revision(self) -> None:
        pack = db_packs.create_db_pack(
            self.conn, self.author, {"pack_id": "conc-pack", "scope": "shared_db", "name": "V1"}
        )
        self.assertEqual(pack["revision"], 1)

        updated = db_packs.update_db_pack(
            self.conn, self.author, "conc-pack", {"name": "V2"}, expected_revision=1
        )
        self.assertEqual(updated["revision"], 2)

        # Stale revision 1 raises RevisionConflictError (409) with current_revision=2
        with self.assertRaises(db_packs.RevisionConflictError) as ctx:
            db_packs.update_db_pack(
                self.conn, self.author, "conc-pack", {"name": "Stale"}, expected_revision=1
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.current_revision, 2)
        self.assertEqual(ctx.exception.payload["current_revision"], 2)

        # Stale revision on entity upsert also raises 409 with current_revision=2
        with self.assertRaises(db_packs.RevisionConflictError) as ctx2:
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                "conc-pack",
                "domain",
                "conc-dom",
                {"name": "D", "short_name": "D", "ring": 1, "order": 1, "description": "Desc"},
                expected_revision=1,
            )
        self.assertEqual(ctx2.exception.current_revision, 2)

        # Stale revision on delete raises 409
        with self.assertRaises(db_packs.RevisionConflictError) as ctx3:
            db_packs.delete_db_pack(self.conn, self.author, "conc-pack", expected_revision=1)
        self.assertEqual(ctx3.exception.current_revision, 2)

    def test_import_validate_preview_commit_and_svg_sanitization(self) -> None:
        valid_bundle = {
            "scope": "shared_db",
            "assign_to": "org",
            "commit": False,
            "bundle": {
                "pack": {
                    "id": "cyber-ops",
                    "name": "Cyber Operations",
                    "version": "1.0.0",
                    "description": "Workplace security operations track.",
                    "tree_id": "cyber-ops",
                    "tree_name": "Cyber Operations",
                },
                "domains": [
                    {
                        "id": "soc-triage",
                        "name": "SOC Triage",
                        "short_name": "SOC",
                        "ring": 1,
                        "order": 1,
                        "description": "Alert triage & escalation.",
                    }
                ],
                "skills": [
                    {
                        "id": "soc-triage.phishing-review",
                        "domain_id": "soc-triage",
                        "name": "Phishing Review",
                        "summary": "Analyze reported phishing emails and contain compromised links.",
                        "order": 1,
                        "skill_type": "work_activity",
                        "work_context": ["Review employee-reported suspicious emails during shift"],
                        "experience_level": "foundational",
                        "scale": _sample_scale(),
                    },
                    {
                        "id": "soc-triage.alert-escalation",
                        "domain_id": "soc-triage",
                        "name": "Alert Escalation",
                        "summary": "Escalate confirmed threats to incident command cleanly.",
                        "order": 2,
                        "skill_type": "capability",
                        "scale": _sample_scale(),
                    },
                ],
                # Partial quiz covering only 1 of 2 skills (allowed via partial_coverage: true)
                "quizzes": [
                    {
                        "schema_version": 2,
                        "domain_id": "soc-triage",
                        "title": "SOC Foundations Check",
                        "max_level": 2.0,
                        "partial_coverage": True,
                        "skill_checks": [
                            {
                                "skill_id": "soc-triage.phishing-review",
                                "questions": _sample_v2_questions("phish", 3),
                            }
                        ],
                    }
                ],
                "icons": {
                    "shield-ops": '<svg viewBox="0 0 24 24"><path d="M12 2L4 5v6c0 5 3.5 9.5 8 11 4.5-1.5 8-6 8-11V5l-8-3z"/></svg>'
                },
            },
        }

        # 1. Dry-run preview (`commit: false`) makes ZERO DB writes
        prev = db_packs.validate_and_import_bundle(
            self.conn, self.author, valid_bundle, packs_dir=self.packs_dir
        )
        self.assertTrue(prev["valid"])
        self.assertFalse(prev["committed"])
        self.assertEqual(prev["errors"], [])
        self.assertEqual(prev["preview"]["action"], "create")
        self.assertEqual(prev["preview"]["work_activity_count"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM db_packs").fetchone()[0], 0)

        # 2. Atomic commit (`commit: true`) writes pack, entities, icons, and org assignment
        commit_body = dict(valid_bundle, commit=True)
        committed = db_packs.validate_and_import_bundle(
            self.conn, self.author, commit_body, packs_dir=self.packs_dir
        )
        self.assertTrue(committed["valid"])
        self.assertTrue(committed["committed"])
        self.assertEqual(committed["revision"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM db_packs").fetchone()[0], 1)

        cat = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertIn("soc-triage.phishing-review", cat["skills"])
        self.assertIn("shield-ops", cat["icons"])

        # 3. Updating existing pack with stale/missing expected_revision returns 409 Conflict
        with self.assertRaises(db_packs.RevisionConflictError) as ctx_rev:
            db_packs.validate_and_import_bundle(
                self.conn, self.author, dict(commit_body, expected_revision=99), packs_dir=self.packs_dir
            )
        self.assertEqual(ctx_rev.exception.current_revision, 1)

        # Updating with matching expected_revision=1 bumps to revision 2
        updated = db_packs.validate_and_import_bundle(
            self.conn, self.author, dict(commit_body, expected_revision=1), packs_dir=self.packs_dir
        )
        self.assertEqual(updated["revision"], 2)

        # 4. Invalid bundle (XSS SVG + missing ind- prefix on individual pack) fails with 400 on commit
        bad_bundle = {
            "scope": "individual",
            "owner_user_id": self.alice["id"],
            "commit": True,
            "bundle": {
                "pack": {"id": "not-ind-prefix", "name": "Bad", "version": "1.0.0"},
                "domains": [],
                "skills": [],
                "icons": {"evil": "<svg><script>alert(1)</script><circle cx='12' cy='12' r='5'/></svg>"},
            },
        }
        with self.assertRaises(db_packs.ImportValidationError) as ctx_bad:
            db_packs.validate_and_import_bundle(
                self.conn, self.mgr_a, bad_bundle, packs_dir=self.packs_dir
            )
        self.assertEqual(ctx_bad.exception.status_code, 400)
        self.assertTrue(any("ind-" in e for e in ctx_bad.exception.errors))
        self.assertTrue(any("forbidden SVG element <script>" in e for e in ctx_bad.exception.errors))

        # 5. Individual import forces peer_mentorable=False and emits warning when input had true
        ind_bundle = {
            "scope": "individual",
            "owner_user_id": self.alice["id"],
            "commit": True,
            "bundle": {
                "pack": {"id": f"ind-u{self.alice['id']}-imp", "name": "Alice Plan", "version": "1.0.0"},
                "domains": [
                    {"id": "ind-alice-d1", "name": "Custom", "short_name": "Cust", "ring": 1, "order": 1, "description": "Desc"}
                ],
                "skills": [
                    {
                        "id": "ind-alice-d1.goal",
                        "domain_id": "ind-alice-d1",
                        "name": "Custom Goal",
                        "summary": "Specific growth skill.",
                        "order": 1,
                        "peer_mentorable": True,
                        "scale": _sample_scale(),
                    }
                ],
            },
        }
        ind_res = db_packs.validate_and_import_bundle(
            self.conn, self.mgr_a, ind_bundle, packs_dir=self.packs_dir
        )
        self.assertTrue(ind_res["committed"])
        self.assertTrue(any("peer_mentorable forced to false" in w for w in ind_res["warnings"]))
        cat_a2 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertFalse(cat_a2["skills"]["ind-alice-d1.goal"]["peer_mentorable"])

    def test_epa_work_context_active_resource_allowlist_and_partial_quiz_rules(self) -> None:
        cat = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)

        # At 1.5 -> work_context_active is False
        ledger.grant_endorsement(
            self.conn, self.alice["id"], "eng-core.incident-triage", 1.5, self.mgr_a["id"], cat
        )
        st_15 = ledger.build_learner_state(self.conn, self.alice["id"], cat, viewer=self.alice)
        sk_15 = next(s for s in st_15["skills"] if s["id"] == "eng-core.incident-triage")
        self.assertEqual(sk_15["skill_type"], "work_activity")
        self.assertEqual(sk_15["experience_level"], "practitioner")
        self.assertFalse(sk_15["work_context_active"])

        # At 2.0 -> work_context_active flips to True!
        ledger.grant_endorsement(
            self.conn, self.alice["id"], "eng-core.incident-triage", 2.0, self.mgr_a["id"], cat
        )
        st_20 = ledger.build_learner_state(self.conn, self.alice["id"], cat, viewer=self.alice)
        sk_20 = next(s for s in st_20["skills"] if s["id"] == "eng-core.incident-triage")
        self.assertTrue(sk_20["work_context_active"])
        self.assertEqual(len(sk_20["work_context"]), 2)

        # Resource validation: omitted URL allowed for runbook/sandbox/internal; http/javascript rejected;
        # WC_INTERNAL_RESOURCE_HOSTS allowlist enforced when set.
        res_valid_no_url = [
            {
                "title": "Internal Wiki",
                "type": "internal",
                "author_or_source": "Platform Eng",
                "experience_level": "all-levels",
                "covers_levels": ["2.0"],
                "duration_or_scope": "10 min",
                "notes": "Located in internal wiki.",
            },
            {
                "title": "Staging Sandbox",
                "type": "sandbox",
                "author_or_source": "Infra",
                "experience_level": "senior",
                "covers_levels": ["3.0"],
                "duration_or_scope": "30 min",
                "notes": "Hands-on lab.",
                "url": "",
            },
        ]
        self.assertEqual(graph.validate_skill_resources(res_valid_no_url, "test"), [])

        res_bad_urls = [
            {
                "title": "HTTP Runbook",
                "type": "runbook",
                "author_or_source": "Ops",
                "experience_level": "foundational",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "Bad scheme.",
                "url": "http://wiki.corp.example/runbook",
            },
            {
                "title": "JS Sandbox",
                "type": "sandbox",
                "author_or_source": "Ops",
                "experience_level": "foundational",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "Bad scheme.",
                "url": "javascript:alert(1)",
            },
            {
                "title": "Missing Band",
                "type": "guide",
                "author_or_source": "Docs",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "No age_band or experience_level.",
                "url": "https://docs.example.org/guide",
            },
        ]
        bad_errs = graph.validate_skill_resources(res_bad_urls, "test")
        self.assertTrue(any("https://" in e and "http://" in e for e in bad_errs))
        self.assertTrue(any("https://" in e and "javascript:" in e for e in bad_errs))
        self.assertTrue(any("experience_level" in e and "age_band" in e for e in bad_errs))

        # WC_INTERNAL_RESOURCE_HOSTS allowlist check
        internal_with_url = [
            {
                "title": "Allowed Corp Wiki",
                "type": "internal",
                "author_or_source": "Sec",
                "experience_level": "practitioner",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "Internal wiki.",
                "url": "https://wiki.corp.example/page",
            },
            {
                "title": "Exact Host Runbook",
                "type": "runbook",
                "author_or_source": "Sec",
                "experience_level": "practitioner",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "Internal runbook.",
                "url": "https://runbooks.internal/triage",
            },
        ]
        disallowed_internal = [
            dict(internal_with_url[0], url="https://evilcorp.example/phish"),
        ]
        with mock.patch.dict(os.environ, {"WC_INTERNAL_RESOURCE_HOSTS": "*.corp.example, runbooks.internal"}):
            self.assertEqual(graph.validate_skill_resources(internal_with_url, "test"), [])
            allow_errs = graph.validate_skill_resources(disallowed_internal, "test")
            self.assertEqual(len(allow_errs), 1)
            self.assertIn("WC_INTERNAL_RESOURCE_HOSTS", allow_errs[0])

        # Partial quiz coverage: accepted with partial_coverage=True, rejected strictly when omitted
        two_skill_cat = {
            "packs": {"p1": {"id": "p1", "name": "P1", "version": "1.0.0"}},
            "domains": {"d1": {"id": "d1", "name": "D1", "short_name": "D1", "ring": 1, "order": 1, "description": "Desc"}},
            "skills": {
                "d1.one": {"id": "d1.one", "domain_id": "d1", "name": "One", "summary": "S1", "order": 1, "scale": _sample_scale()},
                "d1.two": {"id": "d1.two", "domain_id": "d1", "name": "Two", "summary": "S2", "order": 2, "scale": _sample_scale()},
            },
            "quizzes": {
                "d1": {
                    "schema_version": 2,
                    "domain_id": "d1",
                    "title": "Check",
                    "max_level": 2.0,
                    "skill_checks": [{"skill_id": "d1.one", "questions": _sample_v2_questions("one", 3)}],
                }
            },
        }
        strict_errs = graph.validate_catalog(two_skill_cat, strict_v2=True, allow_partial_quiz=False)
        self.assertTrue(any("100% of enabled skills" in e for e in strict_errs))
        self.assertEqual(graph.validate_catalog(two_skill_cat, strict_v2=True, allow_partial_quiz=True), [])

        two_skill_cat["quizzes"]["d1"]["partial_coverage"] = True
        self.assertEqual(graph.validate_catalog(two_skill_cat, strict_v2=True, allow_partial_quiz=False), [])

    def test_endorsement_skill_hash_and_rubric_changed_detection(self) -> None:
        cat = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        expected_hash = packs.compute_skill_hash(cat["skills"]["eng-core.incident-triage"])

        end = ledger.grant_endorsement(
            self.conn, self.alice["id"], "eng-core.incident-triage", 3.0, self.mgr_a["id"], cat
        )
        self.assertEqual(end["skill_hash"], expected_hash)
        db_hash = self.conn.execute(
            "SELECT skill_hash FROM endorsements WHERE id = ?", (end["id"],)
        ).fetchone()[0]
        self.assertEqual(db_hash, expected_hash)

        # Immediately after endorsement, rubric_changed is False
        st1 = ledger.build_learner_state(self.conn, self.alice["id"], cat, viewer=self.alice)
        sk1 = next(s for s in st1["skills"] if s["id"] == "eng-core.incident-triage")
        self.assertEqual(sk1["current_skill_hash"], expected_hash)
        self.assertFalse(sk1["rubric_changed"])

        # After editing the skill's 3.0 criteria via override, rubric_changed flips True!
        packs.save_override(
            self.conn,
            "skill",
            "eng-core.incident-triage",
            "core-test",
            override_data={
                "scale": _sample_scale(c3="Updated stricter incident triage criterion."),
            },
            packs_dir=self.packs_dir,
        )
        cat_updated = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        st2 = ledger.build_learner_state(self.conn, self.alice["id"], cat_updated, viewer=self.alice)
        sk2 = next(s for s in st2["skills"] if s["id"] == "eng-core.incident-triage")
        self.assertNotEqual(sk2["current_skill_hash"], expected_hash)
        self.assertTrue(sk2["rubric_changed"])

    def test_purge_archived_user_deletes_individual_packs_while_keeping_coworker_endorsements(self) -> None:
        cat_bob = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        # Mgr A endorses Bob, and Mgr A also has an individual pack owned by Mgr A (created by VP)
        ledger.grant_endorsement(
            self.conn, self.bob["id"], "eng-core.incident-triage", 3.0, self.mgr_a["id"], cat_bob
        )
        ind_mgr = db_packs.create_db_pack(
            self.conn,
            self.vp,
            {
                "pack_id": f"ind-u{self.mgr_a['id']}-exec",
                "scope": "individual",
                "owner_user_id": self.mgr_a["id"],
                "name": "Mgr A Exec Plan",
            },
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.vp,
            ind_mgr["pack_id"],
            "domain",
            f"ind-u{self.mgr_a['id']}-d",
            {"name": "Leadership", "short_name": "Lead", "ring": 1, "order": 1, "description": "Desc"},
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        # Shared DB pack created by Admin and assigned directly to Mgr A
        shared = db_packs.create_db_pack(
            self.conn,
            self.admin,
            {"pack_id": "mgr-shared", "scope": "shared_db", "name": "Mgr Shared"},
        )
        db_packs.create_assignment(self.conn, self.admin, shared["pack_id"], "user", self.mgr_a["id"])

        # Archive & purge Mgr A
        org.archive_user(self.conn, self.mgr_a["id"], self.admin["id"])
        org.purge_archived_user(self.conn, self.mgr_a["id"], self.admin["id"])

        # Mgr A's individual pack, its entities, and direct assignments are gone
        self.assertIsNone(
            self.conn.execute("SELECT 1 FROM db_packs WHERE pack_id = ?", (ind_mgr["pack_id"],)).fetchone()
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM db_pack_entities WHERE pack_id = ?", (ind_mgr["pack_id"],)).fetchone()[0],
            0,
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM curriculum_assignments WHERE target_user_id = ?", (self.mgr_a["id"],)).fetchone()[0],
            0,
        )
        # Shared DB pack itself survives
        self.assertIsNotNone(
            self.conn.execute("SELECT 1 FROM db_packs WHERE pack_id = ?", (shared["pack_id"],)).fetchone()
        )
        # Bob's endorsement from Mgr A survives with approver_name == "Former member"
        st_bob = ledger.build_learner_state(self.conn, self.bob["id"], cat_bob, viewer=self.bob)
        sk_bob = next(s for s in st_bob["skills"] if s["id"] == "eng-core.incident-triage")
        self.assertEqual(sk_bob["effective_level"], 3.0)
        self.assertIsNone(sk_bob["endorsements"][0]["approver_id"])
        self.assertEqual(sk_bob["endorsements"][0]["approver_name"], "Former member")

    def test_sqlcipher_encrypted_db_roundtrip_with_db_packs(self) -> None:
        if not crypto.has_sqlcipher():
            self.skipTest("sqlcipher3 not installed in this Python interpreter")

        secrets_dir = self.tmp / "secrets"
        secrets_dir.mkdir(mode=0o700)
        key_file = secrets_dir / "db_key"
        key_file.write_text(secrets.token_hex(32), encoding="utf-8")
        key_file.chmod(0o600)

        enc_db_path = self.tmp / "data" / "encrypted_m4.db"
        conn = db.init_db(db_path=enc_db_path, key_file=key_file, require_encryption=True)
        try:
            self.assertTrue(crypto.is_connection_encrypted(conn))
            adm = org.create_user(conn, "Enc Admin", is_super_admin=True)
            emp = org.create_user(conn, "Enc Employee", manager_id=adm["id"])
            res = db_packs.clone_skill_to_individual_pack(
                conn,
                adm,
                owner_user_id=emp["id"],
                source_skill_id="eng-core.incident-triage",
                overrides={"name": "Secret Individual Track Skill"},
                packs_dir=self.packs_dir,
            )
            cloned_sid = res["skill"]["id"]
        finally:
            conn.close()

        # Verify raw DB file on disk is ciphertext (does NOT contain SQLite magic or plaintext skill title)
        raw_bytes = enc_db_path.read_bytes()
        self.assertFalse(raw_bytes.startswith(b"SQLite format 3\x00"))
        self.assertNotIn(b"Secret Individual Track Skill", raw_bytes)

        # Re-open encrypted DB and verify full catalog_for round-trip
        conn2 = db.get_connection(enc_db_path, key_file=key_file, require_encryption=True)
        try:
            cat_emp = db_packs.catalog_for(conn2, emp["id"], packs_dir=self.packs_dir)
            self.assertIn(cloned_sid, cat_emp["skills"])
            self.assertEqual(cat_emp["skills"][cloned_sid]["name"], "Secret Individual Track Skill")
            self.assertFalse(cat_emp["skills"][cloned_sid]["peer_mentorable"])
        finally:
            conn2.close()

    def test_m4_routes_registered_and_409_payload_serialized(self) -> None:
        expected_routes = [
            ("GET", "/api/curricula/db-packs"),
            ("POST", "/api/curricula/db-packs"),
            ("POST", "/api/curricula/db-packs/clone-skill"),
            ("GET", "/api/curricula/db-packs/ind-u1-track"),
            ("PUT", "/api/curricula/db-packs/ind-u1-track"),
            ("DELETE", "/api/curricula/db-packs/ind-u1-track"),
            ("PUT", "/api/curricula/db-packs/ind-u1-track/entities"),
            ("GET", "/api/curricula/assignments"),
            ("POST", "/api/curricula/assignments"),
            ("DELETE", "/api/curricula/assignments/42"),
            ("POST", "/api/curricula/import"),
        ]
        for method, path in expected_routes:
            route, _ = server.resolve_route(method, path)
            self.assertIsNotNone(route, f"Missing route for {method} {path}")

        # Verify _handle_exception serializes current_revision on RevisionConflictError
        captured = {}
        handler = object.__new__(server.WorkCurriculumHandler)
        handler._send_json = lambda status, payload, extra_headers=None: captured.update(
            {"status": status, "payload": payload}
        )
        handler._handle_exception(db_packs.RevisionConflictError("Stale rev", current_revision=7))
        self.assertEqual(captured["status"], 409)
        self.assertEqual(captured["payload"]["current_revision"], 7)
        self.assertIn("Stale rev", captured["payload"]["error"])

    def test_p1_override_blocks_ind_and_db_packs_and_catalog_for_ignores_fs_overrides_on_db(self) -> None:
        # Create an individual pack for Alice and a shared_db pack
        ind_pack = db_packs.create_db_pack(
            self.conn,
            self.mgr_a,
            {"pack_id": f"ind-u{self.alice['id']}-guard", "scope": "individual", "owner_user_id": self.alice["id"], "name": "Alice Guard"},
            packs_dir=self.packs_dir,
        )
        r1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.mgr_a,
            ind_pack["pack_id"],
            "domain",
            "ind-alice-gdom",
            {"name": "Guard Dom", "short_name": "Guard", "ring": 1, "order": 1, "description": "Desc"},
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.mgr_a,
            ind_pack["pack_id"],
            "skill",
            "ind-alice-gdom.s1",
            {
                "domain_id": "ind-alice-gdom",
                "name": "Guard Skill",
                "summary": "Summary.",
                "order": 1,
                "scale": _sample_scale(),
            },
            expected_revision=r1["revision"],
            packs_dir=self.packs_dir,
        )
        shared_pack = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "shared-guard", "scope": "shared_db", "name": "Shared Guard", "assign_to": "org"},
            packs_dir=self.packs_dir,
        )
        sr1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            shared_pack["pack_id"],
            "domain",
            "shared-gdom",
            {"name": "Shared Dom", "short_name": "SDom", "ring": 1, "order": 2, "description": "Desc"},
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            shared_pack["pack_id"],
            "skill",
            "shared-gdom.s1",
            {
                "domain_id": "shared-gdom",
                "name": "Shared Skill",
                "summary": "Summary.",
                "order": 1,
                "scale": _sample_scale(),
            },
            expected_revision=sr1["revision"],
            packs_dir=self.packs_dir,
        )

        # 1. save_override strictly rejects ind-* entity_id and ind-* pack_id with ForbiddenError
        with self.assertRaises(ForbiddenError):
            packs.save_override(
                self.conn, "domain", "ind-alice-gdom", "core-test", disabled=True, packs_dir=self.packs_dir
            )
        with self.assertRaises(ForbiddenError):
            packs.save_override(
                self.conn, "skill", "ind-alice-gdom.s1", "core-test", disabled=True, packs_dir=self.packs_dir
            )
        with self.assertRaises(ForbiddenError):
            packs.save_override(
                self.conn, "skill", "eng-core.incident-triage", "ind-alice-guard", disabled=True, packs_dir=self.packs_dir
            )

        # 2. save_override rejects DB-pack entities (ValidationError) and unknown entities (NotFoundError)
        with self.assertRaises(ValidationError):
            packs.save_override(
                self.conn, "skill", "shared-gdom.s1", "shared-guard", disabled=True, packs_dir=self.packs_dir
            )
        with self.assertRaises(NotFoundError):
            packs.save_override(
                self.conn, "skill", "nonexistent.skill", "core-test", disabled=True, packs_dir=self.packs_dir
            )
        # Mismatched DB pack_id for a real filesystem skill is rejected (P3 #2)
        with self.assertRaises(ValidationError):
            packs.save_override(
                self.conn, "skill", "eng-core.incident-triage", "shared-guard", disabled=True, packs_dir=self.packs_dir
            )

        # 3. Defense-in-depth: even if stale/malicious rows exist directly in curriculum_overrides,
        #    catalog_for NEVER lets filesystem overrides disable DB-pack domains or skills.
        with self.conn:
            for et, eid, pid in (
                ("domain", "ind-alice-gdom", "ind-alice-guard"),
                ("skill", "ind-alice-gdom.s1", "ind-alice-guard"),
                ("domain", "shared-gdom", "shared-guard"),
                ("skill", "shared-gdom.s1", "shared-guard"),
            ):
                self.conn.execute(
                    """
                    INSERT INTO curriculum_overrides
                      (entity_type, entity_id, pack_id, disabled, override_json, base_hash, updated_at)
                    VALUES (?, ?, ?, 1, NULL, NULL, ?)
                    """,
                    (et, eid, pid, db.utc_now_iso()),
                )
        packs.clear_catalog_cache()
        cat_alice = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertIn("ind-alice-gdom", cat_alice["domains"])
        self.assertIn("ind-alice-gdom.s1", cat_alice["skills"])
        self.assertIn("shared-gdom", cat_alice["domains"])
        self.assertIn("shared-gdom.s1", cat_alice["skills"])
        self.assertNotIn("ind-alice-gdom", cat_alice["disabled_domain_ids"])
        self.assertNotIn("ind-alice-gdom.s1", cat_alice["disabled_skill_ids"])
        self.assertNotIn("shared-gdom", cat_alice["disabled_domain_ids"])
        self.assertNotIn("shared-gdom.s1", cat_alice["disabled_skill_ids"])

    def test_p2_fs_pack_shadowing_and_cross_shared_db_collisions_blocked(self) -> None:
        # 1. create_db_pack cannot shadow filesystem pack 'core-test'
        with self.assertRaises(ConflictError):
            db_packs.create_db_pack(
                self.conn,
                self.author,
                {"pack_id": "core-test", "scope": "shared_db", "name": "Shadow Core"},
                packs_dir=self.packs_dir,
            )

        # 2. validate_and_import_bundle cannot shadow filesystem pack 'core-test' or its entities
        shadow_bundle = {
            "scope": "shared_db",
            "commit": True,
            "bundle": {
                "pack": {"id": "core-test", "name": "Shadow Core", "version": "1.0.0"},
                "domains": [
                    {"id": "eng-core", "name": "Fake", "short_name": "Fake", "ring": 1, "order": 1, "description": "Desc"}
                ],
                "skills": [],
            },
        }
        with self.assertRaises(db_packs.ImportValidationError) as ctx_shadow:
            db_packs.validate_and_import_bundle(
                self.conn, self.author, shadow_bundle, packs_dir=self.packs_dir
            )
        self.assertTrue(any("collides with an existing pack" in e for e in ctx_shadow.exception.errors))
        self.assertTrue(any("collides with an existing domain" in e for e in ctx_shadow.exception.errors))

        # 3. Cross-shared_db collisions between two unassigned shared_db packs are rejected
        pack1_bundle = {
            "scope": "shared_db",
            "assign_to": "none",
            "commit": True,
            "bundle": {
                "pack": {"id": "shared-alpha", "name": "Shared Alpha", "version": "1.0.0"},
                "domains": [
                    {"id": "alpha-dom", "name": "Alpha", "short_name": "Alpha", "ring": 1, "order": 1, "description": "Desc"}
                ],
                "skills": [
                    {
                        "id": "alpha-dom.s1",
                        "domain_id": "alpha-dom",
                        "name": "Alpha S1",
                        "summary": "Summary.",
                        "order": 1,
                        "scale": _sample_scale(),
                    }
                ],
            },
        }
        db_packs.validate_and_import_bundle(
            self.conn, self.author, pack1_bundle, packs_dir=self.packs_dir
        )

        # Second shared_db pack reusing alpha-dom / alpha-dom.s1 MUST fail validation & commit
        pack2_bundle = {
            "scope": "shared_db",
            "assign_to": "none",
            "commit": True,
            "bundle": {
                "pack": {"id": "shared-beta", "name": "Shared Beta", "version": "1.0.0"},
                "domains": [
                    {"id": "alpha-dom", "name": "Beta Collide", "short_name": "Beta", "ring": 1, "order": 2, "description": "Desc"}
                ],
                "skills": [
                    {
                        "id": "alpha-dom.s1",
                        "domain_id": "alpha-dom",
                        "name": "Beta S1",
                        "summary": "Summary.",
                        "order": 1,
                        "scale": _sample_scale(),
                    }
                ],
            },
        }
        with self.assertRaises(db_packs.ImportValidationError) as ctx_col:
            db_packs.validate_and_import_bundle(
                self.conn, self.author, pack2_bundle, packs_dir=self.packs_dir
            )
        self.assertTrue(any("collides with an existing domain" in e for e in ctx_col.exception.errors))
        self.assertTrue(any("collides with an existing skill" in e for e in ctx_col.exception.errors))

        # Upserting a colliding domain/skill directly into another shared_db pack also fails
        p_beta = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "shared-beta", "scope": "shared_db", "name": "Shared Beta"},
            packs_dir=self.packs_dir,
        )
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                p_beta["pack_id"],
                "domain",
                "alpha-dom",
                {"name": "Collide", "short_name": "Col", "ring": 1, "order": 1, "description": "Desc"},
                expected_revision=1,
                packs_dir=self.packs_dir,
            )
        # Upserting a quiz onto another pack's domain is also rejected (P3 #1)
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                p_beta["pack_id"],
                "quiz",
                "alpha-dom",
                {
                    "schema_version": 2,
                    "domain_id": "alpha-dom",
                    "title": "Hijack Quiz",
                    "max_level": 2.0,
                    "partial_coverage": True,
                    "skill_checks": [],
                },
                expected_revision=1,
                packs_dir=self.packs_dir,
            )

    def test_p2_upsert_and_clone_validation_hardening(self) -> None:
        sp = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "val-hardening", "scope": "shared_db", "name": "Val Hardening"},
            packs_dir=self.packs_dir,
        )
        # 1. Reject ind-* domain/skill/quiz on shared_db
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "domain",
                "ind-forbidden",
                {"name": "Bad", "short_name": "Bad", "ring": 1, "order": 1, "description": "Desc"},
                expected_revision=1,
                packs_dir=self.packs_dir,
            )
        r1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            sp["pack_id"],
            "domain",
            "val-dom",
            {"name": "Val Dom", "short_name": "Val", "ring": 1, "order": 1, "description": "Desc"},
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "ind-val.s1",
                {"domain_id": "ind-val", "name": "Bad", "summary": "S", "order": 1, "scale": _sample_scale()},
                expected_revision=r1["revision"],
                packs_dir=self.packs_dir,
            )
        # 2. Reject skill whose entity_id does not start with <domain_id>. or whose domain doesn't exist
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "other-dom.s1",
                {"domain_id": "val-dom", "name": "Mismatch", "summary": "S", "order": 1, "scale": _sample_scale()},
                expected_revision=r1["revision"],
                packs_dir=self.packs_dir,
            )
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "missing-dom.s1",
                {"domain_id": "missing-dom", "name": "Missing", "summary": "S", "order": 1, "scale": _sample_scale()},
                expected_revision=r1["revision"],
                packs_dir=self.packs_dir,
            )
        # 3. Reject bad unlock_rules schema and self-referencing / 2-hop cycles on upsert
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "val-dom.s1",
                {
                    "domain_id": "val-dom",
                    "name": "Bad Rule",
                    "summary": "S",
                    "order": 1,
                    "unlock_rules": {"type": "bogus_rule"},
                    "scale": _sample_scale(),
                },
                expected_revision=r1["revision"],
                packs_dir=self.packs_dir,
            )
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "val-dom.s1",
                {
                    "domain_id": "val-dom",
                    "name": "Self Cycle",
                    "summary": "S",
                    "order": 1,
                    "unlock_rules": {"type": "skill_min", "skill_id": "val-dom.s1", "min_level": 2.0},
                    "scale": _sample_scale(),
                },
                expected_revision=r1["revision"],
                packs_dir=self.packs_dir,
            )
        # Create valid s1 -> s2, then try to make s1 depend on s2 (2-hop cycle!)
        r2 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            sp["pack_id"],
            "skill",
            "val-dom.s1",
            {"domain_id": "val-dom", "name": "S1", "summary": "S", "order": 1, "scale": _sample_scale()},
            expected_revision=r1["revision"],
            packs_dir=self.packs_dir,
        )
        r3 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.author,
            sp["pack_id"],
            "skill",
            "val-dom.s2",
            {
                "domain_id": "val-dom",
                "name": "S2",
                "summary": "S",
                "order": 2,
                "unlock_rules": {"type": "skill_min", "skill_id": "val-dom.s1", "min_level": 2.0},
                "scale": _sample_scale(),
            },
            expected_revision=r2["revision"],
            packs_dir=self.packs_dir,
        )
        with self.assertRaises(ValidationError):
            db_packs.upsert_db_pack_entity(
                self.conn,
                self.author,
                sp["pack_id"],
                "skill",
                "val-dom.s1",
                {
                    "domain_id": "val-dom",
                    "name": "S1 Cyclic",
                    "summary": "S",
                    "order": 1,
                    "unlock_rules": {"type": "skill_min", "skill_id": "val-dom.s2", "min_level": 2.0},
                    "scale": _sample_scale(),
                },
                expected_revision=r3["revision"],
                packs_dir=self.packs_dir,
            )
        # 4. clone_skill_to_individual_pack rejects invalid unlock_rules override
        with self.assertRaises(ValidationError):
            db_packs.clone_skill_to_individual_pack(
                self.conn,
                self.mgr_a,
                owner_user_id=self.alice["id"],
                source_skill_id="eng-core.incident-triage",
                overrides={"unlock_rules": {"type": "skill_min", "skill_id": "does.not.exist", "min_level": 2.0}},
                packs_dir=self.packs_dir,
            )

    def test_p2_svg_group_depth_and_resource_url_hardening(self) -> None:
        # Depth 32 succeeds, depth 33 raises ValueError
        svg_32 = "<svg viewBox='0 0 24 24'>" + ("<g>" * 32) + "<circle cx='12' cy='12' r='4'/>" + ("</g>" * 32) + "</svg>"
        parsed = icons.parse_svg_icon_text(svg_32, label="ok32.svg")
        self.assertEqual(len(parsed["shapes"]), 1)

        svg_33 = "<svg viewBox='0 0 24 24'>" + ("<g>" * 33) + "<circle cx='12' cy='12' r='4'/>" + ("</g>" * 33) + "</svg>"
        with self.assertRaises(ValueError) as ctx_svg:
            icons.parse_svg_icon_text(svg_33, label="dos33.svg")
        self.assertIn("SVG group nesting exceeds maximum depth.", str(ctx_svg.exception))

        # Resource URL userinfo & ASCII control chars rejected
        base_res = {
            "title": "Doc",
            "type": "guide",
            "author_or_source": "Team",
            "experience_level": "foundational",
            "covers_levels": ["2.0"],
            "duration_or_scope": "5 min",
            "notes": "Helpful doc.",
        }
        for bad_url in (
            "https://user:pass@docs.example.org/guide",
            "https://user@docs.example.org/guide",
            "https://docs.example.org/guide\n",
            "https://docs.example.org/guide\r\nX-Injected: 1",
            "https://docs.example.org/guide\x00evil",
        ):
            errs = graph.validate_skill_resources([dict(base_res, url=bad_url)], "test")
            self.assertTrue(len(errs) > 0, f"Expected URL rejection for {bad_url!r}")

    def test_p3_optimistic_concurrency_strict_revision_and_http_parsing(self) -> None:
        sp = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "strict-rev", "scope": "shared_db", "name": "Strict Rev"},
            packs_dir=self.packs_dir,
        )
        # 1. Reject bool, float, string, negative expected_revision
        for bad_rev in (True, False, 1.0, 1.5, "1", "", -1):
            with self.assertRaises(ValidationError, msg=f"Should reject {bad_rev!r}"):
                db_packs.update_db_pack(
                    self.conn, self.author, sp["pack_id"], {"name": "Bad"}, expected_revision=bad_rev
                )

        # 2. delete_db_pack REQUIRES expected_revision
        with self.assertRaises(ValidationError):
            db_packs.delete_db_pack(self.conn, self.author, sp["pack_id"], expected_revision=None)

        # 3. clone_skill_to_individual_pack with explicit pack_id REQUIRES expected_revision
        ind = db_packs.create_db_pack(
            self.conn,
            self.mgr_a,
            {"pack_id": f"ind-u{self.alice['id']}-clone-rev", "scope": "individual", "owner_user_id": self.alice["id"], "name": "Clone Rev"},
            packs_dir=self.packs_dir,
        )
        with self.assertRaises(ValidationError):
            db_packs.clone_skill_to_individual_pack(
                self.conn,
                self.mgr_a,
                owner_user_id=self.alice["id"],
                source_skill_id="eng-core.incident-triage",
                pack_id=ind["pack_id"],
                expected_revision=None,
                packs_dir=self.packs_dir,
            )
        with self.assertRaises(db_packs.RevisionConflictError):
            db_packs.clone_skill_to_individual_pack(
                self.conn,
                self.mgr_a,
                owner_user_id=self.alice["id"],
                source_skill_id="eng-core.incident-triage",
                pack_id=ind["pack_id"],
                expected_revision=99,
                packs_dir=self.packs_dir,
            )
        cloned = db_packs.clone_skill_to_individual_pack(
            self.conn,
            self.mgr_a,
            owner_user_id=self.alice["id"],
            source_skill_id="eng-core.incident-triage",
            pack_id=ind["pack_id"],
            expected_revision=1,
            packs_dir=self.packs_dir,
        )
        self.assertEqual(cloned["revision"], 2)

        # 4. server.py parses string int from query or If-Match, but rejects string in JSON body
        handler = object.__new__(server.WorkCurriculumHandler)
        sent = {}
        handler._send_json = lambda status, payload, extra_headers=None: sent.update({"status": status, "payload": payload})
        handler.headers = {"If-Match": '"1"'}
        handler._read_json_body = lambda: {"expected_revision": "1"}
        ctx_bad = server.RequestContext(
            conn=self.conn, packs_dir=self.packs_dir, query={}, params={"pack_id": sp["pack_id"]}, user=self.author
        )
        with self.assertRaises(ValidationError):
            handler.h_db_packs_delete(ctx_bad)

        # Query string ?expected_revision=1 succeeds on DELETE
        handler.headers = {}
        handler._read_json_body = lambda: {}
        ctx_q = server.RequestContext(
            conn=self.conn,
            packs_dir=self.packs_dir,
            query={"expected_revision": ["1"]},
            params={"pack_id": sp["pack_id"]},
            user=self.author,
        )
        handler.h_db_packs_delete(ctx_q)
        self.assertEqual(sent["status"], 200)
        self.assertTrue(sent["payload"]["ok"])

        # If-Match header works on PUT update
        sp2 = db_packs.create_db_pack(
            self.conn,
            self.author,
            {"pack_id": "strict-rev-2", "scope": "shared_db", "name": "V1"},
            packs_dir=self.packs_dir,
        )
        handler.headers = {"If-Match": '"1"'}
        handler._read_json_body = lambda: {"name": "V2 via If-Match"}
        ctx_hdr = server.RequestContext(
            conn=self.conn, packs_dir=self.packs_dir, query={}, params={"pack_id": sp2["pack_id"]}, user=self.author
        )
        handler.h_db_packs_update(ctx_hdr)
        self.assertEqual(sent["status"], 200)
        self.assertEqual(sent["payload"]["pack"]["revision"], 2)


if __name__ == "__main__":
    unittest.main()
