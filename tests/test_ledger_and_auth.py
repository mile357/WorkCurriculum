"""Unit tests for Marzano ledger, two-peer quorum, rollbacks, celebrations, tree visibility, and progress_summary."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lc_engine import auth, authz, db, ledger, org
from lc_engine.identity import local, sessions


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
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()

    def test_bootstrap_and_session_lifecycle(self) -> None:
        tok_setup = local.ensure_setup_token(self.conn, print_banner=False)
        self.assertIsNotNone(tok_setup)

        with self.assertRaises(auth.ValidationError):
            local.bootstrap_super_admin(self.conn, tok_setup, "   ", "admin", "valid passphrase 123")
        with self.assertRaises(auth.ValidationError):
            local.bootstrap_super_admin(self.conn, tok_setup, "A" * 65, "admin", "valid passphrase 123")

        admin, token = local.bootstrap_super_admin(
            self.conn, tok_setup, "  Parent   One ", "parent.one", "valid passphrase 123"
        )
        self.assertEqual(admin["display_name"], "Parent One")
        self.assertTrue(admin["is_super_admin"])
        self.assertTrue(token)

        with self.assertRaises(auth.ConflictError):
            local.bootstrap_super_admin(self.conn, tok_setup, "Second", "second", "valid passphrase 123")

        session_user = sessions.get_session_user(self.conn, token)
        self.assertIsNotNone(session_user)
        self.assertEqual(session_user["id"], admin["id"])

        sessions.revoke_session(self.conn, token)
        self.assertIsNone(sessions.get_session_user(self.conn, token))

    def test_last_admin_and_self_archive_protection(self) -> None:
        admin1 = org.create_user(self.conn, "Admin1", is_super_admin=True, username="admin1", password="admin1 passphrase")
        learner = org.create_user(self.conn, "Learner1", username="learner1", password="learner1 passphrase")

        with self.assertRaises(auth.ConflictError):
            org.update_user(self.conn, admin1["id"], is_super_admin=False)
        with self.assertRaises(auth.ConflictError):
            org.archive_user(self.conn, admin1["id"], acting_admin_id=admin1["id"])

        admin2 = org.create_user(self.conn, "Admin2", is_super_admin=True, username="admin2", password="admin2 passphrase")
        with self.assertRaises(auth.ConflictError):
            org.archive_user(self.conn, admin2["id"], acting_admin_id=admin2["id"])

        demoted = org.update_user(self.conn, admin1["id"], is_super_admin=False)
        self.assertFalse(demoted["is_super_admin"])

        with self.assertRaises(auth.ConflictError):
            org.update_user(self.conn, admin2["id"], is_super_admin=False)
        with self.assertRaises(auth.ConflictError):
            org.archive_user(self.conn, admin2["id"], acting_admin_id=learner["id"])

        archived = org.archive_user(self.conn, learner["id"], acting_admin_id=admin2["id"])
        self.assertIsNotNone(archived["archived_at"])
        with self.assertRaises(auth.AuthError):
            local.login_with_password(self.conn, "learner1", "learner1 passphrase")

        restored = org.restore_user(self.conn, learner["id"])
        self.assertIsNone(restored["archived_at"])
        ok_login = local.login_with_password(self.conn, "learner1", "learner1 passphrase")
        self.assertEqual(ok_login["user"]["id"], learner["id"])

        org.update_user(self.conn, admin1["id"], is_super_admin=True)
        org.archive_user(self.conn, admin1["id"], acting_admin_id=admin2["id"])
        with self.assertRaises(auth.ConflictError):
            org.update_user(self.conn, admin2["id"], is_super_admin=False)


class TestLedgerScaleQuorumRollbacksAndProgress(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "ledger.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.catalog = _make_test_catalog()
        self.admin = org.create_user(
            self.conn, "Admin", is_super_admin=True, username="admin", password="admin passphrase 123"
        )
        self.sam = org.create_user(
            self.conn, "Sam", username="sam", password="sam passphrase 1234"
        )
        self.peer_a = org.create_user(
            self.conn, "PeerA", mentor_listing_opt_in=True, username="peera", password="peera passphrase 12"
        )
        self.peer_b = org.create_user(
            self.conn, "PeerB", mentor_listing_opt_in=True, username="peerb", password="peerb passphrase 12"
        )
        self.peer_c = org.create_user(
            self.conn, "PeerC", mentor_listing_opt_in=True, username="peerc", password="peerc passphrase 12"
        )
        self.peer_l35 = org.create_user(
            self.conn, "PeerL35", mentor_listing_opt_in=True, username="peerl35", password="peerl35 passphrase"
        )

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()

    def test_marzano_half_step_validation_and_level_x2_storage(self) -> None:
        for valid in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0):
            x2 = ledger.level_to_x2(valid, allow_zero=False)
            self.assertEqual(x2, int(round(valid * 2)))
            self.assertEqual(ledger.x2_to_level(x2), valid)

        for invalid in (0.0, 2.3, 4.5, -0.5, 1.25, True, False, None, "abc", float("nan")):
            with self.assertRaises(auth.ValidationError):
                ledger.level_to_x2(invalid, allow_zero=False)

        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.5, self.admin["id"], self.catalog)
        row = self.conn.execute(
            "SELECT level_x2, approver_authority FROM endorsements WHERE learner_id = ? AND skill_id = ?",
            (self.sam["id"], "d1.prereq"),
        ).fetchone()
        self.assertEqual(row["level_x2"], 7)
        self.assertEqual(row["approver_authority"], "guide")

    def test_authority_and_two_peer_quorum_and_partial_overlap(self) -> None:
        for p in (self.peer_a, self.peer_b, self.peer_c):
            ledger.grant_endorsement(self.conn, p["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog)
        ledger.grant_endorsement(self.conn, self.peer_l35["id"], "d1.prereq", 3.5, self.admin["id"], self.catalog)

        # Reject L3.5 peer & self-endorsement & >3.0 peer
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(
                self.conn, self.sam["id"], "d1.prereq", 2.0, self.peer_l35["id"], self.catalog, via_signoff_request=True
            )
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.peer_a["id"], "d1.prereq", 2.0, self.peer_a["id"], self.catalog)
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(self.conn, self.admin["id"], "d1.prereq", 2.0, self.admin["id"], self.catalog)
        for too_high in (3.5, 4.0):
            with self.assertRaises(auth.ForbiddenError):
                ledger.grant_endorsement(
                    self.conn, self.sam["id"], "d1.prereq", too_high, self.peer_a["id"], self.catalog, via_signoff_request=True
                )

        # 1 L4 peer (PeerA=3.0 via signoff_request) -> achieved 0.0, pending 1/2 toward 3.0
        r1 = ledger.create_signoff_request(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_a["id"], self.catalog)
        ledger.resolve_signoff_request(self.conn, r1["id"], self.peer_a["id"], "approve", self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 0.0)
        self.assertEqual(standing["pending_peer_endorsement"]["target_level"], 3.0)
        self.assertEqual(standing["pending_peer_endorsement"]["count"], 1)

        # Same peer endorsing again does NOT satisfy quorum
        r1b = ledger.create_signoff_request(self.conn, self.sam["id"], "d1.prereq", 2.5, self.peer_a["id"], self.catalog)
        ledger.resolve_signoff_request(self.conn, r1b["id"], self.peer_a["id"], "approve", self.catalog)
        self.assertEqual(ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]["achieved_level"], 0.0)

        # Partial overlap: PeerB=2.5 -> achieved 2.5 + 1/2 pending toward 3.0
        r2 = ledger.create_signoff_request(self.conn, self.sam["id"], "d1.prereq", 2.5, self.peer_b["id"], self.catalog)
        ledger.resolve_signoff_request(self.conn, r2["id"], self.peer_b["id"], "approve", self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 2.5)
        self.assertEqual(standing["pending_peer_endorsement"]["target_level"], 3.0)
        self.assertEqual(standing["pending_peer_endorsement"]["approvers"][0]["id"], self.peer_a["id"])

        # PeerC=3.0 -> achieved 3.0, no pending!
        r3 = ledger.create_signoff_request(self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_c["id"], self.catalog)
        ledger.resolve_signoff_request(self.conn, r3["id"], self.peer_c["id"], "approve", self.catalog)
        standing = ledger.get_learner_standings(self.conn, self.sam["id"])["d1.prereq"]
        self.assertEqual(standing["achieved_level"], 3.0)
        self.assertIsNone(standing["pending_peer_endorsement"])

    def test_revoking_peer_who_loses_l4_status_and_locked_suspended_l4(self) -> None:
        ledger.grant_endorsement(self.conn, self.peer_a["id"], "d1.prereq", 4.0, self.admin["id"], self.catalog)
        ledger.grant_endorsement(self.conn, self.peer_a["id"], "d2.downstream", 4.0, self.admin["id"], self.catalog)

        st0 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog, viewer=self.sam)
        by_sid0 = {s["id"]: s for s in st0["skills"]}
        self.assertIn(self.peer_a["id"], [c["id"] for c in by_sid0["d1.prereq"]["approval"]["chips"]])
        self.assertIn(self.peer_a["id"], [c["id"] for c in by_sid0["d2.downstream"]["approval"]["chips"]])

        ledger.commit_rollback(
            self.conn,
            admin_id=self.admin["id"],
            mode="single",
            target_approver_a=self.admin["id"],
            skill_id="d1.prereq",
            reason="Revoke prereq",
        )
        st1 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog, viewer=self.sam)
        by_sid1 = {s["id"]: s for s in st1["skills"]}
        self.assertNotIn(self.peer_a["id"], [c["id"] for c in by_sid1["d1.prereq"]["approval"]["chips"]])
        self.assertNotIn(self.peer_a["id"], [c["id"] for c in by_sid1["d2.downstream"]["approval"]["chips"]])
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(
                self.conn, self.sam["id"], "d1.prereq", 2.0, self.peer_a["id"], self.catalog, via_signoff_request=True
            )
        with self.assertRaises(auth.ForbiddenError):
            ledger.grant_endorsement(
                self.conn, self.sam["id"], "d2.downstream", 2.0, self.peer_a["id"], self.catalog, via_signoff_request=True
            )

    def test_rollback_single_pair_filters_preview_and_undo(self) -> None:
        for sid in ("d1.prereq", "d1.extra"):
            for p in (self.peer_a, self.peer_b, self.peer_c):
                ledger.grant_endorsement(self.conn, p["id"], sid, 4.0, self.admin["id"], self.catalog)

        e_ab_1 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_a["id"], self.catalog, via_signoff_request=True
        )
        e_ab_2 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.prereq", 3.0, self.peer_b["id"], self.catalog, via_signoff_request=True
        )
        e_ac_1 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.extra", 2.0, self.peer_a["id"], self.catalog, via_signoff_request=True
        )
        e_ac_2 = ledger.grant_endorsement(
            self.conn, self.sam["id"], "d1.extra", 2.0, self.peer_c["id"], self.catalog, via_signoff_request=True
        )
        ledger.grant_endorsement(self.conn, self.sam["id"], "d2.downstream", 3.5, self.admin["id"], self.catalog)

        with self.conn:
            self.conn.execute("UPDATE endorsements SET created_at = '2026-01-10T12:00:00Z' WHERE id IN (?, ?)", (e_ab_1["id"], e_ab_2["id"]))
            self.conn.execute("UPDATE endorsements SET created_at = '2026-02-10T12:00:00Z' WHERE id IN (?, ?)", (e_ac_1["id"], e_ac_2["id"]))

        preview = ledger.preview_rollback(
            self.conn,
            mode="pair",
            target_approver_a=self.peer_a["id"],
            target_approver_b=self.peer_b["id"],
            catalog=self.catalog,
        )
        self.assertEqual(preview["affected_endorsement_count"], 2)
        self.assertEqual(set(preview["affected_endorsement_ids"]), {e_ab_1["id"], e_ab_2["id"]})
        self.assertEqual(preview["total_newly_suspended"], 1)
        state_before = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(state_before["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)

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

        state_after = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        by_sid = {s["id"]: s for s in state_after["skills"]}
        self.assertEqual(by_sid["d1.prereq"]["effective_level"], 0.0)
        self.assertEqual(by_sid["d1.extra"]["effective_level"], 2.0)
        self.assertEqual(by_sid["d2.downstream"]["status"], "locked_suspended")
        self.assertEqual(by_sid["d2.downstream"]["achieved_level"], 3.5)
        self.assertEqual(by_sid["d2.downstream"]["effective_level"], 0.0)

        undone = ledger.undo_rollback(self.conn, batch_id, self.admin["id"])
        self.assertEqual(undone["restored_count"], 2)
        state_restored = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(state_restored["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)

        with self.assertRaises(auth.ConflictError):
            ledger.undo_rollback(self.conn, batch_id, self.admin["id"])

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

    def test_degamified_progress_summary_and_no_double_counting(self) -> None:
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog)
        st1 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        for absent_key in ("rpg", "rank_ladder", "xp_history", "eligible_approvers_by_skill"):
            self.assertNotIn(absent_key, st1)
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

        ledger.grant_endorsement(self.conn, self.sam["id"], "d2.downstream", 3.0, self.admin["id"], self.catalog)
        st2 = ledger.build_learner_state(self.conn, self.sam["id"], self.catalog)
        self.assertEqual(st2["progress_summary"]["by_tree"]["core"]["proficient_count"], 2)
        self.assertEqual(st2["progress_summary"]["by_tree"]["core"]["domains_complete_count"], 1)

        admin_rows = ledger.list_admin_users_with_stats(self.conn, self.catalog)
        sam_row = next(u for u in admin_rows if u["id"] == self.sam["id"])
        for forbidden in ("total_xp", "level", "rank_title", "l4_count"):
            self.assertNotIn(forbidden, sam_row)

    def test_placement_quiz_clamp_and_review(self) -> None:
        sub1 = ledger.submit_placement_quiz(
            self.conn, self.sam["id"], "d1", [{"skill_id": "d1.prereq", "proposed_level": 1.0}], self.catalog
        )
        sub2 = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 4.0, "score": "3/3"}],
            self.catalog,
        )
        self.assertNotEqual(sub1["id"], sub2["id"])
        self.assertEqual(sub2["proposals"][0]["proposed_level"], 2.0)

        # Peer cannot confirm immediately
        with self.assertRaises(auth.ForbiddenError):
            ledger.submit_placement_quiz(
                self.conn,
                self.sam["id"],
                "d1",
                [{"skill_id": "d1.prereq", "proposed_level": 2.0}],
                self.catalog,
                confirmed_by_admin_id=self.peer_a["id"],
            )

        # Self cannot confirm immediately even as Admin!
        with self.assertRaises(auth.ForbiddenError):
            ledger.submit_placement_quiz(
                self.conn,
                self.admin["id"],
                "d1",
                [{"skill_id": "d1.prereq", "proposed_level": 2.0}],
                self.catalog,
                confirmed_by_admin_id=self.admin["id"],
            )

        # Admin confirms Sam's check immediately
        sub_conf = ledger.submit_placement_quiz(
            self.conn,
            self.sam["id"],
            "d1",
            [{"skill_id": "d1.prereq", "proposed_level": 3.5}],
            self.catalog,
            confirmed_by_admin_id=self.admin["id"],
        )
        self.assertEqual(sub_conf["status"], "reviewed")
        self.assertEqual(sub_conf["proposals"][0]["proposed_level"], 2.0)
        self.assertEqual(ledger.list_pending_placements(self.conn, self.catalog, viewer=self.admin), [])

    def test_celebrations_watermark_and_security_invalidation(self) -> None:
        ledger.grant_endorsement(self.conn, self.sam["id"], "d1.prereq", 3.0, self.admin["id"], self.catalog)
        st_admin_view = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer=self.admin
        )
        self.assertFalse(st_admin_view["celebrations"]["pending_home"]["has_any"])
        self.assertNotIn("progress_summary", st_admin_view)

        st_self = ledger.build_learner_state(
            self.conn, self.sam["id"], self.catalog, viewer=self.sam
        )
        self.assertTrue(st_self["celebrations"]["pending_home"]["has_any"])
        self.assertTrue(st_self["celebrations"]["pending_map"]["has_any"])
        after_both = ledger.acknowledge_celebrations(self.conn, self.sam["id"], self.catalog, scope="both")
        self.assertFalse(after_both["pending_home"]["has_any"])
        self.assertFalse(after_both["pending_map"]["has_any"])

        # Changing password invalidates active sessions
        login_res = local.login_with_password(self.conn, "sam", "sam passphrase 1234")
        tok = login_res["session_token"]
        self.assertIsNotNone(sessions.get_session_user(self.conn, tok))
        org.update_user(self.conn, self.sam["id"], password="new sam passphrase 5678")
        self.assertIsNone(sessions.get_session_user(self.conn, tok))

    def test_user_tree_visibility_non_destructive(self) -> None:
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
                },
                {
                    "id": "cyber-curriculum",
                    "name": "CyberCurriculum",
                    "description": "Hands-on cybersecurity.",
                    "pack_ids": ["cyber"],
                    "domain_ids": ["net"],
                },
            ],
            "domains": {
                "d1": {"id": "d1", "name": "Roots", "short_name": "Roots", "ring": 1, "order": 1, "pack_id": "life-ring-1", "unlock_rules": None},
                "net": {"id": "net", "name": "Networking", "short_name": "Networking", "ring": 1, "order": 1, "pack_id": "cyber", "unlock_rules": None},
            },
            "skills": {
                "d1.knots": {"id": "d1.knots", "domain_id": "d1", "pack_id": "life-ring-1", "name": "Knots", "summary": "Tie knots", "order": 1, "unlock_rules": None, "scale": _make_scale()},
                "net.packets": {"id": "net.packets", "domain_id": "net", "pack_id": "cyber", "name": "Packet Basics", "summary": "Inspect packets", "order": 1, "unlock_rules": None, "scale": _make_scale()},
            },
            "quizzes": {},
            "icons": {},
        }

        st0 = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        self.assertEqual(st0["visible_tree_ids"], ["life-curriculum"])
        ledger.set_user_tree_visibility(self.conn, self.sam["id"], "cyber-curriculum", True, two_tree_catalog)
        ledger.grant_endorsement(self.conn, self.sam["id"], "net.packets", 4.0, self.admin["id"], two_tree_catalog)
        ledger.toggle_active_skill(self.conn, self.sam["id"], "net.packets", catalog=two_tree_catalog)
        rem = ledger.set_user_tree_visibility(self.conn, self.sam["id"], "cyber-curriculum", False, two_tree_catalog)
        self.assertEqual(rem["visible_tree_ids"], ["life-curriculum"])
        self.assertEqual(rem["unpinned_count"], 1)
        st_after = ledger.build_learner_state(self.conn, self.sam["id"], two_tree_catalog)
        self.assertEqual(st_after["progress_summary"]["by_tree"]["cyber-curriculum"]["advanced_count"], 1)


if __name__ == "__main__":
    unittest.main()
