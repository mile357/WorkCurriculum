"""Comprehensive TDD authorization matrix tests across 12-user 4-level org, grants, mentors, and curriculum authors."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from lc_engine import authz, db, db_packs, ledger, org
from lc_engine.errors import ForbiddenError, NotFoundError, ValidationError


def _scale():
    return {
        "2.0": {"label": "Foundational", "criteria": ["Explains basics."]},
        "3.0": {"label": "Proficient", "criteria": ["Executes solo."]},
        "4.0": {"label": "Advanced", "criteria": ["Coaches others."]},
    }


def _make_catalog():
    return {
        "packs": {"core": {"id": "core", "name": "Core", "version": "1.0.0"}},
        "trees": [
            {
                "id": "work-core",
                "name": "Work Core",
                "description": "Core skills",
                "pack_ids": ["core"],
                "domain_ids": ["d1"],
            }
        ],
        "domains": {
            "d1": {
                "id": "d1",
                "name": "Engineering",
                "short_name": "Eng",
                "ring": 1,
                "order": 1,
                "unlock_rules": None,
            }
        },
        "skills": {
            "d1.triage": {
                "id": "d1.triage",
                "domain_id": "d1",
                "pack_id": "core",
                "name": "Incident Triage",
                "summary": "Triage incidents cleanly.",
                "order": 1,
                "unlock_rules": None,
                "scale": _scale(),
            },
            "d1.reviews": {
                "id": "d1.reviews",
                "domain_id": "d1",
                "pack_id": "core",
                "name": "Code Reviews",
                "summary": "Review PRs constructively.",
                "order": 2,
                "unlock_rules": None,
                "scale": _scale(),
            },
        },
        "quizzes": {
            "d1": {
                "schema_version": 2,
                "domain_id": "d1",
                "title": "Eng Check",
                "max_level": 2.0,
                "skill_checks": [],
            }
        },
        "icons": {},
    }


class TestAuthzMatrix(unittest.TestCase):
    """12-user org across 4 reporting levels + dotted-line grant + expired/revoked grants + mentors + curriculum author."""

    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "authz_matrix.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.catalog = _make_catalog()

        # Build 12-user org:
        # Level 0: Super Admin (root, outside line chain of VP Eng) + Curriculum Author (isolated)
        self.super_admin = org.create_user(self.conn, "Super Admin", is_super_admin=True)
        self.curr_author = org.create_user(self.conn, "Curriculum Author", can_author_curricula=True)

        # Level 1: VP Eng (manages Dir A and Dir B)
        self.vp = org.create_user(self.conn, "VP Eng", job_title="VP Engineering")
        # Level 2: Dir A (L2) and Dir B (L2 sibling)
        self.dir_a = org.create_user(self.conn, "Dir A", manager_id=self.vp["id"])
        self.dir_b = org.create_user(self.conn, "Dir B", manager_id=self.vp["id"])
        # Level 3: Mgr A1 (under Dir A), Mgr B1 (under Dir B)
        self.mgr_a1 = org.create_user(self.conn, "Mgr A1", manager_id=self.dir_a["id"])
        self.mgr_b1 = org.create_user(self.conn, "Mgr B1", manager_id=self.dir_b["id"])
        # Level 4: IC A1a, IC A1b (siblings under Mgr A1), IC B1a (under Mgr B1)
        self.ic_a1a = org.create_user(self.conn, "IC A1a", manager_id=self.mgr_a1["id"])
        self.ic_a1b = org.create_user(self.conn, "IC A1b", manager_id=self.mgr_a1["id"])
        self.ic_b1a = org.create_user(self.conn, "IC B1a", manager_id=self.mgr_b1["id"])
        # Peer Mentors in unrelated branch (also under Dir B)
        self.mentor_opt_in = org.create_user(
            self.conn, "Mentor OptIn", manager_id=self.dir_b["id"], mentor_listing_opt_in=True
        )
        self.mentor_opt_out = org.create_user(
            self.conn, "Mentor OptOut", manager_id=self.dir_b["id"], mentor_listing_opt_in=False
        )

        # Give both mentors L4 on d1.triage (via Super Admin)
        ledger.grant_endorsement(
            self.conn, self.mentor_opt_in["id"], "d1.triage", 4.0, self.super_admin["id"], self.catalog
        )
        ledger.grant_endorsement(
            self.conn, self.mentor_opt_out["id"], "d1.triage", 4.0, self.super_admin["id"], self.catalog
        )

        # Active visibility grant: Dir B can see IC A1a's subtree (include_subtree=True)
        self.active_grant = org.create_visibility_grant(
            self.conn,
            viewer_id=self.dir_b["id"],
            subject_root_id=self.ic_a1a["id"],
            include_subtree=True,
            granted_by=self.super_admin["id"],
            expires_days=30,
        )
        # Expired grant for Mgr B1 -> IC A1b (inserted directly in past)
        past_iso = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now_iso = db.utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO visibility_grants (viewer_id, subject_root_id, include_subtree, granted_by, created_at, expires_at, revoked_at)
                VALUES (?, ?, 1, ?, ?, ?, NULL)
                """,
                (self.mgr_b1["id"], self.ic_a1b["id"], self.super_admin["id"], now_iso, past_iso),
            )
            # Revoked grant for IC B1a -> IC A1b
            rev_grant = org.create_visibility_grant(
                self.conn,
                viewer_id=self.ic_b1a["id"],
                subject_root_id=self.ic_a1b["id"],
                include_subtree=True,
                granted_by=self.super_admin["id"],
                expires_days=30,
            )
        org.revoke_visibility_grant(self.conn, rev_grant["id"], actor_id=self.super_admin["id"])

        # Refresh serialized user dicts so `has_reports` is accurate
        self.super_admin = org.get_user_by_id(self.conn, self.super_admin["id"])
        self.curr_author = org.get_user_by_id(self.conn, self.curr_author["id"])
        self.vp = org.get_user_by_id(self.conn, self.vp["id"])
        self.dir_a = org.get_user_by_id(self.conn, self.dir_a["id"])
        self.dir_b = org.get_user_by_id(self.conn, self.dir_b["id"])
        self.mgr_a1 = org.get_user_by_id(self.conn, self.mgr_a1["id"])
        self.mgr_b1 = org.get_user_by_id(self.conn, self.mgr_b1["id"])
        self.ic_a1a = org.get_user_by_id(self.conn, self.ic_a1a["id"])
        self.ic_a1b = org.get_user_by_id(self.conn, self.ic_a1b["id"])
        self.ic_b1a = org.get_user_by_id(self.conn, self.ic_b1a["id"])
        self.mentor_opt_in = org.get_user_by_id(self.conn, self.mentor_opt_in["id"])
        self.mentor_opt_out = org.get_user_by_id(self.conn, self.mentor_opt_out["id"])

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()

    def test_visibility_matrix_4_levels_grants_and_curriculum_author(self) -> None:
        all_users = [
            self.super_admin,
            self.curr_author,
            self.vp,
            self.dir_a,
            self.dir_b,
            self.mgr_a1,
            self.mgr_b1,
            self.ic_a1a,
            self.ic_a1b,
            self.ic_b1a,
            self.mentor_opt_in,
            self.mentor_opt_out,
        ]
        all_ids = {u["id"] for u in all_users}

        expected_visible = {
            self.super_admin["id"]: all_ids,
            # Curriculum Author has ZERO people visibility outside self
            self.curr_author["id"]: {self.curr_author["id"]},
            self.vp["id"]: {
                self.vp["id"],
                self.dir_a["id"],
                self.dir_b["id"],
                self.mgr_a1["id"],
                self.mgr_b1["id"],
                self.ic_a1a["id"],
                self.ic_a1b["id"],
                self.ic_b1a["id"],
                self.mentor_opt_in["id"],
                self.mentor_opt_out["id"],
            },
            self.dir_a["id"]: {
                self.dir_a["id"],
                self.mgr_a1["id"],
                self.ic_a1a["id"],
                self.ic_a1b["id"],
            },
            # Dir B sees own subtree PLUS IC A1a via active visibility grant (NOT IC A1b!)
            self.dir_b["id"]: {
                self.dir_b["id"],
                self.mgr_b1["id"],
                self.ic_b1a["id"],
                self.mentor_opt_in["id"],
                self.mentor_opt_out["id"],
                self.ic_a1a["id"],
            },
            self.mgr_a1["id"]: {self.mgr_a1["id"], self.ic_a1a["id"], self.ic_a1b["id"]},
            # Mgr B1 has expired grant to IC A1b -> denied!
            self.mgr_b1["id"]: {self.mgr_b1["id"], self.ic_b1a["id"]},
            # ICs see ONLY self (ancestors & siblings hidden)
            self.ic_a1a["id"]: {self.ic_a1a["id"]},
            # IC B1a has revoked grant to IC A1b -> denied!
            self.ic_b1a["id"]: {self.ic_b1a["id"]},
        }

        for viewer in all_users:
            if viewer["id"] not in expected_visible:
                continue
            vis = authz.visible_subject_ids(self.conn, viewer)
            self.assertEqual(
                vis,
                expected_visible[viewer["id"]],
                f"Visibility mismatch for {viewer['display_name']}",
            )
            for subject in all_users:
                allowed = subject["id"] in expected_visible[viewer["id"]]
                self.assertEqual(
                    authz.can_view_progress(self.conn, viewer, subject["id"]),
                    allowed,
                    f"{viewer['display_name']} -> {subject['display_name']}",
                )

        # Curriculum Author capability vs Org Admin capability
        self.assertTrue(authz.can_manage_curriculum(self.curr_author))
        self.assertFalse(authz.can_admin_org(self.curr_author))
        self.assertTrue(authz.can_manage_curriculum(self.super_admin))
        self.assertTrue(authz.can_admin_org(self.super_admin))
        self.assertFalse(authz.can_manage_curriculum(self.vp))

    def test_progress_summary_only_on_self_and_never_on_manager_view(self) -> None:
        self_state = ledger.build_learner_state(
            self.conn, self.ic_a1a["id"], self.catalog, viewer=self.ic_a1a
        )
        self.assertTrue(self_state["viewer"]["is_self"])
        self.assertIn("progress_summary", self_state)

        mgr_state = ledger.build_learner_state(
            self.conn, self.ic_a1a["id"], self.catalog, viewer=self.vp
        )
        self.assertFalse(mgr_state["viewer"]["is_self"])
        self.assertNotIn("progress_summary", mgr_state)
        self.assertNotIn("eligible_approvers_by_skill", mgr_state)

    def test_endorsement_authority_matrix_and_self_ban(self) -> None:
        # 1. Self-sign-off banned for ALL users including Super Admin and VP
        for actor in (self.super_admin, self.vp, self.mgr_a1, self.ic_a1a, self.mentor_opt_in):
            allowed, _, _ = authz.can_endorse(
                self.conn, actor, actor["id"], "d1.triage", 4, self.catalog
            )
            self.assertFalse(allowed, f"Self-endorsement must be banned for {actor['display_name']}")
            with self.assertRaises(ForbiddenError):
                ledger.grant_endorsement(
                    self.conn, actor["id"], "d1.triage", 2.0, actor["id"], self.catalog
                )

        # 2. Line manager at ANY depth (Mgr A1, Dir A, VP) can endorse 4.0 unilaterally WITHOUT holding >=3.0
        for mgr in (self.mgr_a1, self.dir_a, self.vp):
            ok, auth_type, _ = authz.can_endorse(
                self.conn, mgr, self.ic_a1a["id"], "d1.reviews", 8, self.catalog
            )
            self.assertTrue(ok)
            self.assertEqual(auth_type, "line")

        res_line = ledger.grant_endorsement(
            self.conn, self.ic_a1a["id"], "d1.reviews", 4.0, self.vp["id"], self.catalog
        )
        self.assertEqual(res_line["approver_authority"], "line")

        # 3. Super Admin can endorse non-self at 4.0 unilaterally as 'guide'
        ok_sa, auth_sa, _ = authz.can_endorse(
            self.conn, self.super_admin, self.ic_a1b["id"], "d1.reviews", 8, self.catalog
        )
        self.assertTrue(ok_sa)
        self.assertEqual(auth_sa, "guide")

        # 4. Sibling or unrelated manager cannot endorse without being in line chain or L4 peer
        ok_sib, _, _ = authz.can_endorse(
            self.conn, self.ic_a1b, self.ic_a1a["id"], "d1.triage", 4, self.catalog
        )
        self.assertFalse(ok_sib)
        ok_dir_b, _, _ = authz.can_endorse(
            self.conn, self.dir_b, self.ic_a1a["id"], "d1.triage", 4, self.catalog
        )
        self.assertFalse(ok_dir_b)  # visibility_grant grants read, NOT endorsement authority!

        # 5. Peer Mentor (L4 on d1.triage) CANNOT endorse directly without an open signoff_request
        ok_peer_direct, _, _ = authz.can_endorse(
            self.conn, self.mentor_opt_in, self.ic_a1a["id"], "d1.triage", 6, self.catalog
        )
        self.assertFalse(ok_peer_direct)

    def test_single_skill_peer_request_scope_and_opt_in_discovery(self) -> None:
        # Approval chips on IC A1a's d1.triage:
        # - Upward line chain: Mgr A1, Dir A, VP (NO Super Admin because IC A1a has managers above!)
        # - Opted-in L4 Peer Mentor: Mentor OptIn ONLY (NOT Mentor OptOut!)
        st_ic = ledger.build_learner_state(
            self.conn, self.ic_a1a["id"], self.catalog, viewer=self.ic_a1a
        )
        triage_sk = next(s for s in st_ic["skills"] if s["id"] == "d1.triage")
        chips = triage_sk["approval"]["chips"]
        chip_ids = {c["id"] for c in chips}
        self.assertEqual(
            chip_ids,
            {self.mgr_a1["id"], self.dir_a["id"], self.vp["id"], self.mentor_opt_in["id"]},
        )
        self.assertNotIn(self.super_admin["id"], chip_ids)
        self.assertNotIn(self.mentor_opt_out["id"], chip_ids)
        self.assertNotIn(self.ic_a1a["id"], chip_ids)

        # Break-glass Super Admin chip appears ONLY when subject has no manager above them (e.g. VP Eng)
        st_vp = ledger.build_learner_state(self.conn, self.vp["id"], self.catalog, viewer=self.vp)
        vp_triage = next(s for s in st_vp["skills"] if s["id"] == "d1.triage")
        vp_chip_ids = {c["id"] for c in vp_triage["approval"]["chips"]}
        self.assertIn(self.super_admin["id"], vp_chip_ids)

        # Cannot create signoff_request to non-opted-in L4 mentor or > 3.0 to peer mentor
        with self.assertRaises(ForbiddenError):
            ledger.create_signoff_request(
                self.conn, self.ic_a1a["id"], "d1.triage", 3.0, self.mentor_opt_out["id"], self.catalog
            )
        with self.assertRaises(ForbiddenError):
            ledger.create_signoff_request(
                self.conn, self.ic_a1a["id"], "d1.triage", 3.5, self.mentor_opt_in["id"], self.catalog
            )

        # Create open signoff_request to opted-in Peer Mentor for d1.triage at 3.0
        req = ledger.create_signoff_request(
            self.conn, self.ic_a1a["id"], "d1.triage", 3.0, self.mentor_opt_in["id"], self.catalog
        )
        # While open: Peer Mentor can view SINGLE SKILL d1.triage, NOT d1.reviews, NOT full tree!
        self.assertFalse(authz.can_view_progress(self.conn, self.mentor_opt_in, self.ic_a1a["id"]))
        self.assertTrue(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1a["id"], "d1.triage")
        )
        self.assertFalse(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1a["id"], "d1.reviews")
        )

        # Incoming requests list gives single-skill scale + current_level
        in_reqs = ledger.list_signoff_requests(self.conn, self.mentor_opt_in["id"], self.catalog)["incoming"]
        self.assertEqual(len(in_reqs), 1)
        self.assertEqual(in_reqs[0]["skill_id"], "d1.triage")
        self.assertIn("scale", in_reqs[0])
        self.assertEqual(in_reqs[0]["relation"], "mentor")

        # Resolve request -> endorsement recorded, single-skill read scope disappears immediately!
        resolved = ledger.resolve_signoff_request(
            self.conn, req["id"], self.mentor_opt_in["id"], "approve", self.catalog
        )
        self.assertEqual(resolved["endorsement"]["approver_authority"], "peer")
        self.assertFalse(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1a["id"], "d1.triage")
        )

        # Cancel flow also revokes single-skill read scope
        req2 = ledger.create_signoff_request(
            self.conn, self.ic_a1b["id"], "d1.triage", 2.0, self.mentor_opt_in["id"], self.catalog
        )
        self.assertTrue(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1b["id"], "d1.triage")
        )
        ledger.cancel_signoff_request(self.conn, req2["id"], self.ic_a1b["id"])
        self.assertFalse(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1b["id"], "d1.triage")
        )

    def test_team_view_people_search_and_placements_scoping(self) -> None:
        # Team view for Dir A shows Mgr A1 (with report_count=2), NO mastery counts, NO last_activity
        team_dir_a = ledger.build_team_view(self.conn, self.dir_a, None, self.catalog)
        self.assertEqual([m["id"] for m in team_dir_a["members"]], [self.mgr_a1["id"]])
        mgr_card = team_dir_a["members"][0]
        self.assertTrue(mgr_card["has_reports"])
        self.assertEqual(mgr_card["report_count"], 2)
        for forbidden in ("foundations_count", "proficient_count", "advanced_count", "last_activity"):
            self.assertNotIn(forbidden, mgr_card)

        # Dir A can drill into Mgr A1's team; Dir B CANNOT!
        team_a1 = ledger.build_team_view(self.conn, self.dir_a, self.mgr_a1["id"], self.catalog)
        self.assertEqual([b["id"] for b in team_a1["breadcrumbs"]], [self.dir_a["id"], self.mgr_a1["id"]])
        with self.assertRaises(ForbiddenError):
            ledger.build_team_view(self.conn, self.dir_b, self.mgr_a1["id"], self.catalog)

        # People search subtree is strictly scoped to visible_subject_ids
        found_a1 = ledger.search_people(self.conn, self.mgr_a1, query="IC", scope="subtree")
        self.assertEqual({p["id"] for p in found_a1}, {self.ic_a1a["id"], self.ic_a1b["id"]})
        found_mentors = ledger.search_people(
            self.conn, self.ic_a1a, query="", scope="mentors", skill_id="d1.triage", catalog=self.catalog
        )
        self.assertEqual([m["id"] for m in found_mentors], [self.mentor_opt_in["id"]])

        # Placements list scoped strictly to visible subtree excluding self
        sub_a1a = ledger.submit_placement_quiz(
            self.conn,
            self.ic_a1a["id"],
            "d1",
            [{"skill_id": "d1.triage", "proposed_level": 2.0}],
            self.catalog,
        )
        sub_b1a = ledger.submit_placement_quiz(
            self.conn,
            self.ic_b1a["id"],
            "d1",
            [{"skill_id": "d1.triage", "proposed_level": 2.0}],
            self.catalog,
        )
        sub_mgr_a1 = ledger.submit_placement_quiz(
            self.conn,
            self.mgr_a1["id"],
            "d1",
            [{"skill_id": "d1.triage", "proposed_level": 2.0}],
            self.catalog,
        )
        mgr_a1_visible = ledger.list_pending_placements(self.conn, self.catalog, viewer=self.mgr_a1)
        self.assertEqual([p["id"] for p in mgr_a1_visible], [sub_a1a["id"]])  # excludes own + IC B1a!
        # Mgr A1 cannot review IC B1a's or own submission
        with self.assertRaises(ForbiddenError):
            ledger.review_placement_submission(
                self.conn, sub_b1a["id"], self.mgr_a1["id"], [{"skill_id": "d1.triage", "approved_level": 2.0}], self.catalog
            )
        with self.assertRaises(ForbiddenError):
            ledger.review_placement_submission(
                self.conn, sub_mgr_a1["id"], self.mgr_a1["id"], [{"skill_id": "d1.triage", "approved_level": 2.0}], self.catalog
            )
        # Mgr A1 CAN review IC A1a's submission -> records 'line' endorsement
        rev = ledger.review_placement_submission(
            self.conn, sub_a1a["id"], self.mgr_a1["id"], [{"skill_id": "d1.triage", "approved_level": 2.0}], self.catalog
        )
        self.assertEqual(rev["endorsements_created"], 1)

    def test_security_regressions_grants_oracles_and_skip_level_requests(self) -> None:
        import server

        # P1 #1 & P3: Person-only grant (include_subtree=0) on Mgr A1 does NOT expose Mgr A1's reports in /api/team
        person_only_viewer = org.create_user(self.conn, "HRBP Observer")
        org.create_visibility_grant(
            self.conn,
            viewer_id=person_only_viewer["id"],
            subject_root_id=self.mgr_a1["id"],
            include_subtree=False,
            granted_by=self.super_admin["id"],
            expires_days=30,
        )
        team_po = ledger.build_team_view(
            self.conn, person_only_viewer, self.mgr_a1["id"], self.catalog
        )
        self.assertEqual(team_po["members"], [])
        self.assertEqual(team_po["root"]["report_count"], 0)
        self.assertFalse(team_po["root"]["has_reports"])

        # Non-visible existing vs nonexistent root_id both raise uniform ForbiddenError (no 404/403 oracle)
        with self.assertRaises(ForbiddenError) as e_exist:
            ledger.build_team_view(self.conn, person_only_viewer, self.dir_b["id"], self.catalog)
        with self.assertRaises(ForbiddenError) as e_missing:
            ledger.build_team_view(self.conn, person_only_viewer, 999999, self.catalog)
        self.assertEqual(str(e_exist.exception), str(e_missing.exception))

        # P2 #3: Read-only visibility_grant holder who ALSO holds L4 cannot endorse directly without signoff_request
        ledger.grant_endorsement(
            self.conn, person_only_viewer["id"], "d1.triage", 4.0, self.super_admin["id"], self.catalog
        )
        ok_direct, _, _ = authz.can_endorse(
            self.conn, person_only_viewer, self.mgr_a1["id"], "d1.triage", 2, self.catalog
        )
        self.assertFalse(ok_direct)
        with self.assertRaises(ForbiddenError):
            ledger.grant_endorsement(
                self.conn, self.mgr_a1["id"], "d1.triage", 2.0, person_only_viewer["id"], self.catalog
            )
        st_po = ledger.build_learner_state(
            self.conn, self.mgr_a1["id"], self.catalog, viewer=person_only_viewer
        )
        po_triage = next(s for s in st_po["skills"] if s["id"] == "d1.triage")
        self.assertFalse(po_triage["approval"]["viewer_can_approve"])
        self.assertIsNone(po_triage["approval"]["viewer_max_level"])

        # P2 #4: create_signoff_request gives uniform generic 403 for missing / unopted L4 / non-L4 targets
        err_msgs = set()
        for target_id in (999999, self.mentor_opt_out["id"], self.ic_a1b["id"]):
            with self.assertRaises(ForbiddenError) as exc_ctx:
                ledger.create_signoff_request(
                    self.conn, self.ic_a1a["id"], "d1.triage", 2.0, target_id, self.catalog
                )
            err_msgs.add(str(exc_ctx.exception))
        self.assertEqual(len(err_msgs), 1)

        # P2 #7: Read-only visibility_grant viewer cannot overwrite subject's pending knowledge check
        fake_handler = object.__new__(server.WorkCurriculumHandler)
        fake_handler._read_json_body = lambda: {
            "learner_id": self.mgr_a1["id"],
            "proposals": [{"skill_id": "d1.triage", "proposed_level": 2.0}],
        }
        fake_handler._catalog = lambda _ctx: self.catalog
        ctx = server.RequestContext(
            conn=self.conn,
            packs_dir=None,
            query={},
            params={"domain_id": "d1"},
            user=person_only_viewer,
        )
        with self.assertRaises(ForbiddenError):
            fake_handler.h_quiz_submit(ctx)

        # P2 #8: Skip-level line manager and Super Admin incoming requests carry relation='line' and max_level=4.0
        req_skip = ledger.create_signoff_request(
            self.conn, self.ic_a1a["id"], "d1.triage", 4.0, self.vp["id"], self.catalog
        )
        vp_team = ledger.build_team_view(self.conn, self.vp, None, self.catalog)
        self.assertEqual(len(vp_team["incoming_peer_requests"]), 1)
        self.assertEqual(vp_team["incoming_peer_requests"][0]["id"], req_skip["id"])
        self.assertEqual(vp_team["incoming_peer_requests"][0]["relation"], "line")
        self.assertEqual(vp_team["incoming_peer_requests"][0]["max_level"], 4.0)

        req_sa = ledger.create_signoff_request(
            self.conn, self.vp["id"], "d1.triage", 4.0, self.super_admin["id"], self.catalog
        )
        sa_incoming = ledger.list_signoff_requests(
            self.conn, self.super_admin["id"], self.catalog
        )["incoming"]
        sa_item = next(r for r in sa_incoming if r["id"] == req_sa["id"])
        self.assertEqual(sa_item["relation"], "line")
        self.assertEqual(sa_item["max_level"], 4.0)

    def test_m4_individual_shared_db_packs_assignments_and_import_authz_matrix(self) -> None:
        # 1. can_author_individual_pack: Super Admin + ancestor Line Managers ONLY.
        # Strictly False for can_author_curricula, siblings, unrelated managers, and self!
        self.assertTrue(authz.can_author_individual_pack(self.conn, self.super_admin, self.ic_a1a["id"]))
        self.assertTrue(authz.can_author_individual_pack(self.conn, self.mgr_a1, self.ic_a1a["id"]))
        self.assertTrue(authz.can_author_individual_pack(self.conn, self.dir_a, self.ic_a1a["id"]))
        self.assertTrue(authz.can_author_individual_pack(self.conn, self.vp, self.ic_a1a["id"]))
        self.assertFalse(authz.can_author_individual_pack(self.conn, self.curr_author, self.ic_a1a["id"]))
        self.assertFalse(authz.can_author_individual_pack(self.conn, self.dir_b, self.ic_a1a["id"]))
        self.assertFalse(authz.can_author_individual_pack(self.conn, self.mgr_b1, self.ic_a1a["id"]))
        self.assertFalse(authz.can_author_individual_pack(self.conn, self.ic_a1a, self.ic_a1a["id"]))
        self.assertFalse(authz.can_author_individual_pack(self.conn, self.ic_a1b, self.ic_a1a["id"]))

        # 2. can_view_individual_pack: matches can_view_progress (self, line chain, active grant, super admin)
        self.assertTrue(authz.can_view_individual_pack(self.conn, self.ic_a1a, self.ic_a1a["id"]))
        self.assertTrue(authz.can_view_individual_pack(self.conn, self.mgr_a1, self.ic_a1a["id"]))
        self.assertTrue(authz.can_view_individual_pack(self.conn, self.dir_b, self.ic_a1a["id"]))  # active grant
        self.assertFalse(authz.can_view_individual_pack(self.conn, self.curr_author, self.ic_a1a["id"]))
        self.assertFalse(authz.can_view_individual_pack(self.conn, self.ic_a1b, self.ic_a1a["id"]))

        # 3. can_assign_pack: 'org' requires can_manage_curriculum; 'user'/'subtree' requires Super Admin or ancestor
        self.assertTrue(authz.can_assign_pack(self.conn, self.super_admin, "org", None))
        self.assertTrue(authz.can_assign_pack(self.conn, self.curr_author, "org", None))
        self.assertFalse(authz.can_assign_pack(self.conn, self.vp, "org", None))
        self.assertFalse(authz.can_assign_pack(self.conn, self.curr_author, "user", self.ic_a1a["id"]))
        self.assertFalse(authz.can_assign_pack(self.conn, self.curr_author, "subtree", self.dir_a["id"]))
        self.assertTrue(authz.can_assign_pack(self.conn, self.dir_a, "subtree", self.mgr_a1["id"]))
        self.assertTrue(authz.can_assign_pack(self.conn, self.mgr_a1, "user", self.ic_a1a["id"]))
        self.assertFalse(authz.can_assign_pack(self.conn, self.dir_b, "user", self.ic_a1a["id"]))  # grant != assign

        # 4. Curriculum Author creates shared_db pack, CANNOT create/list/read/import individual packs
        shared = db_packs.create_db_pack(
            self.conn,
            self.curr_author,
            {"pack_id": "sec-ops", "scope": "shared_db", "name": "SecOps Core"},
        )
        self.assertEqual(shared["scope"], "shared_db")
        with self.assertRaises(ForbiddenError):
            db_packs.create_db_pack(
                self.conn,
                self.curr_author,
                {
                    "pack_id": "ind-curr-fail",
                    "scope": "individual",
                    "owner_user_id": self.ic_a1a["id"],
                    "name": "Unauthorized Track",
                },
            )

        # Line Manager (Mgr A1) creates individual pack for IC A1a, CANNOT create shared_db pack
        with self.assertRaises(ForbiddenError):
            db_packs.create_db_pack(
                self.conn,
                self.mgr_a1,
                {"pack_id": "mgr-shared-fail", "scope": "shared_db", "name": "Nope"},
            )
        ind_pack = db_packs.create_db_pack(
            self.conn,
            self.mgr_a1,
            {
                "pack_id": f"ind-u{self.ic_a1a['id']}-plan",
                "scope": "individual",
                "owner_user_id": self.ic_a1a["id"],
                "name": "IC A1a Growth Plan",
            },
        )
        self.assertTrue(ind_pack["pack_id"].startswith("ind-"))

        # list_db_packs strictly hides individual packs from can_author_curricula non-admin!
        author_listed = db_packs.list_db_packs(self.conn, self.curr_author)
        self.assertEqual([p["pack_id"] for p in author_listed], ["sec-ops"])
        with self.assertRaises(ForbiddenError):
            db_packs.get_db_pack(self.conn, self.curr_author, ind_pack["pack_id"])

        # Sibling IC A1b cannot view or mutate IC A1a's individual pack
        with self.assertRaises(ForbiddenError):
            db_packs.get_db_pack(self.conn, self.ic_a1b, ind_pack["pack_id"])
        with self.assertRaises(ForbiddenError):
            db_packs.update_db_pack(
                self.conn, self.ic_a1a, ind_pack["pack_id"], {"name": "Self Edit"}, expected_revision=1
            )

        # Import authz: Curriculum Author cannot import individual pack; Dir B cannot import for IC A1a
        ind_bundle = {
            "scope": "individual",
            "owner_user_id": self.ic_a1a["id"],
            "commit": False,
            "bundle": {
                "pack": {"id": f"ind-u{self.ic_a1a['id']}-imp", "name": "Imported", "version": "1.0.0"},
                "domains": [],
                "skills": [],
            },
        }
        with self.assertRaises(ForbiddenError):
            db_packs.validate_and_import_bundle(self.conn, self.curr_author, ind_bundle)
        with self.assertRaises(ForbiddenError):
            db_packs.validate_and_import_bundle(self.conn, self.dir_b, ind_bundle)
        # Mgr A1 CAN validate+preview individual import for IC A1a
        preview = db_packs.validate_and_import_bundle(self.conn, self.mgr_a1, ind_bundle)
        self.assertTrue(preview["valid"])
        self.assertFalse(preview["committed"])

    def test_m4_p1_assignment_filtering_endorsement_and_ind_pack_oracles_and_h_team_guard(self) -> None:
        import server

        # Setup: shared_db pack with org + user(IC A1a) + subtree(Mgr A1) + user(IC B1a) assignments
        # plus individual pack for IC A1a
        shared = db_packs.create_db_pack(
            self.conn,
            self.curr_author,
            {"pack_id": "shared-sec", "scope": "shared_db", "name": "Shared Sec"},
        )
        r_dom = db_packs.upsert_db_pack_entity(
            self.conn,
            self.curr_author,
            shared["pack_id"],
            "domain",
            "shared-sec-dom",
            {"name": "Shared Sec", "short_name": "Sec", "ring": 1, "order": 1, "description": "Desc"},
            expected_revision=1,
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.curr_author,
            shared["pack_id"],
            "skill",
            "shared-sec-dom.s1",
            {
                "domain_id": "shared-sec-dom",
                "name": "Shared Sec S1",
                "summary": "S",
                "order": 1,
                "scale": _scale(),
            },
            expected_revision=r_dom["revision"],
        )
        a_org = db_packs.create_assignment(self.conn, self.curr_author, shared["pack_id"], "org")
        a_a1a = db_packs.create_assignment(
            self.conn, self.mgr_a1, shared["pack_id"], "user", self.ic_a1a["id"]
        )
        a_sub_a1 = db_packs.create_assignment(
            self.conn, self.dir_a, shared["pack_id"], "subtree", self.mgr_a1["id"]
        )
        a_b1a = db_packs.create_assignment(
            self.conn, self.mgr_b1, shared["pack_id"], "user", self.ic_b1a["id"]
        )
        # Also assign to curr_author directly to verify pure curriculum author ONLY sees org
        a_author = db_packs.create_assignment(
            self.conn, self.super_admin, shared["pack_id"], "user", self.curr_author["id"]
        )

        # --- P1 #1: get_db_pack & list_assignments filter identically ---
        sa_pack = db_packs.get_db_pack(self.conn, self.super_admin, shared["pack_id"])
        self.assertEqual(
            {a["id"] for a in sa_pack["assignments"]},
            {a_org["id"], a_a1a["id"], a_sub_a1["id"], a_b1a["id"], a_author["id"]},
        )
        self.assertEqual(
            {a["id"] for a in db_packs.list_assignments(self.conn, self.super_admin, shared["pack_id"])},
            {a["id"] for a in sa_pack["assignments"]},
        )

        # Pure curriculum author sees ONLY 'org' assignment in BOTH get_db_pack and list_assignments
        auth_pack = db_packs.get_db_pack(self.conn, self.curr_author, shared["pack_id"])
        self.assertEqual([a["id"] for a in auth_pack["assignments"]], [a_org["id"]])
        self.assertEqual(
            [a["id"] for a in db_packs.list_assignments(self.conn, self.curr_author, shared["pack_id"])],
            [a_org["id"]],
        )

        # Mgr A1 sees 'org' + self ('subtree' Mgr A1) + descendant (IC A1a), NEVER IC B1a or author
        mgr_a1_pack = db_packs.get_db_pack(self.conn, self.mgr_a1, shared["pack_id"])
        self.assertEqual(
            {a["id"] for a in mgr_a1_pack["assignments"]},
            {a_org["id"], a_a1a["id"], a_sub_a1["id"]},
        )
        self.assertEqual(
            {a["id"] for a in db_packs.list_assignments(self.conn, self.mgr_a1, shared["pack_id"])},
            {a_org["id"], a_a1a["id"], a_sub_a1["id"]},
        )

        # Mgr B1 sees 'org' + descendant (IC B1a) ONLY
        mgr_b1_pack = db_packs.get_db_pack(self.conn, self.mgr_b1, shared["pack_id"])
        self.assertEqual(
            {a["id"] for a in mgr_b1_pack["assignments"]},
            {a_org["id"], a_b1a["id"]},
        )

        # Individual pack for IC A1a
        ind_pack = db_packs.create_db_pack(
            self.conn,
            self.mgr_a1,
            {
                "pack_id": f"ind-u{self.ic_a1a['id']}-secret",
                "scope": "individual",
                "owner_user_id": self.ic_a1a["id"],
                "name": "IC A1a Secret Track",
            },
        )
        ir1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.mgr_a1,
            ind_pack["pack_id"],
            "domain",
            f"ind-u{self.ic_a1a['id']}-dom",
            {"name": "Secret Dom", "short_name": "Sec", "ring": 1, "order": 1, "description": "Desc"},
            expected_revision=1,
        )
        secret_ind_sid = f"ind-u{self.ic_a1a['id']}-dom.secret"
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.mgr_a1,
            ind_pack["pack_id"],
            "skill",
            secret_ind_sid,
            {
                "domain_id": f"ind-u{self.ic_a1a['id']}-dom",
                "name": "Secret Goal",
                "summary": "S",
                "order": 1,
                "scale": _scale(),
            },
            expected_revision=ir1["revision"],
        )
        # Owner IC A1a sees own assignment on individual pack
        ic_own_pack = db_packs.get_db_pack(self.conn, self.ic_a1a, ind_pack["pack_id"])
        self.assertEqual(len(ic_own_pack["assignments"]), 1)
        self.assertEqual(ic_own_pack["assignments"][0]["target_user_id"], self.ic_a1a["id"])

        # --- P1 #2: No cross-user ind-* or assigned shared_db skill existence oracle on endorse ---
        cat_a1a = db_packs.catalog_for(self.conn, self.ic_a1a["id"])
        cat_a1a["skills"]["d1.triage"] = self.catalog["skills"]["d1.triage"]
        # Add a disabled skill for authorized 400 check
        cat_a1a["skills"]["d1.disabled_sk"] = dict(self.catalog["skills"]["d1.reviews"], id="d1.disabled_sk", disabled=True)

        for unauth in (self.ic_b1a, self.mgr_b1, self.curr_author, self.dir_b, self.mentor_opt_in):
            # Existing ind-* vs non-existent ind-* -> identical ForbiddenError!
            with self.assertRaises(ForbiddenError) as e_ind_real:
                ledger.grant_endorsement(self.conn, self.ic_a1a["id"], secret_ind_sid, 2.0, unauth["id"], cat_a1a)
            with self.assertRaises(ForbiddenError) as e_ind_fake:
                ledger.grant_endorsement(
                    self.conn, self.ic_a1a["id"], f"ind-u{self.ic_a1a['id']}-dom.nope", 2.0, unauth["id"], cat_a1a
                )
            self.assertEqual(str(e_ind_real.exception), str(e_ind_fake.exception))

            # Existing assigned shared_db skill vs non-existent skill -> identical ForbiddenError!
            with self.assertRaises(ForbiddenError) as e_sh_real:
                ledger.grant_endorsement(self.conn, self.ic_a1a["id"], "shared-sec-dom.s1", 2.0, unauth["id"], cat_a1a)
            with self.assertRaises(ForbiddenError) as e_sh_fake:
                ledger.grant_endorsement(self.conn, self.ic_a1a["id"], "shared-sec-dom.nope", 2.0, unauth["id"], cat_a1a)
            self.assertEqual(str(e_sh_real.exception), str(e_sh_fake.exception))

        # Verify h_endorse fails with 403 BEFORE even loading target_learner_id's catalog
        h_end = object.__new__(server.WorkCurriculumHandler)
        h_end._read_json_body = lambda: {
            "learner_id": self.ic_a1a["id"],
            "skill_id": secret_ind_sid,
            "level": 2.0,
        }
        cat_called = {"count": 0}
        def _fail_if_called(*_args, **_kwargs):
            cat_called["count"] += 1
            raise AssertionError("_catalog_for should NOT be called for unauthorized endorse!")
        h_end._catalog_for = _fail_if_called
        with self.assertRaises(ForbiddenError):
            h_end.h_endorse(
                server.RequestContext(conn=self.conn, packs_dir=None, query={}, params={}, user=self.mgr_b1)
            )
        self.assertEqual(cat_called["count"], 0)

        # Authorized line manager STILL gets 404 for missing skill and 400 for disabled skill
        with self.assertRaises(NotFoundError):
            ledger.grant_endorsement(self.conn, self.ic_a1a["id"], "does.not.exist", 2.0, self.mgr_a1["id"], cat_a1a)
        with self.assertRaises(ValidationError):
            ledger.grant_endorsement(self.conn, self.ic_a1a["id"], "d1.disabled_sk", 2.0, self.mgr_a1["id"], cat_a1a)

        # --- P1 #4: Uniform 403 for foreign vs nonexistent ind-* packs, revoke_assignment, and import ---
        real_ind = ind_pack["pack_id"]
        fake_ind = f"ind-u{self.ic_a1a['id']}-nonexistent"

        for caller in (self.curr_author, self.mgr_b1, self.ic_a1b):
            with self.assertRaises(ForbiddenError) as g1:
                db_packs.get_db_pack(self.conn, caller, real_ind)
            with self.assertRaises(ForbiddenError) as g2:
                db_packs.get_db_pack(self.conn, caller, fake_ind)
            self.assertEqual(str(g1.exception), str(g2.exception))

            with self.assertRaises(ForbiddenError) as u1:
                db_packs.update_db_pack(self.conn, caller, real_ind, {"name": "X"}, expected_revision=1)
            with self.assertRaises(ForbiddenError) as u2:
                db_packs.update_db_pack(self.conn, caller, fake_ind, {"name": "X"}, expected_revision=1)
            self.assertEqual(str(u1.exception), str(u2.exception))

            with self.assertRaises(ForbiddenError) as d1:
                db_packs.delete_db_pack(self.conn, caller, real_ind, expected_revision=1)
            with self.assertRaises(ForbiddenError) as d2:
                db_packs.delete_db_pack(self.conn, caller, fake_ind, expected_revision=1)
            self.assertEqual(str(d1.exception), str(d2.exception))

            with self.assertRaises(ForbiddenError) as e1:
                db_packs.upsert_db_pack_entity(
                    self.conn, caller, real_ind, "domain", "ind-x",
                    {"name": "X", "short_name": "X", "ring": 1, "order": 1, "description": "D"},
                    expected_revision=1,
                )
            with self.assertRaises(ForbiddenError) as e2:
                db_packs.upsert_db_pack_entity(
                    self.conn, caller, fake_ind, "domain", "ind-x",
                    {"name": "X", "short_name": "X", "ring": 1, "order": 1, "description": "D"},
                    expected_revision=1,
                )
            self.assertEqual(str(e1.exception), str(e2.exception))

        # Mgr B1 probing create_assignment on IC B1a with foreign vs nonexistent ind-* -> uniform 403!
        with self.assertRaises(ForbiddenError) as ca1:
            db_packs.create_assignment(self.conn, self.mgr_b1, real_ind, "user", self.ic_b1a["id"])
        with self.assertRaises(ForbiddenError) as ca2:
            db_packs.create_assignment(self.conn, self.mgr_b1, fake_ind, "user", self.ic_b1a["id"])
        self.assertEqual(str(ca1.exception), str(ca2.exception))

        # Mgr B1 probing revoke_assignment on foreign assignment vs nonexistent assignment -> uniform 403!
        with self.assertRaises(ForbiddenError) as ra1:
            db_packs.revoke_assignment(self.conn, self.mgr_b1, a_a1a["id"])
        with self.assertRaises(ForbiddenError) as ra2:
            db_packs.revoke_assignment(self.conn, self.mgr_b1, 999999)
        self.assertEqual(str(ra1.exception), str(ra2.exception))

        # Mgr B1 probing validate_and_import_bundle against IC A1a's existing vs nonexistent ind-* pack
        # MUST return identical non-oracle prefix validation errors (zero DB lookup, zero revision leak)!
        probe_real = {
            "scope": "individual",
            "owner_user_id": self.ic_b1a["id"],
            "commit": False,
            "bundle": {
                "pack": {"id": real_ind, "name": "Probe", "version": "1.0.0"},
                "domains": [],
                "skills": [],
            },
        }
        probe_fake = {
            "scope": "individual",
            "owner_user_id": self.ic_b1a["id"],
            "commit": False,
            "bundle": {
                "pack": {"id": fake_ind, "name": "Probe", "version": "1.0.0"},
                "domains": [],
                "skills": [],
            },
        }
        res_probe_real = db_packs.validate_and_import_bundle(self.conn, self.mgr_b1, probe_real)
        res_probe_fake = db_packs.validate_and_import_bundle(self.conn, self.mgr_b1, probe_fake)
        self.assertFalse(res_probe_real["valid"])
        self.assertFalse(res_probe_fake["valid"])
        self.assertEqual(res_probe_real["errors"], res_probe_fake["errors"])
        self.assertEqual(res_probe_real["preview"]["current_revision"], 0)
        self.assertEqual(res_probe_fake["preview"]["current_revision"], 0)

        # Pure curriculum author probing shared_db import with existing vs nonexistent ind-* pack_id
        # MUST get identical prefix validation errors (zero DB lookup / 403 oracle)!
        for probe_id in (real_ind, fake_ind):
            res_auth_probe = db_packs.validate_and_import_bundle(
                self.conn,
                self.curr_author,
                {
                    "scope": "shared_db",
                    "commit": False,
                    "bundle": {
                        "pack": {"id": probe_id, "name": "Probe", "version": "1.0.0"},
                        "domains": [],
                        "skills": [],
                    },
                },
            )
            self.assertFalse(res_auth_probe["valid"])
            self.assertEqual(res_auth_probe["preview"]["current_revision"], 0)

        # Mgr B1 cannot squat or probe IC A1a's ind-u{id}-* namespace via create_db_pack
        for squat_id in (real_ind, f"ind-u{self.ic_a1a['id']}-track"):
            with self.assertRaises(ValidationError):
                db_packs.create_db_pack(
                    self.conn,
                    self.mgr_b1,
                    {
                        "pack_id": squat_id,
                        "scope": "individual",
                        "owner_user_id": self.ic_b1a["id"],
                        "name": "Squat Attempt",
                    },
                )

        # --- P3 #15: server.py:h_team checks visible_subject_ids BEFORE _catalog_for ---
        h_team = object.__new__(server.WorkCurriculumHandler)
        team_cat_called = {"count": 0}
        def _fail_team_cat(*_args, **_kwargs):
            team_cat_called["count"] += 1
            raise AssertionError("_catalog_for should NOT be called for unauthorized /api/team root!")
        h_team._catalog_for = _fail_team_cat
        with self.assertRaises(ForbiddenError):
            h_team.h_team(
                server.RequestContext(
                    conn=self.conn,
                    packs_dir=None,
                    query={"root": [str(self.dir_a["id"])]},
                    params={},
                    user=self.mgr_b1,
                )
            )
        self.assertEqual(team_cat_called["count"], 0)

    def test_holistic_authz_placements_cap_peer_closure_and_state_privacy(self) -> None:
        # 1. Placements: pre-lookup anti-oracle (403 on missing ID or already-reviewed for non-Super-Admin) & strict <= 2.0 cap
        sub = ledger.submit_placement_quiz(
            self.conn,
            self.ic_a1a["id"],
            "d1",
            [{"skill_id": "d1.triage", "proposed_level": 2.0}],
            self.catalog,
        )
        # Manager cannot approve above 2.0 from a Knowledge Check review
        with self.assertRaises(ValidationError):
            ledger.review_placement_submission(
                self.conn,
                sub["id"],
                self.mgr_a1["id"],
                [{"skill_id": "d1.triage", "approved_level": 3.0}],
                self.catalog,
            )
        # Approve validly at 2.0
        ledger.review_placement_submission(
            self.conn,
            sub["id"],
            self.mgr_a1["id"],
            [{"skill_id": "d1.triage", "approved_level": 2.0}],
            self.catalog,
        )
        # Unauthorized manager (Mgr B1) probing already-reviewed OR missing submission ID gets identical ForbiddenError (zero 409/404 oracle!)
        with self.assertRaises(ForbiddenError) as e_rev:
            ledger.review_placement_submission(
                self.conn, sub["id"], self.mgr_b1["id"], [{"skill_id": "d1.triage", "approved_level": 2.0}], self.catalog
            )
        with self.assertRaises(ForbiddenError) as e_miss:
            ledger.review_placement_submission(
                self.conn, 999999, self.mgr_b1["id"], [{"skill_id": "d1.triage", "approved_level": 2.0}], self.catalog
            )
        self.assertEqual(str(e_rev.exception), str(e_miss.exception))

        # 2. Sign-off request resolve & cancel return uniform 403 on missing IDs for non-Super-Admins
        with self.assertRaises(ForbiddenError):
            ledger.resolve_signoff_request(self.conn, 999999, self.mgr_b1["id"], "approve", self.catalog)
        with self.assertRaises(ForbiddenError):
            ledger.cancel_signoff_request(self.conn, 999999, self.ic_b1a["id"])

        # 3. Direct grant_endorsement by Peer Mentor atomically closes their open signoff_request
        req = ledger.create_signoff_request(
            self.conn, self.ic_a1a["id"], "d1.triage", 3.0, self.mentor_opt_in["id"], self.catalog
        )
        ledger.grant_endorsement(
            self.conn, self.ic_a1a["id"], "d1.triage", 3.0, self.mentor_opt_in["id"], self.catalog
        )
        req_row = self.conn.execute("SELECT status, endorsement_id FROM signoff_requests WHERE id = ?", (req["id"],)).fetchone()
        self.assertEqual(req_row["status"], "approved")
        self.assertIsNotNone(req_row["endorsement_id"])
        # Single-skill read scope revoked immediately after direct peer endorsement
        self.assertFalse(
            authz.can_view_single_skill(self.conn, self.mentor_opt_in, self.ic_a1a["id"], "d1.triage")
        )

        # 4. Manager viewing a report's state does NOT receive comparative/surveillance fields
        mgr_view = ledger.build_learner_state(self.conn, self.ic_a1a["id"], self.catalog, viewer=self.mgr_a1)
        self.assertNotIn("earned_skill_count", mgr_view["trees"][0])
        self.assertNotIn("earned_badge_count", mgr_view["trees"][0])
        self.assertNotIn("last_activity_at", mgr_view["skills"][0])
        self_view = ledger.build_learner_state(self.conn, self.ic_a1a["id"], self.catalog, viewer=self.ic_a1a)
        self.assertIn("earned_skill_count", self_view["trees"][0])
        self.assertIn("earned_badge_count", self_view["trees"][0])
        self.assertIn("last_activity_at", self_view["skills"][0])


if __name__ == "__main__":
    unittest.main()
