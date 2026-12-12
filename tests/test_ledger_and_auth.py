"""Adversarial unit tests for auth, Marzano ledger, two-peer quorum, rollbacks, and progress_summary."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from lc_engine import auth, db, ledger


def _make_scale():
    return {
        "2.0": {"label": "Foundational", "criteria": ["Knows basics."]},
        "3.0": {"label": "Target", "criteria": ["Does it independently."]},
        "4.0": {"label": "Advanced", "criteria": ["Teaches others."]},
    }


def _make_test_catalog():
    return {
        "packs": {"core": {"id": "core", "name": "Core", "version": "1.0.0"}},
        "trees": [
            {
                "id": "core",
                "name": "Core",
                "description": "Core skills",
                "pack_ids": ["core"],
                "domain_ids": ["d1", "d2"],
            }
        ],
        "domains": {
            "d1": {"id": "d1", "name": "Roots", "short_name": "Roots", "ring": 1, "order": 1, "unlock_rules": None},
            "d2": {
                "id": "d2",
                "name": "Practical",
                "short_name": "Practical",
                "ring": 2,
                "order": 2,
                "unlock_rules": {
                    "all_of": [{"type": "skill_min", "skill_id": "d1.prereq", "min_level": 3.0}]
                },
            },
        },
        "skills": {
            "d1.prereq": {
                "id": "d1.prereq",
                "domain_id": "d1",
                "pack_id": "core",
                "name": "Prereq Skill",
                "summary": "Foundation skill",
                "order": 1,
                "unlock_rules": None,
                "scale": _make_scale(),
            },
            "d1.extra": {
                "id": "d1.extra",
                "domain_id": "d1",
                "pack_id": "core",
                "name": "Extra Skill",
                "summary": "Extra root skill",
                "order": 2,
                "unlock_rules": None,
                "scale": _make_scale(),
            },
            "d1.third": {
                "id": "d1.third",
                "domain_id": "d1",
                "pack_id": "core",
                "name": "Third Skill",
                "summary": "Third root skill",
                "order": 3,
                "unlock_rules": None,
                "scale": _make_scale(),
            },
            "d2.downstream": {
                "id": "d2.downstream",
                "domain_id": "d2",
                "pack_id": "core",
                "name": "Downstream Skill",
                "summary": "Depends on d1.prereq >= 3.0",
                "order": 1,
                "unlock_rules": {
                    "all_of": [{"type": "skill_min", "skill_id": "d1.prereq", "min_level": 3.0}]
                },
                "scale": _make_scale(),
            },
        },
        "quizzes": {},
        "disabled_domain_ids": [],
        "disabled_skill_ids": [],
    }


class TestAuthAndUsers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_bootstrap_and_pin_validation(self) -> None:
        status = auth.get_bootstrap_status(self.conn)
        self.assertTrue(status["needs_setup"])
        self.assertEqual(status["profiles"], [])

        # Reject invalid PINs during bootstrap
        for bad_pin in ("123", "12345", "abcd", "12 4", "", None, 1234):
            with self.assertRaises(auth.ValidationError):
                auth.bootstrap_admin(self.conn, "Admin", bad_pin)  # type: ignore[arg-type]

        # Reject empty/bad names
        with self.assertRaises(auth.ValidationError):
            auth.bootstrap_admin(self.conn, "   ", "1234")
        with self.assertRaises(auth.ValidationError):
            auth.bootstrap_admin(self.conn, "A" * 65, "1234")

        admin, token = auth.bootstrap_admin(self.conn, "  Parent   One ", "0420")
        self.assertEqual(admin["name"], "Parent One")
        self.assertEqual(admin["role"], "admin")
        self.assertTrue(token)

        # Second bootstrap must fail with ConflictError (409)
        with self.assertRaises(auth.ConflictError):
            auth.bootstrap_admin(self.conn, "Second", "9999")

        status2 = auth.get_bootstrap_status(self.conn)
        self.assertFalse(status2["needs_setup"])
        self.assertEqual(len(status2["profiles"]), 1)

        # Session lookup works, logout invalidates, expired token returns None
        session_user = auth.get_session_user(self.conn, token)
        self.assertIsNotNone(session_user)
        self.assertEqual(session_user["id"], admin["id"])

        auth.logout_session(self.conn, token)
        self.assertIsNone(auth.get_session_user(self.conn, token))

    def test_expired_session_is_rejected_and_cleaned(self) -> None:
        admin, token = auth.bootstrap_admin(self.conn, "Admin", "1111")
        token_hash = auth._hash_token(token)
        with self.conn:
            self.conn.execute(
                "UPDATE sessions SET expires_at = '2000-01-01T00:00:00Z' WHERE token_hash = ?",
                (token_hash,),
            )
        self.assertIsNone(auth.get_session_user(self.conn, token))
        remaining = self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE token_hash = ?", (token_hash,)
        ).fetchone()[0]
        self.assertEqual(remaining, 0)

    def test_duplicate_names_case_insensitive_and_login(self) -> None:
        admin, _ = auth.bootstrap_admin(self.conn, "Josh", "1234")
        sam = auth.create_user(self.conn, "Sam", "learner", "2222")

        # Duplicate name case-insensitively & with extra whitespace
        for dup in ("sam", "SAM", "  sAm  ", "josh"):
            with self.assertRaises(auth.ConflictError):
                auth.create_user(self.conn, dup, "learner", "3333")

        # Non-4-digit PIN on create_user
        for bad_pin in ("12", "12345", "a234", ""):
            with self.assertRaises(auth.ValidationError):
                auth.create_user(self.conn, "Unique", "learner", bad_pin)

        # Login by name case-insensitively
        logged_user, tok = auth.login_user(self.conn, name="  sAm ", pin="2222")
        self.assertEqual(logged_user["id"], sam["id"])
        self.assertIsNotNone(auth.get_session_user(self.conn, tok))

        # Wrong PIN rejected
        with self.assertRaises(auth.AuthError):
            auth.login_user(self.conn, user_id=sam["id"], pin="9999")
        with self.assertRaises(auth.AuthError):
            auth.login_user(self.conn, user_id=sam["id"], pin="abcd")
        with self.assertRaises(auth.AuthError):
            auth.login_user(self.conn, user_id=99999, pin="2222")

        # verify_user_pin works for inline sign-off without creating session
        before_cnt = self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        verified = auth.verify_user_pin(self.conn, admin["id"], "1234")
        self.assertEqual(verified["id"], admin["id"])
        after_cnt = self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        self.assertEqual(before_cnt, after_cnt)
        with self.assertRaises(auth.AuthError):
            auth.verify_user_pin(self.conn, admin["id"], "0000")

    def test_last_admin_and_self_delete_protection(self) -> None:
        admin1, _ = auth.bootstrap_admin(self.conn, "Admin1", "1111")
        learner = auth.create_user(self.conn, "Learner1", "learner", "2222")

        # Cannot demote last admin
        with self.assertRaises(auth.ConflictError):
            auth.update_user(self.conn, admin1["id"], role="learner")

        # Cannot self-delete admin
        with self.assertRaises(auth.ConflictError):
            auth.delete_user(self.conn, admin1["id"], acting_admin_id=admin1["id"])

        # Add second admin; still cannot self-delete, CAN demote/delete the other admin
        admin2 = auth.create_user(self.conn, "Admin2", "admin", "3333")
        with self.assertRaises(auth.ConflictError):
            auth.delete_user(self.conn, admin2["id"], acting_admin_id=admin2["id"])

        # Now admin1 can be demoted because admin2 remains
        demoted = auth.update_user(self.conn, admin1["id"], role="learner")
        self.assertEqual(demoted["role"], "learner")

        # Now admin2 is the last admin -> cannot be demoted or deleted
        with self.assertRaises(auth.ConflictError):
            auth.update_user(self.conn, admin2["id"], role="learner")
        with self.assertRaises(auth.ConflictError):
            auth.delete_user(self.conn, admin2["id"], acting_admin_id=learner["id"])

        # Archiving a user hides them from sign-in/profiles while preserving history, and supports restore
        archived = auth.delete_user(self.conn, learner["id"], acting_admin_id=admin2["id"])
        self.assertIsNotNone(archived["archived_at"])
        self.assertIsNotNone(auth.get_user_by_id(self.conn, learner["id"])["archived_at"])
        public_ids = {p["id"] for p in auth.get_bootstrap_status(self.conn)["profiles"]}
        self.assertNotIn(learner["id"], public_ids)
        with self.assertRaises(auth.AuthError):
            auth.login_user(self.conn, user_id=learner["id"], pin="2222")

        restored = auth.restore_user(self.conn, learner["id"])
        self.assertIsNone(restored["archived_at"])
        public_ids_after = {p["id"] for p in auth.get_bootstrap_status(self.conn)["profiles"]}
        self.assertIn(learner["id"], public_ids_after)

        # Archiving one of two admins must NOT allow demoting the sole remaining active admin
        auth.update_user(self.conn, admin1["id"], role="admin")
        auth.delete_user(self.conn, admin1["id"], acting_admin_id=admin2["id"])
        with self.assertRaises(auth.ConflictError):
            auth.update_user(self.conn, admin2["id"], role="learner")


class TestLedgerScaleQuorumRollbacksAndProgress(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "ledger.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.catalog = _make_test_catalog()
        self.admin, _ = auth.bootstrap_admin(self.conn, "Admin", "1000")
        self.sam = auth.create_user(self.conn, "Sam", "learner", "2000")
        self.peer_a = auth.create_user(self.conn, "PeerA", "learner", "3001")
        self.peer_b = auth.create_user(self.conn, "PeerB", "learner", "3002")
        self.peer_c = auth.create_user(self.conn, "PeerC", "learner", "3003")
        self.peer_l35 = auth.create_user(self.conn, "PeerL35", "learner", "3004")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_marzano_half_step_validation_and_level_x2_storage(self) -> None:
        for valid in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0):
            x2 = ledger.level_to_x2(valid, allow_zero=False)
            self.assertEqual(x2, int(round(valid * 2)))
            self.assertEqual(ledger.x2_to_level(x2), valid)

        for invalid in (0.0, 2.3, 4.5, -0.5, 1.25, True, False, None, "abc", float("nan")):
            with self.assertRaises(auth.ValidationError):
                ledger.level_to_x2(invalid, allow_zero=False)

        # Grant endorsement and verify integer level_x2 in SQLite
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.5, self.admin["id"], self.catalog)
        row = self.conn.execute(
            "SELECT level_x2 FROM endorsements WHERE learner_id = ? AND skill_id = ?",
            (self.sam["id"], "d1.prereq"),
        ).fetchone()
        self.assertEqual(row["level_x2"], 7)

    def test_authority_and_two_peer_quorum_and_partial_overlap(self) -> None:
        # Give PeerA, PeerB, PeerC active unlocked L4 on d1.prereq; PeerL35 gets 3.5
        for p in (self.peer_a, self.peer_b, self.peer_c):
            ledger.grant_endorsement(self.conn, p["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog)
        ledger.grant_endorsement(self.conn, self.peer_l35["id"], "d1.prereq", 3.5, self.admin["id"], self.catalog)

        # Reject L3.5 peer
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 2.0, self.peer_l35["id"], self.catalog)

        # Reject self-endorsement even by L4 peer
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.peer_a["id"], "d1.prereq", 2.0, self.peer_a["id"], self.catalog)

        # Reject L4 peer trying >3.0 (3.5 or 4.0)
        for too_high in (3.5, 4.0):
            with self.assertRaises(auth.ForbiddenError):
                ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", too_high, self.peer_a["id"], self.catalog)

        # 1 L4 peer (PeerA=3.0) -> achieved 0.0, pending 1/2 toward 3.0
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_a["id"], self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 0.0)
        self.assertIsNotNone(standing["pending_peer_endorsement"])
        self.assertEqual(standing["pending_peer_endorsement"]["target_level"], 3.0)
        self.assertEqual(standing["pending_peer_endorsement"]["count"], 1)
        self.assertEqual(standing["pending_peer_endorsement"]["required"], 2)

        # Same peer endorsing again does NOT satisfy quorum
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 2.5, self.peer_a["id"], self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 0.0)

        # Partial overlap: PeerB=2.5 -> achieved 2.5 + 1/2 pending toward 3.0!
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 2.5, self.peer_b["id"], self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 2.5)
        self.assertIsNotNone(standing["pending_peer_endorsement"])
        self.assertEqual(standing["pending_peer_endorsement"]["target_level"], 3.0)
        self.assertEqual(standing["pending_peer_endorsement"]["count"], 1)
        self.assertEqual(standing["pending_peer_endorsement"]["approvers"][0]["id"], self.peer_a["id"])

        # PeerC=3.0 -> now PeerA + PeerC both >= 3.0 -> achieved 3.0, no pending!
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_c["id"], self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 3.0)
        self.assertIsNone(standing["pending_peer_endorsement"])

    def test_revoking_peer_who_loses_l4_status_and_locked_suspended_l4(self) -> None:
        # Give PeerA L4 on d1.prereq AND L4 on d2.downstream
        ledger.grant_endorsement(self.conn, self.peer_a["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog)
        ledger.grant_endorsement(self.conn, self.peer_a["id"], "d2.downstream", 4.0, self.admin["id"], self.catalog)

        # Verify PeerA is eligible on both skills for Sam
        elig = ledger.get_eligible_approvers_by_skill(self.conn, self.sam["id"], self.catalog)
        self.assertIn(self.peer_a["id"], [a["id"] for a in elig["d1.prereq"]])
        self.assertIn(self.peer_a["id"], [a["id"] for a in elig["d2.downstream"]])

        # Roll back PeerA's d1.prereq endorsement (single mode, skill filter) ->
        # PeerA loses L4 on d1.prereq AND d2.downstream becomes locked_suspended!
        ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="single",
            target_approver_a=self.admin["id"],
            skill_id="d1.prereq",
            reason="Revoke prereq",
        )
        # Wait: rolling back admin on d1.prereq revoked PeerA's L4 on d1.prereq
        elig_after = ledger.get_eligible_approvers_by_skill(self.conn, self.sam["id"], self.catalog)
        self.assertNotIn(self.peer_a["id"], [a["id"] for a in elig_after["d1.prereq"]])
        # Crucially: d2.downstream is locked_suspended for PeerA, so PeerA CANNOT peer-endorse d2.downstream either!
        self.assertNotIn(self.peer_a["id"], [a["id"] for a in elig_after["d2.downstream"]])
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 2.0, self.peer_a["id"], self.catalog)
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.sam["id"], "d2.downstream", 2.0, self.peer_a["id"], self.catalog)

    def test_rollback_single_pair_filters_preview_and_undo(self) -> None:
        # Give PeerA, PeerB, PeerC L4 on d1.prereq and d1.extra
        for sid in ("d1.prereq", "d1.extra"):
            for p in (self.peer_a, self.peer_b, self.peer_c):
                ledger.grant_endorsement(self.conn, p["id"], sid, 4.0, self.admin["id"], self.catalog)

        # Sam gets PeerA + PeerB on d1.prereq (colluding pair A+B)
        e_ab_1 = ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_a["id"], self.catalog)
        e_ab_2 = ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_b["id"], self.catalog)
        # Sam gets PeerA + PeerC on d1.extra (A+C, MUST remain untouched by A+B pair rollback!)
        e_ac_1 = ledger.grant_endorsement(self.conn, self.sam["id"], "d1.extra", 2.0, self.peer_a["id"], self.catalog)
        e_ac_2 = ledger.grant_endorsement(self.conn, self.sam["id"], "d1.extra", 2.0, self.peer_c["id"], self.catalog)
        # Sam gets Admin L3.5 on d2.downstream (unlocked because d1.prereq == 3.0)
        ledger.grant_endorsement(self.conn, self.sam["id"], "d2.downstream", 3.5, self.admin["id"], self.catalog)

        # Backdate e_ab_1/e_ab_2 vs e_ac_1/e_ac_2 for date filter test later
        with self.conn:
            self.conn.execute("UPDATE endorsements SET created_at = '2026-01-10T12:00:00Z' WHERE id IN (?, ?)", (e_ab_1["id"], e_ab_2["id"]))
            self.conn.execute("UPDATE endorsements SET created_at = '2026-02-10T12:00:00Z' WHERE id IN (?, ?)", (e_ac_1["id"], e_ac_2["id"]))

        # Dry-run preview of colluding pair A + B
        preview = ledger.preview_rollback(
            self.conn,
            mode="pair",
            target_approver_a=self.peer_a["id"],
            target_approver_b=self.peer_b["id"],
            catalog=self.catalog,
        )
        self.assertEqual(preview["affected_endorsement_count"], 2)
        self.assertEqual(set(preview["affected_endorsement_ids"]), {e_ab_1["id"], e_ab_2["id"]})
        self.assertEqual(preview["affected_learner_count"], 1)
        self.assertEqual(preview["total_newly_suspended"], 1)
        learner_impact = preview["affected_learners"][0]
        self.assertEqual(learner_impact["learner_id"], self.sam["id"])
        self.assertEqual(
            [s["skill_id"] for s in learner_impact["newly_suspended_skills"]],
            ["d2.downstream"],
        )
        # Ensure preview did NOT mutate SQLite
        state_before = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertNotIn("rpg", state_before)
        self.assertEqual(state_before["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)

        # Commit colluding-pair rollback
        committed = ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="pair",
            target_approver_a=self.peer_a["id"],
            target_approver_b=self.peer_b["id"],
            reason="Collusion audit",
        )
        self.assertEqual(committed["revoked_count"], 2)
        batch_id = committed["batch"]["id"]

        # Verify A+C on d1.extra is UNTOUCHED, d1.prereq dropped to 0.0, d2.downstream became locked_suspended!
        state_after = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        by_sid = {s["id"]: s for s in state_after["skills"]}
        self.assertEqual(by_sid["d1.prereq"]["effective_level"], 0.0)
        self.assertEqual(by_sid["d1.extra"]["effective_level"], 2.0)  # A+C untouched!
        self.assertEqual(by_sid["d2.downstream"]["status"], "locked_suspended")
        self.assertEqual(by_sid["d2.downstream"]["achieved_level"], 3.5)
        self.assertEqual(by_sid["d2.downstream"]["effective_level"], 0.0)
        self.assertNotIn("xp_earned", by_sid["d2.downstream"])
        self.assertEqual(state_after["progress_summary"]["by_tree"]["core"]["foundations_count"], 1)  # only d1.extra remains active

        # Undo rollback -> restores exact state
        undone = ledger.undo_rollback(self.conn, batch_id, self.admin["id"])
        self.assertEqual(undone["restored_count"], 2)
        self.assertIsNotNone(undone["batch"]["undone_at"])
        state_restored = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(state_restored["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)
        by_sid_rest = {s["id"]: s for s in state_restored["skills"]}
        self.assertEqual(by_sid_rest["d2.downstream"]["status"], "unlocked")
        self.assertEqual(by_sid_rest["d2.downstream"]["effective_level"], 3.5)

        # Double-undo raises ConflictError
        with self.assertRaises(auth.ConflictError):
            ledger.undo_rollback(self.conn, batch_id, self.admin["id"])

        # Single-approver rollback with date filter: revoke PeerA only since 2026-02-01 (hits e_ac_1 only, not e_ab_1)
        single_res = ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="single",
            target_approver_a=self.peer_a["id"],
            since_ts="2026-02-01T00:00:00Z",
            until_ts="2026-02-28T23:59:59Z",
            reason="Feb window",
        )
        self.assertEqual(single_res["revoked_count"], 1)
        by_sid_feb = {
            s["id"]: s for s in ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)["skills"]
        }
        self.assertEqual(by_sid_feb["d1.prereq"]["effective_level"], 3.0)
        self.assertEqual(by_sid_feb["d1.extra"]["effective_level"], 0.0)  # only PeerC left

    def test_degamified_progress_summary_and_no_double_counting(self) -> None:
        # Removed XP/Rank API functions stay absent from lc_engine.ledger
        for retired in (
            "XP_BY_LEVEL_X2",
            "RANK_BANDS",
            "xp_for_level",
            "compute_rpg_summary",
            "compute_xp_history",
            "build_rank_ladder",
            "rank_title_for_level",
        ):
            self.assertFalse(hasattr(ledger, retired), f"{retired} must be removed from ledger")

        # Grant Sam 3.0 on d1.prereq -> 1 foundations, 1 proficient, 0 advanced
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog)
        st1 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        for absent_key in ("rpg", "rank_ladder", "xp_history"):
            self.assertNotIn(absent_key, st1)
        for sk in st1["skills"]:
            self.assertNotIn("xp_earned", sk)
        self.assertEqual(
            st1["progress_summary"]["by_tree"]["core"],
            {
                "foundations_count": 1,
                "proficient_count": 1,
                "advanced_count": 0,
                "domains_complete_count": 0,
                "domains_total": 2,
                "skills_total": 4,
            },
        )

        # Grant 3.0 on d2.downstream (completes single-skill domain d2)
        ledger.grant_endorsement(self.conn, self.sam["id"], "d2.downstream", 3.0, self.admin["id"], self.catalog)
        st2 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(st2["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)
        self.assertEqual(st2["progress_summary"]["by_tree"]["core"]["domains_complete_count"], 1)

        # Upgrade d1.prereq to 4.0 -> cumulative tiers: foundations=2, proficient=2, advanced=1
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog)
        state_40 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(state_40["progress_summary"]["by_tree"]["core"]["foundations_count"], 2)
        self.assertEqual(state_40["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)
        self.assertEqual(state_40["progress_summary"]["by_tree"]["core"]["advanced_count"], 1)
        by_id_40 = {s["id"]: s for s in state_40["skills"]}
        self.assertIsNotNone(by_id_40["d1.prereq"]["last_activity_at"])
        self.assertIsNone(by_id_40["d1.extra"]["last_activity_at"])

        # Revoke d1.prereq -> d2.downstream pauses (counts drop to 0); re-earn d1.prereq at 3.0 -> 2 proficient
        ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="single",
            target_approver_a=self.admin["id"],
            skill_id="d1.prereq",
        )
        paused = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(paused["progress_summary"]["by_tree"]["core"]["foundations_count"], 0)
        self.assertEqual(paused["progress_summary"]["by_tree"]["core"]["proficient_count"], 0)
        self.assertEqual(paused["progress_summary"]["by_tree"]["core"]["domains_complete_count"], 0)
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog)
        resumed = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(resumed["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)
        self.assertEqual(resumed["progress_summary"]["by_tree"]["core"]["domains_complete_count"], 1)

        # Admin roster exposes operational stats only (zero XP/level/rank/l4_count)
        admin_rows = ledger.list_admin_users_with_stats(self.conn, self.catalog)
        sam_row = next(u for u in admin_rows if u["id"] == self.sam["id"])
        for forbidden in ("total_xp", "level", "rank_title", "l4_count"):
            self.assertNotIn(forbidden, sam_row)
        for required in ("active_skill_count", "endorsements_granted", "pending_placements_count"):
            self.assertIn(required, sam_row)

    def test_placement_quiz_replaces_pending_and_returns_latest(self) -> None:
        # Initially no latest submission
        self.assertIsNone(ledger.get_latest_placement_submission(self.conn, self.sam["id"], "d1"))

        # First submission for Sam on d1
        sub1 = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 1.0}],
            self.catalog,
        )
        # Second submission by Sam on d1 must delete sub1 and leave only sub2 pending
        sub2 = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 2.5}, {"skill_id": "d1.extra", "proposed_level": 3.0}],
            self.catalog,
        )
        self.assertNotEqual(sub1["id"], sub2["id"])

        # Another learner's pending submission on the same domain stays separate
        sub_peer = ledger.submit_placement_quiz(
            self.conn,
            self.peer_a["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 2.0}],
            self.catalog,
        )

        pending = ledger.list_pending_placements(self.conn, self.catalog)
        sam_pending = [p for p in pending if p["learner_id"] == self.sam["id"] and p["domain_id"] == "d1"]
        self.assertEqual(len(sam_pending), 1)
        self.assertEqual(sam_pending[0]["id"], sub2["id"])
        self.assertEqual(len(sam_pending[0]["proposals"]), 2)
        self.assertEqual(len(pending), 2)
        self.assertIn(sub_peer["id"], {p["id"] for p in pending})

        latest = ledger.get_latest_placement_submission(self.conn, self.sam["id"], "d1")
        self.assertIsNotNone(latest)
        self.assertEqual(latest["id"], sub2["id"])
        self.assertEqual(latest["status"], "pending")
        # Strict Level 2.0 hard clamp on all placement quiz proposals (2.5 & 3.0 -> 2.0)
        self.assertEqual(latest["proposals"][0]["proposed_level"], 2.0)
        self.assertEqual(latest["proposals"][1]["proposed_level"], 2.0)

        # build_learner_state exposes pending_proposed_level on affected skills while pending
        state_pending = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        by_id = {s["id"]: s for s in state_pending["skills"]}
        self.assertEqual(by_id["d1.prereq"]["pending_proposed_level"], 2.0)
        self.assertEqual(by_id["d1.extra"]["pending_proposed_level"], 2.0)

        # Once a skill reaches or surpasses the proposed level directly, pending_proposed_level clears
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 2.0, self.admin["id"], self.catalog)
        state_after = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        by_id_after = {s["id"]: s for s in state_after["skills"]}
        self.assertIsNone(by_id_after["d1.prereq"]["pending_proposed_level"])
        self.assertEqual(by_id_after["d1.extra"]["pending_proposed_level"], 2.0)

    def test_placement_quiz_clamp_metadata_inline_confirm_and_state_fields(self) -> None:
        # Enrich catalog with skill_type, resources, and a v2 quiz
        self.catalog["skills"]["d1.prereq"]["skill_type"] = "capability"
        self.catalog["skills"]["d1.prereq"]["resources"] = [
            {
                "title": "Starter Guide",
                "type": "guide",
                "author_or_source": "Red Cross",
                "url": "https://www.redcross.org/",
                "age_band": "all-ages",
                "covers_levels": ["2.0"],
                "duration_or_scope": "10 min",
                "notes": "Quick visual walkthrough.",
            }
        ]
        self.catalog["quizzes"]["d1"] = {
            "schema_version": 2,
            "domain_id": "d1",
            "title": "Roots Check",
            "max_level": 2.0,
            "skill_checks": [
                {"skill_id": "d1.prereq", "questions": [{"id": "q1"}]},
            ],
        }

        state0 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertIn("ring_breadth", state0)
        self.assertEqual(state0["ring_breadth"]["1"]["core_domains_total"], 1)
        d1_dom = next(d for d in state0["domains"] if d["id"] == "d1")
        d2_dom = next(d for d in state0["domains"] if d["id"] == "d2")
        self.assertEqual(d1_dom["quiz_schema_version"], 2)
        self.assertIsNone(d2_dom["quiz_schema_version"])
        s_prereq = next(s for s in state0["skills"] if s["id"] == "d1.prereq")
        s_extra = next(s for s in state0["skills"] if s["id"] == "d1.extra")
        self.assertEqual(s_prereq["skill_type"], "capability")
        self.assertEqual(len(s_prereq["resources"]), 1)
        self.assertTrue(s_prereq["has_quiz_check"])
        self.assertFalse(s_extra["has_quiz_check"])

        # Pending submission preserves score + safety_review_required and clamps 4.0 -> 2.0
        sub_pending = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [
                {
                    "skill_id": "d1.prereq",
                    "proposed_level": 4.0,
                    "score": "3/3",
                    "safety_review_required": False,
                },
                {
                    "skill_id": "d1.extra",
                    "proposed_level": 1.0,
                    "score": "2/3",
                    "safety_review_required": True,
                },
            ],
            self.catalog,
        )
        self.assertEqual(sub_pending["status"], "pending")
        self.assertEqual(sub_pending["proposals"][0]["proposed_level"], 2.0)
        self.assertEqual(sub_pending["proposals"][0]["score"], "3/3")
        self.assertFalse(sub_pending["proposals"][0]["safety_review_required"])
        self.assertTrue(sub_pending["proposals"][1]["safety_review_required"])

        pending_list = ledger.list_pending_placements(self.conn, self.catalog)
        self.assertEqual(len(pending_list), 1)
        self.assertEqual(pending_list[0]["proposals"][0]["score"], "3/3")
        self.assertEqual(pending_list[0]["proposals"][1]["safety_review_required"], True)

        # Non-admin cannot confirm placement immediately
        with self.assertRaises(auth.ForbiddenError):
            ledger.submit_placement_quiz(
                self.conn,
                self.sam["id"],
                "d1",
                [{"skill_id": "d1.prereq", "proposed_level": 2.0}],
                self.catalog,
                confirmed_by_admin_id=self.peer_a["id"],
            )

        # Admin immediate confirmation records status='reviewed', clears prior pending, inserts endorsements <= 2.0
        sub_confirmed = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [
                {"skill_id": "d1.prereq", "proposed_level": 3.5, "score": "3/3", "safety_review_required": False},
                {"skill_id": "d1.extra", "proposed_level": 0.0, "score": "0/3", "safety_review_required": False},
            ],
            self.catalog,
            confirmed_by_admin_id=self.admin["id"],
        )
        self.assertEqual(sub_confirmed["status"], "reviewed")
        self.assertEqual(sub_confirmed["reviewed_by_admin_id"], self.admin["id"])
        self.assertIsNotNone(sub_confirmed["reviewed_at"])
        self.assertEqual(sub_confirmed["proposals"][0]["proposed_level"], 2.0)

        # Prior pending submission was removed cleanly
        self.assertEqual(ledger.list_pending_placements(self.conn, self.catalog), [])

        # Endorsement for d1.prereq created at 2.0, none for d1.extra (0.0)
        state1 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(state1["progress_summary"]["by_tree"]["core"]["foundations_count"], 1)
        self.assertEqual(state1["progress_summary"]["by_tree"]["core"]["proficient_count"], 0)
        by_sid = {s["id"]: s for s in state1["skills"]}
        self.assertEqual(by_sid["d1.prereq"]["effective_level"], 2.0)
        self.assertEqual(by_sid["d1.extra"]["effective_level"], 0.0)

    def test_earned_badges_domain_badges_recency_lockout_and_bootstrap_sash(self):
        # 1. Level 2.0 is preview-only on map, NOT an earned badge on Home or Login sash
        ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 2.0, self.admin["id"], self.catalog
        )
        st0 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(st0["badges"], [])
        skills0 = {s["id"]: s for s in st0["skills"]}
        self.assertEqual(skills0["d1.prereq"]["badge_tier"], "preview")
        self.assertIsNone(skills0["d1.prereq"]["badge_earned_at"])

        # 2. Level 3.0 awards solid skill badges ordered most recently earned first
        e_p3 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog
        )
        self.conn.execute(
            "UPDATE endorsements SET created_at = ? WHERE id = ?",
            ("2026-11-01T10:00:00Z", e_p3["id"]),
        )
        e_e3 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.extra", 3.0, self.admin["id"], self.catalog
        )
        self.conn.execute(
            "UPDATE endorsements SET created_at = ? WHERE id = ?",
            ("2026-11-02T10:00:00Z", e_e3["id"]),
        )
        self.conn.commit()

        st1 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        doms1 = {d["id"]: d for d in st1["domains"]}
        self.assertFalse(doms1["d1"]["badge_earned"])
        self.assertEqual([b["id"] for b in st1["badges"]], ["d1.extra", "d1.prereq"])
        self.assertEqual(st1["badges"][0]["tier"], "solid")

        # 3. Complete final skill in domain d1 -> Domain Badge earned (solid only) and sorts ahead of triggering skill
        e_t3 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.third", 3.0, self.admin["id"], self.catalog
        )
        self.conn.execute(
            "UPDATE endorsements SET created_at = ? WHERE id = ?",
            ("2026-11-03T10:00:00Z", e_t3["id"]),
        )
        self.conn.commit()

        st2 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        doms2 = {d["id"]: d for d in st2["domains"]}
        self.assertTrue(doms2["d1"]["badge_earned"])
        self.assertEqual(doms2["d1"]["badge_earned_at"], "2026-11-03T10:00:00Z")
        self.assertEqual(
            [(b["kind"], b["id"], b["tier"]) for b in st2["badges"]],
            [
                ("domain", "d1", "solid"),
                ("skill", "d1.third", "solid"),
                ("skill", "d1.extra", "solid"),
                ("skill", "d1.prereq", "solid"),
            ],
        )

        # 4. Upgrading all skills in d1 to 4.0 gives gold skill badges, NEVER a gold domain badge
        for idx, sid in enumerate(("d1.prereq", "d1.extra", "d1.third"), start=4):
            e4 = ledger.grant_endorsement(
                self.conn, self.sam["id"], sid, 4.0, self.admin["id"], self.catalog
            )
            self.conn.execute(
                "UPDATE endorsements SET created_at = ? WHERE id = ?",
                (f"2026-11-0{idx}T10:00:00Z", e4["id"]),
            )
        # Also earn d2.downstream at 3.0 (completing single-skill domain d2)
        e_d2 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d2.downstream", 3.0, self.admin["id"], self.catalog
        )
        self.conn.execute(
            "UPDATE endorsements SET created_at = ? WHERE id = ?",
            ("2026-11-07T10:00:00Z", e_d2["id"]),
        )
        self.conn.commit()

        st3 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        by_key = {(b["kind"], b["id"]): b for b in st3["badges"]}
        self.assertEqual(by_key[("domain", "d1")]["tier"], "solid")
        self.assertEqual(by_key[("domain", "d2")]["tier"], "solid")
        self.assertEqual(by_key[("skill", "d1.third")]["tier"], "gold")
        # Most recently completed domain badge d2 is first, followed by d2.downstream, then gold d1.third
        self.assertEqual(
            [(b["kind"], b["id"], b["tier"]) for b in st3["badges"][:3]],
            [
                ("domain", "d2", "solid"),
                ("skill", "d2.downstream", "solid"),
                ("skill", "d1.third", "gold"),
            ],
        )

        # 5. Bootstrap status exposes recent_badges (<=12) for learners and empty list for Guide/Admin
        boot = auth.get_bootstrap_status(self.conn, catalog=self.catalog)
        profiles_by_id = {p["id"]: p for p in boot["profiles"]}
        self.assertEqual(profiles_by_id[self.admin["id"]]["recent_badges"], [])
        self.assertEqual(profiles_by_id[self.admin["id"]]["total_badge_count"], 0)
        sam_prof = profiles_by_id[self.sam["id"]]
        self.assertEqual(sam_prof["total_badge_count"], 6)
        self.assertEqual(len(sam_prof["recent_badges"]), 6)
        self.assertEqual(sam_prof["recent_badges"][0]["id"], "d2")
        self.assertEqual(sam_prof["recent_badges"][0]["kind"], "domain")

        # 6. Conditional lockout: rolling back d1.prereq suspends d2.downstream & revokes both domain badges
        ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="single",
            target_approver_a=self.admin["id"],
            skill_id="d1.prereq",
            reason="Revoke prereq for lockout check",
        )
        st4 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        doms4 = {d["id"]: d for d in st4["domains"]}
        self.assertFalse(doms4["d1"]["badge_earned"])
        self.assertFalse(doms4["d2"]["badge_earned"])
        # Only d1.third and d1.extra remain actively earned (d1.prereq revoked, d2.downstream locked_suspended)
        self.assertEqual(
            [(b["kind"], b["id"]) for b in st4["badges"]],
            [("skill", "d1.third"), ("skill", "d1.extra")],
        )

    def test_celebrations_watermark_admin_guard_and_preupgrade_seed(self):
        # 1. Endorse fresh learner Sam on d1.prereq at 3.0 (unlocks d2 + d2.downstream)
        ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog
        )

        # 2. Admin inspecting Sam (viewer_is_self=False) MUST NOT see or consume Sam's celebrations
        st_admin_view = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer_is_self=False
        )
        self.assertFalse(st_admin_view["celebrations"]["pending_home"]["has_any"])
        self.assertFalse(st_admin_view["celebrations"]["pending_map"]["has_any"])
        self.assertNotIn("replay_available", st_admin_view["celebrations"])

        # 3. Sam views own state -> gets pending_home (solid badge, no level/rank) and pending_map (badge + unlocked d2/d2.downstream)
        st_self = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer_is_self=True
        )
        ph = st_self["celebrations"]["pending_home"]
        pm = st_self["celebrations"]["pending_map"]
        self.assertTrue(ph["has_any"])
        self.assertNotIn("from_level", ph)
        self.assertNotIn("to_level", ph)
        self.assertNotIn("from_rank_title", ph)
        self.assertNotIn("to_rank_title", ph)
        self.assertIn("skill:d1.prereq:solid", ph["new_badge_keys"])
        self.assertIsNone(ph["first_mentor_skill_name"])

        self.assertTrue(pm["has_any"])
        self.assertIn("skill:d1.prereq:solid", pm["new_badge_keys"])
        self.assertIn("d2.downstream", pm["newly_unlocked_skill_ids"])
        self.assertIn("d2", pm["newly_unlocked_domain_ids"])

        # 4. Ack Home only -> clears pending_home, preserves pending_map
        after_home = ledger.acknowledge_celebrations(
            self.conn, self.sam["id"], self.catalog, scope="home"
        )
        self.assertFalse(after_home["pending_home"]["has_any"])
        self.assertTrue(after_home["pending_map"]["has_any"])
        self.assertNotIn("replay_available", after_home)

        # 5. Ack Map -> clears pending_map
        after_map = ledger.acknowledge_celebrations(
            self.conn,
            self.sam["id"],
            self.catalog,
            scope="map",
            source_skill_ids=["d1.prereq"],
        )
        self.assertFalse(after_map["pending_map"]["has_any"])

        # 6. Upgrade d1.prereq to 4.0 -> triggers gold badge + first Peer Mentor unlock!
        ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog
        )
        st_gold = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer_is_self=True
        )
        self.assertTrue(st_gold["celebrations"]["pending_home"]["has_any"])
        self.assertIn("skill:d1.prereq:gold", st_gold["celebrations"]["pending_home"]["new_badge_keys"])
        self.assertEqual(
            st_gold["celebrations"]["pending_home"]["first_mentor_skill_name"],
            "Prereq Skill",
        )

        # 7. Legacy XP keys stored in celebrations_json are tolerated on read and stripped on next save
        stored = ledger._load_user_celebrations(self.conn, self.sam["id"])
        self.assertNotIn("home_seen_level", stored)
        self.assertNotIn("last_celebration", stored)
        self.conn.execute(
            "UPDATE users SET celebrations_json = ? WHERE id = ?",
            ('{"initialized":true,"home_seen_level":5,"home_seen_rank_title":"Apprentice","home_seen_badge_keys":["skill:d1.prereq:solid"]}', self.sam["id"]),
        )
        self.conn.commit()
        st_legacy_keys = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer_is_self=True
        )
        self.assertIn("skill:d1.prereq:gold", st_legacy_keys["celebrations"]["pending_home"]["new_badge_keys"])
        ledger.acknowledge_celebrations(self.conn, self.sam["id"], self.catalog, scope="home")
        raw_after_ack = self.conn.execute(
            "SELECT celebrations_json FROM users WHERE id = ?", (self.sam["id"],)
        ).fetchone()[0]
        self.assertNotIn("home_seen_level", raw_after_ack)
        self.assertNotIn("home_seen_rank_title", raw_after_ack)

        # 8. Pre-upgrade legacy learner (celebrations_json IS NULL) silently seeds without firing stale backlog
        self.conn.execute(
            "UPDATE users SET celebrations_json = NULL WHERE id = ?", (self.sam["id"],)
        )
        self.conn.commit()
        st_legacy = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer_is_self=True
        )
        self.assertFalse(st_legacy["celebrations"]["pending_home"]["has_any"])
        self.assertFalse(st_legacy["celebrations"]["pending_map"]["has_any"])

    def test_security_session_invalidation_and_cross_domain_placement_guards(self) -> None:
        auth.reset_pin_rate_limits()
        # 1. Changing a user's PIN invalidates their active sessions
        _, sam_token = auth.login_user(self.conn, user_id=self.sam["id"], pin="2000")
        self.assertIsNotNone(auth.get_session_user(self.conn, sam_token))
        auth.update_user(self.conn, self.sam["id"], pin="7777")
        self.assertIsNone(auth.get_session_user(self.conn, sam_token))

        # 2. Demoting an admin invalidates their active sessions
        admin2 = auth.create_user(self.conn, "Dad", "admin", "9999")
        _, admin2_token = auth.login_user(self.conn, user_id=admin2["id"], pin="9999")
        self.assertIsNotNone(auth.get_session_user(self.conn, admin2_token))
        auth.update_user(self.conn, admin2["id"], role="learner")
        self.assertIsNone(auth.get_session_user(self.conn, admin2_token))

        # 3. Cross-domain skill injection in placement quiz submission is rejected
        with self.assertRaises(auth.ValidationError):
            ledger.submit_placement_quiz(
                self.conn,
                self.sam["id"],
                "d1",
                [{"skill_id": "d2.cooking", "proposed_level": 2.0}],
                self.catalog,
            )

        # 4. Cross-domain skill in placement review decision is rejected, and deleted submission -> NotFoundError
        sub = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 2.0}],
            self.catalog,
        )
        with self.assertRaises(auth.ValidationError):
            ledger.review_placement_submission(
                self.conn,
                sub["id"],
                self.admin["id"],
                [{"skill_id": "d2.cooking", "approved_level": 2.0}],
                self.catalog,
            )

    def test_pin_rate_limit_escalating_cooldown_and_reset(self) -> None:
        auth.reset_pin_rate_limits()
        fake_now = [1000.0]
        orig_clock = auth._PIN_CLOCK
        auth._PIN_CLOCK = lambda: fake_now[0]
        try:
            # First 4 wrong attempts -> AuthError (401)
            for _ in range(4):
                with self.assertRaises(auth.AuthError):
                    auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            # 5th wrong attempt -> RateLimitError (429) with 60s cooldown
            with self.assertRaises(auth.RateLimitError) as ctx1:
                auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            self.assertEqual(ctx1.exception.retry_after, 60)
            # Even correct PIN is blocked during cooldown
            with self.assertRaises(auth.RateLimitError):
                auth.login_user(self.conn, user_id=self.sam["id"], pin="2000")

            # After 60s, next 5 failures -> 120s cooldown
            fake_now[0] += 61.0
            for _ in range(4):
                with self.assertRaises(auth.AuthError):
                    auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            with self.assertRaises(auth.RateLimitError) as ctx2:
                auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            self.assertEqual(ctx2.exception.retry_after, 120)

            # Escalate through 10+ strikes -> caps at 600s (10 minutes)
            for expected_min in range(3, 12):
                fake_now[0] += 601.0
                for _ in range(4):
                    with self.assertRaises(auth.AuthError):
                        auth.verify_user_pin(self.conn, self.sam["id"], "9999")
                with self.assertRaises(auth.RateLimitError) as ctx_n:
                    auth.verify_user_pin(self.conn, self.sam["id"], "9999")
                self.assertEqual(ctx_n.exception.retry_after, min(expected_min, 10) * 60)

            # After cooldown expires, valid PIN succeeds and resets streak back to 60s on next 5 failures
            fake_now[0] += 601.0
            u, _ = auth.login_user(self.conn, user_id=self.sam["id"], pin="2000")
            self.assertEqual(u["id"], self.sam["id"])
            for _ in range(4):
                with self.assertRaises(auth.AuthError):
                    auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            with self.assertRaises(auth.RateLimitError) as ctx_reset:
                auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            self.assertEqual(ctx_reset.exception.retry_after, 60)

            # Admin resetting PIN clears active lockout immediately
            auth.update_user(self.conn, self.sam["id"], pin="4321")
            u_after_reset, _ = auth.login_user(self.conn, user_id=self.sam["id"], pin="4321")
            self.assertEqual(u_after_reset["id"], self.sam["id"])
        finally:
            auth._PIN_CLOCK = orig_clock
            auth.reset_pin_rate_limits(self.conn)

    def test_pin_rate_limit_persists_across_restarts_and_clears_on_archive_or_cli_reset(self) -> None:
        from scripts import reset_pin as reset_pin_cli

        fake_now = [1_750_000_000.0]
        orig_clock = auth._PIN_CLOCK
        auth._PIN_CLOCK = lambda: fake_now[0]
        try:
            # Give Sam an active session first so we can verify CLI reset revokes it
            _, old_token = auth.login_user(self.conn, user_id=self.sam["id"], pin="2000")
            self.assertIsNotNone(auth.get_session_user(self.conn, old_token))

            # Trigger 5 wrong PINs -> persisted lockout row in SQLite
            for _ in range(4):
                with self.assertRaises(auth.AuthError):
                    auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            with self.assertRaises(auth.RateLimitError) as ctx:
                auth.login_user(self.conn, user_id=self.sam["id"], pin="9999")
            self.assertEqual(ctx.exception.retry_after, 60)

            row = self.conn.execute(
                "SELECT failures, locked_until FROM pin_rate_limits WHERE user_id = ?",
                (self.sam["id"],),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["failures"], 5)
            self.assertGreater(row["locked_until"], fake_now[0])

            # Simulate server restart: close connection and open a fresh one to the same DB file
            self.conn.close()
            self.conn = db.init_db(db.get_connection(self.db_path))

            # Lockout MUST survive restart (even with the correct PIN!)
            fake_now[0] += 10.0
            with self.assertRaises(auth.RateLimitError) as ctx_after_restart:
                auth.login_user(self.conn, user_id=self.sam["id"], pin="2000")
            self.assertEqual(ctx_after_restart.exception.retry_after, 50)

            # CLI PIN reset updates PIN, clears pin_rate_limits row, and revokes active sessions
            rc = reset_pin_cli.main(
                ["--user", "sam", "--pin", "7788", "--db", str(self.db_path)]
            )
            self.assertEqual(rc, 0)
            self.assertIsNone(auth.get_session_user(self.conn, old_token))
            self.assertIsNone(
                self.conn.execute(
                    "SELECT 1 FROM pin_rate_limits WHERE user_id = ?",
                    (self.sam["id"],),
                ).fetchone()
            )
            # Sam can immediately log in with the new PIN
            logged_in, _ = auth.login_user(self.conn, user_id=self.sam["id"], pin="7788")
            self.assertEqual(logged_in["id"], self.sam["id"])

            # Archiving a user also clears any persisted rate-limit row
            for _ in range(4):
                with self.assertRaises(auth.AuthError):
                    auth.login_user(self.conn, user_id=self.sam["id"], pin="0000")
            self.assertIsNotNone(
                self.conn.execute(
                    "SELECT 1 FROM pin_rate_limits WHERE user_id = ?",
                    (self.sam["id"],),
                ).fetchone()
            )
            auth.delete_user(self.conn, self.sam["id"], acting_admin_id=self.admin["id"])
            self.assertIsNone(
                self.conn.execute(
                    "SELECT 1 FROM pin_rate_limits WHERE user_id = ?",
                    (self.sam["id"],),
                ).fetchone()
            )
        finally:
            auth._PIN_CLOCK = orig_clock
            auth.reset_pin_rate_limits(self.conn)

    def test_rollback_by_endorsement_ids_with_dates_and_archived_user_guards(self) -> None:
        e1 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 2.0, self.admin["id"], self.catalog
        )
        # Explicit endorsement_ids with since_ts/until_ts must normalize cleanly without NameError
        rb = ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            endorsement_ids=[e1["id"]],
            since_ts="2026-01-01",
            until_ts="2026-12-31T23:59:59Z",
            reason="Explicit ID rollback",
        )
        self.assertEqual(rb["revoked_count"], 1)
        self.assertEqual(rb["batch"]["since_ts"], "2026-01-01T00:00:00Z")
        self.assertEqual(rb["batch"]["until_ts"], "2026-12-31T23:59:59Z")

        # Invalid target_approver_a with endorsement_ids raises ValidationError
        e2 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 2.0, self.admin["id"], self.catalog
        )
        with self.assertRaises(auth.ValidationError):
            ledger.commit_rollback(
                self.conn,
                admin_id=self.admin["id"],
                endorsement_ids=[e2["id"]],
                target_approver_a="not-an-int",  # type: ignore[arg-type]
            )

        # Archived learner cannot be endorsed or submit placement quiz
        auth.delete_user(self.conn, self.sam["id"], acting_admin_id=self.admin["id"])
        with self.assertRaises(auth.ConflictError):
            ledger.grant_endorsement(
                self.conn, self.sam["id"], "d1.extra", 2.0, self.admin["id"], self.catalog
            )
        with self.assertRaises(auth.ConflictError):
            ledger.submit_placement_quiz(
                self.conn,
                self.sam["id"],
                "d1",
                [{"skill_id": "d1.prereq", "proposed_level": 1.0}],
                self.catalog,
            )

    def test_user_tree_visibility_non_destructive_and_edge_cases(self):
        # Build a 2-tree catalog (life-curriculum + cyber-curriculum)
        two_tree_catalog = {
            "packs": {
                "life-ring-1": {"id": "life-ring-1", "name": "Life Ring 1"},
                "cyber": {"id": "cyber", "name": "CyberCurriculum"},
            },
            "trees": [
                {
                    "id": "life-curriculum",
                    "name": "Life Curriculum",
                    "description": "Core life skills.",
                    "pack_ids": ["life-ring-1"],
                    "domain_ids": ["d1"],
                    "domain_count": 1,
                    "ring_titles": {},
                    "ring_horizon_label": "",
                },
                {
                    "id": "cyber-curriculum",
                    "name": "CyberCurriculum",
                    "description": "Hands-on cybersecurity.",
                    "pack_ids": ["cyber"],
                    "domain_ids": ["net"],
                    "domain_count": 1,
                    "ring_titles": {},
                    "ring_horizon_label": "",
                },
            ],
            "domains": {
                "d1": {
                    "id": "d1",
                    "name": "Roots",
                    "short_name": "Roots",
                    "ring": 1,
                    "order": 1,
                    "pack_id": "life-ring-1",
                    "unlock_rules": None,
                },
                "net": {
                    "id": "net",
                    "name": "Networking",
                    "short_name": "Networking",
                    "ring": 1,
                    "order": 1,
                    "pack_id": "cyber",
                    "unlock_rules": None,
                },
            },
            "skills": {
                "d1.knots": {
                    "id": "d1.knots",
                    "domain_id": "d1",
                    "pack_id": "life-ring-1",
                    "name": "Knots",
                    "summary": "Tie knots",
                    "order": 1,
                    "unlock_rules": None,
                    "scale": {"2.0": {"criteria": ["a"]}, "3.0": {"criteria": ["b"]}, "4.0": {"criteria": ["c"]}},
                },
                "net.packets": {
                    "id": "net.packets",
                    "domain_id": "net",
                    "pack_id": "cyber",
                    "name": "Packet Basics",
                    "summary": "Inspect packets",
                    "order": 1,
                    "unlock_rules": None,
                    "scale": {"2.0": {"criteria": ["a"]}, "3.0": {"criteria": ["b"]}, "4.0": {"criteria": ["c"]}},
                },
            },
            "quizzes": {},
            "icons": {},
        }

        # 1. Secondary tree starts behind '+ Tree' (visible=False) for BOTH Learner and Admin
        st_sam0 = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        self.assertEqual(st_sam0["visible_tree_ids"], ["life-curriculum"])
        st_admin0 = ledger.build_learner_state(self.conn, self.admin["id"], two_tree_catalog)
        self.assertEqual(st_admin0["visible_tree_ids"], ["life-curriculum"])

        # Cannot remove the final visible tree
        with self.assertRaises(auth.ValidationError):
            ledger.set_user_tree_visibility(
                self.conn, self.sam["id"], "life-curriculum", False, two_tree_catalog
            )

        # 2. Sam adds CyberCurriculum, earns 4.0 (becoming Peer Mentor), and pins net.packets
        add_res = ledger.set_user_tree_visibility(
            self.conn, self.sam["id"], "cyber-curriculum", True, two_tree_catalog
        )
        self.assertEqual(add_res["visible_tree_ids"], ["life-curriculum", "cyber-curriculum"])
        ledger.grant_endorsement(
            self.conn, self.sam["id"], "net.packets", 4.0, self.admin["id"], two_tree_catalog
        )
        ledger.toggle_active_skill(self.conn, self.sam["id"], "net.packets", catalog=two_tree_catalog)
        st_with_cyber = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        summary_before = st_with_cyber["progress_summary"]["by_tree"]["cyber-curriculum"]
        badges_before = [(b["kind"], b["id"]) for b in st_with_cyber["badges"]]
        self.assertEqual(summary_before["advanced_count"], 1)
        self.assertIn("net.packets", st_with_cyber["active_skill_ids"])

        # 3. Sam removes CyberCurriculum -> non-destructive! Badges, progress & L4 mentoring stay intact; pin cleared
        rem_res = ledger.set_user_tree_visibility(
            self.conn, self.sam["id"], "cyber-curriculum", False, two_tree_catalog
        )
        self.assertEqual(rem_res["visible_tree_ids"], ["life-curriculum"])
        self.assertEqual(rem_res["unpinned_count"], 1)
        self.assertEqual(rem_res["active_skill_ids"], [])

        st_after_hide = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        self.assertEqual(st_after_hide["progress_summary"]["by_tree"]["cyber-curriculum"], summary_before)
        self.assertEqual([(b["kind"], b["id"]) for b in st_after_hide["badges"]], badges_before)
        cyber_meta = next(t for t in st_after_hide["trees"] if t["id"] == "cyber-curriculum")
        self.assertFalse(cyber_meta["visible"])
        self.assertEqual(cyber_meta["earned_skill_count"], 1)
        self.assertGreaterEqual(cyber_meta["earned_badge_count"], 1)

        # Sam's Level-4 mentoring authority on net.packets remains active for PeerA even while hidden!
        st_peer = ledger.build_learner_state(self.conn, self.peer_a["id"], two_tree_catalog)
        approver_ids = [a["id"] for a in st_peer["eligible_approvers_by_skill"].get("net.packets", [])]
        self.assertIn(self.sam["id"], approver_ids)

        # 4. Existing learner with progress in secondary tree (no explicit pref row) sees it automatically
        ledger.grant_endorsement(
            self.conn, self.peer_a["id"], "net.packets", 2.0, self.admin["id"], two_tree_catalog
        )
        st_peer2 = ledger.build_learner_state(self.conn, self.peer_a["id"], two_tree_catalog)
        self.assertEqual(st_peer2["visible_tree_ids"], ["life-curriculum", "cyber-curriculum"])

        # 5. Pinning a skill in an explicitly hidden tree restores that tree to visible=True
        ledger.toggle_active_skill(self.conn, self.sam["id"], "net.packets", catalog=two_tree_catalog)
        st_sam_repin = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        self.assertIn("cyber-curriculum", st_sam_repin["visible_tree_ids"])

        # 6. Fallback safety net: if learner's sole visible tree is removed by Admin, remaining tree shows
        ledger.set_user_tree_visibility(
            self.conn, self.sam["id"], "life-curriculum", False, two_tree_catalog
        )
        one_tree_cat = dict(two_tree_catalog)
        one_tree_cat["trees"] = [two_tree_catalog["trees"][0]]
        st_fallback = ledger.build_learner_state(self.conn, self.sam["id"], one_tree_cat)
        self.assertEqual(st_fallback["visible_tree_ids"], ["life-curriculum"])


if __name__ == "__main__":
    unittest.main()
