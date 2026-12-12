"""Scale benchmark smoke test and perf_cache correctness / invalidation / isolation tests."""

from __future__ import annotations

import copy
import os
import secrets
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from lc_engine import authz, crypto, db, db_packs, graph, ledger, org, packs, perf_cache
from lc_engine.ledger.standings import _evaluate_graph
from scripts.benchmark_scale import (
    generate_cyber_curriculum_pack,
    run_benchmark,
    seed_scale_fixture,
)


def _minimal_scale(label_suffix: str = "v1") -> dict:
    return {
        "2.0": {"label": "Foundations", "criteria": [f"Explains core workflow ({label_suffix})."]},
        "3.0": {"label": "Entrusted", "criteria": [f"Executes workflow cleanly ({label_suffix})."]},
        "4.0": {"label": "Advanced", "criteria": [f"Mentors peers ({label_suffix})."]},
    }


class TestPerfCacheCorrectnessAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.packs_dir = self.tmp / "packs"
        self.packs_dir.mkdir()
        generate_cyber_curriculum_pack(self.packs_dir)
        packs.clear_catalog_cache()

        self.db_path = self.tmp / "cache_test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

        self.admin = org.create_user(
            self.conn, "Admin", is_super_admin=True, can_author_curricula=True
        )
        self.dir_a = org.create_user(self.conn, "Director A", manager_id=self.admin["id"])
        self.dir_b = org.create_user(self.conn, "Director B", manager_id=self.admin["id"])
        self.alice = org.create_user(
            self.conn, "Alice", manager_id=self.dir_a["id"], mentor_listing_opt_in=True
        )
        self.bob = org.create_user(self.conn, "Bob", manager_id=self.dir_a["id"])
        self.carol = org.create_user(self.conn, "Carol", manager_id=self.dir_b["id"])

        for attr in ("admin", "dir_a", "dir_b", "alice", "bob", "carol"):
            u = getattr(self, attr)
            setattr(self, attr, org.get_user_by_id(self.conn, u["id"]))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()
        packs.clear_catalog_cache()

    def test_zero_stale_reads_on_endorsement_rollback_and_undo(self) -> None:
        root_skill = "sec-foundations.skill-01"
        dep_skill = "sec-foundations.skill-03"  # requires root_skill >= 2.0

        # Warm caches for Alice and Bob before any endorsements
        cat_alice = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        st_before = ledger.build_learner_state(
            self.conn, self.alice["id"], cat_alice, viewer=self.alice
        )
        by_id = {s["id"]: s for s in st_before["skills"]}
        self.assertEqual(by_id[root_skill]["effective_level"], 0.0)
        self.assertEqual(by_id[dep_skill]["status"], "locked")

        cat_bob = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        mentors_before = ledger.search_people(
            self.conn, self.bob, "", scope="mentors", skill_id=root_skill, catalog=cat_bob
        )
        self.assertEqual(mentors_before, [])

        # Grant 4.0 to Alice on root_skill and 3.0 on dep_skill (without clearing caches!)
        e1 = ledger.grant_endorsement(
            self.conn, self.alice["id"], root_skill, 4.0, self.dir_a["id"], cat_alice
        )
        ledger.grant_endorsement(
            self.conn, self.alice["id"], dep_skill, 3.0, self.dir_a["id"], cat_alice
        )

        st_after_grant = ledger.build_learner_state(
            self.conn, self.alice["id"], cat_alice, viewer=self.alice
        )
        by_id = {s["id"]: s for s in st_after_grant["skills"]}
        self.assertEqual(by_id[root_skill]["effective_level"], 4.0)
        self.assertEqual(by_id[dep_skill]["status"], "unlocked")
        self.assertEqual(by_id[dep_skill]["effective_level"], 3.0)

        # Alice must immediately appear as an L4 mentor for Bob
        mentors_after = ledger.search_people(
            self.conn, self.bob, "", scope="mentors", skill_id=root_skill, catalog=cat_bob
        )
        self.assertEqual([m["id"] for m in mentors_after], [self.alice["id"]])

        st_bob = ledger.build_learner_state(self.conn, self.bob["id"], cat_bob, viewer=self.bob)
        bob_root = {s["id"]: s for s in st_bob["skills"]}[root_skill]
        self.assertIn(
            self.alice["id"],
            [c["id"] for c in bob_root["approval"]["chips"] if c["relation"] == "mentor"],
        )

        # Commit rollback revoking Alice's root_skill 4.0 endorsement
        rb = ledger.commit_rollback(
            self.conn,
            self.admin["id"],
            endorsement_ids=[e1["id"]],
            reason="Cache invalidation verification",
        )
        batch_id = rb["batch"]["id"]

        st_after_rb = ledger.build_learner_state(
            self.conn, self.alice["id"], cat_alice, viewer=self.alice
        )
        by_id = {s["id"]: s for s in st_after_rb["skills"]}
        self.assertEqual(by_id[root_skill]["effective_level"], 0.0)
        self.assertEqual(by_id[dep_skill]["status"], "locked_suspended")
        self.assertEqual(by_id[dep_skill]["effective_level"], 0.0)

        mentors_after_rb = ledger.search_people(
            self.conn, self.bob, "", scope="mentors", skill_id=root_skill, catalog=cat_bob
        )
        self.assertEqual(mentors_after_rb, [])

        # Undo rollback -> everything immediately restored
        ledger.undo_rollback(self.conn, batch_id, self.admin["id"])

        st_after_undo = ledger.build_learner_state(
            self.conn, self.alice["id"], cat_alice, viewer=self.alice
        )
        by_id = {s["id"]: s for s in st_after_undo["skills"]}
        self.assertEqual(by_id[root_skill]["effective_level"], 4.0)
        self.assertEqual(by_id[dep_skill]["status"], "unlocked")
        self.assertEqual(by_id[dep_skill]["effective_level"], 3.0)

        mentors_after_undo = ledger.search_people(
            self.conn, self.bob, "", scope="mentors", skill_id=root_skill, catalog=cat_bob
        )
        self.assertEqual([m["id"] for m in mentors_after_undo], [self.alice["id"]])

    def test_zero_stale_reads_on_override_and_pack_disable_toggle(self) -> None:
        sid = "sec-foundations.skill-01"
        cat1 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        orig_name = cat1["skills"][sid]["name"]

        # Override skill name -> immediately reflected
        packs.save_override(
            self.conn,
            "skill",
            sid,
            "cyber-curriculum",
            override_data={"name": "Renamed Triage Foundation"},
            packs_dir=self.packs_dir,
        )
        cat2 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(cat2["skills"][sid]["name"], "Renamed Triage Foundation")

        # Disable skill -> disappears from active catalog
        packs.save_override(
            self.conn,
            "skill",
            sid,
            "cyber-curriculum",
            disabled=True,
            packs_dir=self.packs_dir,
        )
        cat3 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertNotIn(sid, cat3["skills"])
        self.assertIn(sid, cat3["disabled_skill_ids"])

        # Clear override -> original skill restored
        packs.save_override(
            self.conn,
            "skill",
            sid,
            "cyber-curriculum",
            disabled=False,
            override_data={},
            packs_dir=self.packs_dir,
        )
        cat4 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(cat4["skills"][sid]["name"], orig_name)

        # Toggle entire pack disabled -> empty active catalog, then re-enable
        packs.set_pack_disabled(
            self.conn, "cyber-curriculum", True, cascade=True, packs_dir=self.packs_dir
        )
        cat5 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(len(cat5["skills"]), 0)

        packs.set_pack_disabled(
            self.conn, "cyber-curriculum", False, cascade=True, packs_dir=self.packs_dir
        )
        cat6 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(len(cat6["skills"]), 150)

    def test_db_pack_upsert_assignment_and_individual_pack_isolation(self) -> None:
        # Warm base caches for Alice, Bob, and Carol
        _ = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        _ = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        _ = db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)

        # 1. Create individual pack for Alice only
        ind = db_packs.create_db_pack(
            self.conn,
            self.dir_a,
            {
                "pack_id": f"ind-u{self.alice['id']}-plan",
                "scope": "individual",
                "owner_user_id": self.alice["id"],
                "name": "Alice Growth Plan",
            },
        )
        r1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.dir_a,
            ind["pack_id"],
            "domain",
            "ind-alice-dom",
            {
                "id": "ind-alice-dom",
                "name": "Alice Bespoke Domain",
                "short_name": "Alice Plan",
                "ring": 1,
                "order": 1,
                "icon": "target",
                "description": "Private to Alice.",
                "unlock_rules": None,
            },
            expected_revision=ind["revision"],
        )
        r2 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.dir_a,
            ind["pack_id"],
            "skill",
            "ind-alice-dom.goal-1",
            {
                "id": "ind-alice-dom.goal-1",
                "domain_id": "ind-alice-dom",
                "name": "Alice Goal V1",
                "summary": "Initial bespoke goal.",
                "order": 1,
                "skill_type": "work_activity",
                "work_context": ["Weekly 1-on-1 check-in"],
                "peer_mentorable": False,
                "unlock_rules": None,
                "scale": _minimal_scale("v1"),
                "resources": [],
            },
            expected_revision=r1["revision"],
        )

        # Alice sees it; Bob (same manager!) and Carol NEVER see it
        cat_alice = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        cat_bob = db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)
        cat_carol = db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)
        self.assertIn("ind-alice-dom.goal-1", cat_alice["skills"])
        self.assertEqual(cat_alice["skills"]["ind-alice-dom.goal-1"]["name"], "Alice Goal V1")
        self.assertNotIn("ind-alice-dom.goal-1", cat_bob["skills"])
        self.assertNotIn("ind-alice-dom.goal-1", cat_carol["skills"])

        # Upsert skill v2 -> immediately updated in Alice's catalog (zero stale cache)
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.dir_a,
            ind["pack_id"],
            "skill",
            "ind-alice-dom.goal-1",
            {
                "id": "ind-alice-dom.goal-1",
                "domain_id": "ind-alice-dom",
                "name": "Alice Goal V2",
                "summary": "Updated bespoke goal.",
                "order": 1,
                "skill_type": "work_activity",
                "work_context": ["Weekly 1-on-1 check-in"],
                "peer_mentorable": False,
                "unlock_rules": None,
                "scale": _minimal_scale("v2"),
                "resources": [],
            },
            expected_revision=r2["revision"],
        )
        cat_alice_v2 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(cat_alice_v2["skills"]["ind-alice-dom.goal-1"]["name"], "Alice Goal V2")
        self.assertNotIn("ind-alice-dom.goal-1", db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)["skills"])

        # 2. Shared DB pack assigned to Director A subtree -> visible to Alice & Bob, not Carol
        sp = db_packs.create_db_pack(
            self.conn,
            self.admin,
            {"pack_id": "team-sec-pack", "scope": "shared_db", "name": "Team Sec Pack"},
        )
        s_r1 = db_packs.upsert_db_pack_entity(
            self.conn,
            self.admin,
            "team-sec-pack",
            "domain",
            "team-sec",
            {
                "id": "team-sec",
                "name": "Team Sec",
                "short_name": "Team Sec",
                "ring": 1,
                "order": 50,
                "icon": "shield",
                "description": "Subtree domain.",
                "unlock_rules": None,
            },
            expected_revision=sp["revision"],
        )
        db_packs.upsert_db_pack_entity(
            self.conn,
            self.admin,
            "team-sec-pack",
            "skill",
            "team-sec.drill",
            {
                "id": "team-sec.drill",
                "domain_id": "team-sec",
                "name": "Team Drill",
                "summary": "Run team drill.",
                "order": 1,
                "skill_type": "capability",
                "unlock_rules": None,
                "scale": _minimal_scale("team"),
                "resources": [],
            },
            expected_revision=s_r1["revision"],
        )
        asn = db_packs.create_assignment(
            self.conn, self.admin, "team-sec-pack", "subtree", self.dir_a["id"]
        )
        self.assertIn("team-sec.drill", db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)["skills"])
        self.assertNotIn("team-sec.drill", db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)["skills"])

        # Moving Carol under Director A immediately grants her the subtree pack
        org.update_user(self.conn, self.carol["id"], manager_id=self.dir_a["id"], actor_id=self.admin["id"])
        self.assertIn("team-sec.drill", db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)["skills"])

        # Revoking the assignment immediately removes it
        db_packs.revoke_assignment(self.conn, self.admin, asn["id"])
        self.assertNotIn("team-sec.drill", db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)["skills"])
        self.assertNotIn("team-sec.drill", db_packs.catalog_for(self.conn, self.carol["id"], packs_dir=self.packs_dir)["skills"])

    def test_mutation_and_cross_db_isolation(self) -> None:
        sid = "sec-foundations.skill-01"
        cat1 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        orig_name = cat1["skills"][sid]["name"]
        orig_crit = list(cat1["skills"][sid]["scale"]["2.0"]["criteria"])

        # Deeply mutate returned catalog — must NEVER poison cached template
        cat1["skills"][sid]["name"] = "POISONED"
        cat1["skills"][sid]["scale"]["2.0"]["criteria"].append("POISON_CRITERION")

        cat2 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertEqual(cat2["skills"][sid]["name"], orig_name)
        self.assertEqual(cat2["skills"][sid]["scale"]["2.0"]["criteria"], orig_crit)

        # Mutate returned eval_res — must NEVER poison _GRAPH_EVAL_LRU
        ev1 = _evaluate_graph(cat2, {sid: 3.0})
        ev1["skills"][sid]["effective_level"] = 0.0
        ev1["unlocked_skills"].clear()
        ev2 = _evaluate_graph(cat2, {sid: 3.0})
        self.assertEqual(ev2["skills"][sid]["effective_level"], 3.0)
        self.assertIn(sid, ev2["unlocked_skills"])

        # Separate DB file sharing the same packs_dir must NEVER share DB overrides
        other_db_path = self.tmp / "other.db"
        conn2 = db.init_db(db.get_connection(other_db_path))
        try:
            u2 = org.create_user(conn2, "Other User", is_super_admin=True)
            packs.save_override(
                self.conn,
                "skill",
                sid,
                "cyber-curriculum",
                override_data={"name": "DB1 Only Override"},
                packs_dir=self.packs_dir,
            )
            c_db1 = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
            c_db2 = db_packs.catalog_for(conn2, u2["id"], packs_dir=self.packs_dir)
            self.assertEqual(c_db1["skills"][sid]["name"], "DB1 Only Override")
            self.assertEqual(c_db2["skills"][sid]["name"], orig_name)
        finally:
            conn2.close()

    def test_cache_bounds_enforced(self) -> None:
        stats = perf_cache.cache_stats()
        self.assertLessEqual(stats["base_catalog"]["size"], perf_cache.MAX_BASE_CATALOG_ENTRIES)
        self.assertLessEqual(stats["subject_catalog"]["size"], perf_cache.MAX_SUBJECT_CATALOG_ENTRIES)
        self.assertLessEqual(stats["graph_eval"]["size"], perf_cache.MAX_GRAPH_EVAL_ENTRIES)

    def test_p2_ring_breadth_excludes_individual_and_peer_projection_parity_without_core_pack(self) -> None:
        # Catalog with NO 'core' pack (has_core_pack=False), a shared Ring 1 domain,
        # a shared Ring 2 domain with unscoped ring_breadth (pack_id=None, core_only=True),
        # AND an individual Ring 1 domain.
        cat_raw = {
            "packs": {
                "work-shared": {"id": "work-shared", "name": "Work Shared", "version": "1.0.0", "pack_scope": "filesystem"},
                "ind-u1-track": {"id": "ind-u1-track", "name": "Ind Track", "version": "1.0.0", "pack_scope": "individual", "is_individual": True},
            },
            "domains": {
                "shared-r1": {
                    "id": "shared-r1", "pack_id": "work-shared", "is_individual": False,
                    "name": "Shared R1", "short_name": "R1", "ring": 1, "order": 1, "unlock_rules": None,
                },
                "shared-r2": {
                    "id": "shared-r2", "pack_id": "work-shared", "is_individual": False,
                    "name": "Shared R2", "short_name": "R2", "ring": 2, "order": 1,
                    "unlock_rules": {"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 1},
                },
                "ind-u1-r1": {
                    "id": "ind-u1-r1", "pack_id": "ind-u1-track", "is_individual": True,
                    "name": "Ind R1", "short_name": "Ind", "ring": 1, "order": 2, "unlock_rules": None,
                },
            },
            "skills": {
                "shared-r1.s1": {
                    "id": "shared-r1.s1", "domain_id": "shared-r1", "pack_id": "work-shared", "is_individual": False,
                    "name": "S1", "summary": "S1", "order": 1, "unlock_rules": None, "scale": _minimal_scale("r1"),
                },
                "shared-r2.s1": {
                    "id": "shared-r2.s1", "domain_id": "shared-r2", "pack_id": "work-shared", "is_individual": False,
                    "name": "S2", "summary": "S2", "order": 1, "unlock_rules": None, "scale": _minimal_scale("r2"),
                },
                "ind-u1-r1.s1": {
                    "id": "ind-u1-r1.s1", "domain_id": "ind-u1-r1", "pack_id": "ind-u1-track", "is_individual": True,
                    "name": "Ind S1", "summary": "Ind", "order": 1, "unlock_rules": None, "scale": _minimal_scale("ind"),
                },
            },
            "quizzes": {},
            "icons": {},
            "trees": [],
            "disabled_domain_ids": [],
            "disabled_skill_ids": [],
        }
        entry = perf_cache.build_cached_catalog_entry(cat_raw)
        tracked = perf_cache.materialize_catalog(entry)

        # _rule_has_unscoped_ring_breadth must detect unscoped ring_breadth when has_core_pack=False
        self.assertTrue(
            perf_cache._rule_has_unscoped_ring_breadth(
                cat_raw["domains"]["shared-r2"]["unlock_rules"], has_core_pack=False
            )
        )
        self.assertFalse(
            perf_cache._rule_has_unscoped_ring_breadth(
                {"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 1, "pack_id": "work-shared"},
                has_core_pack=False,
            )
        )

        # Achieving 2.0 on shared-r1.s1 MUST unlock shared-r2 (ind-u1-r1 MUST NOT block it),
        # AND full eval vs peer eval MUST match 100%!
        achieved = {"shared-r1.s1": 2.0, "shared-r2.s1": 4.0}
        full_eval = graph.evaluate_learner_graph(tracked, achieved)
        peer_eval = perf_cache.eval_peer_graph_cached(tracked, achieved)
        self.assertTrue(full_eval["domains"]["shared-r2"]["unlocked"])
        self.assertEqual(full_eval["skills"]["shared-r2.s1"]["effective_level"], 4.0)
        self.assertEqual(
            peer_eval["skills"]["shared-r2.s1"]["effective_level"],
            full_eval["skills"]["shared-r2.s1"]["effective_level"],
        )

    def test_p3_cached_skill_hashes_and_quiz_covered_are_immutable_mapping_proxies(self) -> None:
        cat = db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)
        self.assertIsInstance(cat._skill_hashes, types.MappingProxyType)
        self.assertIsInstance(cat._quiz_covered, types.MappingProxyType)
        with self.assertRaises(TypeError):
            cat._skill_hashes["poison"] = "bad"  # type: ignore[index]
        with self.assertRaises(TypeError):
            cat._quiz_covered["poison"] = frozenset()  # type: ignore[index]
        for v in cat._quiz_covered.values():
            self.assertIsInstance(v, frozenset)
        # copy.deepcopy on TrackedCatalogDict must succeed cleanly
        cloned = copy.deepcopy(cat)
        self.assertIsInstance(cloned, dict)
        self.assertEqual(set(cloned["skills"].keys()), set(cat["skills"].keys()))


class TestScaleLatencySmoke(unittest.TestCase):
    def test_300_user_cyber_curriculum_p95_under_250ms(self) -> None:
        """Full 300-user x 150-skill CyberCurriculum latency check asserting p95 < 250 ms."""
        use_enc = crypto.has_sqlcipher()
        results = run_benchmark(
            encrypted=use_enc,
            samples=15,
            cold_samples=3,
            seed=42,
            verbose=False,
        )
        for op_name, stats in results.items():
            self.assertLess(
                stats["p95"],
                250.0,
                f"{op_name} p95 latency {stats['p95']:.2f} ms exceeded 250 ms budget (stats={stats})",
            )


if __name__ == "__main__":
    unittest.main()
