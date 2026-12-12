"""Tests for pack loader, SQLite overrides, fixed-point DAG evaluator, and 3-way GitHub sync."""

from __future__ import annotations

import copy
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from lc_engine import db, graph, packs, sync

REPO_PACKS_DIR = Path(__file__).resolve().parent.parent / "packs"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _sample_scale(tag: str = "Base") -> dict:
    return {
        "2.0": {"label": "Foundational Knowledge", "criteria": [f"{tag} 2.0 criterion"]},
        "3.0": {"label": "Independent Mastery (Target)", "criteria": [f"{tag} 3.0 criterion"]},
        "4.0": {"label": "Above & Beyond", "criteria": [f"{tag} 4.0 criterion"]},
    }


def _build_pack_tree(root: Path, pack_id: str = "demo") -> None:
    _write_json(
        root / "pack.json",
        {
            "id": pack_id,
            "name": "Demo Pack",
            "version": "1.0.0",
            "description": "Demo curriculum pack",
            "author": "Tester",
            "source_repo": "https://github.com/example/demo-pack",
            "source_branch": "main",
            "source_path": "",
        },
    )
    _write_json(
        root / "domains" / "d-alpha" / "domain.json",
        {
            "id": "d-alpha",
            "name": "Alpha",
            "short_name": "Alpha",
            "ring": 1,
            "order": 1,
            "icon": "compass",
            "accent_hint": "#00ABA9",
            "description": "Root domain",
            "unlock_rules": None,
        },
    )
    _write_json(
        root / "domains" / "d-alpha" / "skills" / "one.json",
        {
            "id": "d-alpha.one",
            "domain_id": "d-alpha",
            "name": "Skill One",
            "summary": "First skill",
            "order": 1,
            "unlock_rules": None,
            "scale": _sample_scale("One"),
        },
    )
    _write_json(
        root / "domains" / "d-alpha" / "skills" / "two.json",
        {
            "id": "d-alpha.two",
            "domain_id": "d-alpha",
            "name": "Skill Two",
            "summary": "Second skill",
            "order": 2,
            "unlock_rules": {"all_of": [{"type": "skill_min", "skill_id": "d-alpha.one", "min_level": 2.0}]},
            "scale": _sample_scale("Two"),
        },
    )
    _write_json(
        root / "domains" / "d-alpha" / "skills" / "three.json",
        {
            "id": "d-alpha.three",
            "domain_id": "d-alpha",
            "name": "Skill Three",
            "summary": "Third skill",
            "order": 3,
            "unlock_rules": None,
            "scale": _sample_scale("Three"),
        },
    )
    _write_json(
        root / "domains" / "d-alpha" / "skills" / "four.json",
        {
            "id": "d-alpha.four",
            "domain_id": "d-alpha",
            "name": "Skill Four",
            "summary": "Fourth skill",
            "order": 4,
            "unlock_rules": None,
            "scale": _sample_scale("Four"),
        },
    )


class TestPacksAndGraph(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "packs.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_live_repo_catalog_loads_cleanly_and_validates(self) -> None:
        # Default boot: 3 Life Curriculum ring packs enabled; backcountry-aquatics installed & disabled by default
        active_catalog = packs.load_catalog(self.conn, packs_dir=REPO_PACKS_DIR, include_disabled=False)
        self.assertIn("life-ring-1", active_catalog["packs"])
        self.assertIn("life-ring-2", active_catalog["packs"])
        self.assertIn("life-ring-3", active_catalog["packs"])
        self.assertNotIn("backcountry-aquatics", active_catalog["packs"])
        self.assertIn("backcountry-aquatics", active_catalog["disabled_pack_ids"])
        self.assertGreaterEqual(len(active_catalog["domains"]), 15)
        self.assertEqual(
            len(active_catalog["domains"]),
            sum(p["domain_count"] for p in active_catalog["packs"].values()),
        )
        self.assertEqual(
            len(active_catalog["skills"]),
            sum(p["skill_count"] for p in active_catalog["packs"].values()),
        )
        self.assertEqual(len(active_catalog["trees"]), 1)
        self.assertEqual(active_catalog["trees"][0]["id"], "life-curriculum")

        # Full catalog including disabled packs validates cleanly with 0 errors
        full_catalog = packs.load_catalog(self.conn, packs_dir=REPO_PACKS_DIR, include_disabled=True)
        self.assertIn("backcountry-aquatics", full_catalog["packs"])
        self.assertTrue(full_catalog["packs"]["backcountry-aquatics"]["disabled"])
        self.assertEqual(
            len(full_catalog["domains"]),
            sum(p["domain_count"] for p in full_catalog["packs"].values()),
        )
        self.assertEqual(
            len(full_catalog["skills"]),
            sum(p["skill_count"] for p in full_catalog["packs"].values()),
        )
        self.assertEqual(len(full_catalog["quizzes"]), len(full_catalog["domains"]))

        errors = graph.validate_catalog(full_catalog)
        self.assertEqual(errors, [])
        cycles = graph.detect_cycles(full_catalog)
        self.assertEqual(cycles, [])

    def test_tree_ring_titles_merge_and_horizon_label_propagation(self) -> None:
        from lc_engine import auth, ledger

        temp_packs = Path(self.tmpdir.name) / "ring_meta_packs"
        _build_pack_tree(temp_packs / "pack-a", pack_id="pack-a")
        # Customize pack-a with tree_id, partial ring_titles (Ring 1 & 2), and no horizon label
        _write_json(
            temp_packs / "pack-a" / "pack.json",
            {
                "id": "pack-a",
                "name": "Trail Ring 1",
                "version": "1.0.0",
                "tree_id": "trail-craft",
                "tree_name": "Trail Craft",
                "ring_titles": {"1": "RING 1 · BASE CAMP", "2": "RING 2 · BACKCOUNTRY"},
            },
        )
        # Second pack sharing tree_id defines Ring 3 title and ring_horizon_label
        _write_json(
            temp_packs / "pack-b" / "pack.json",
            {
                "id": "pack-b",
                "name": "Trail Ring 3",
                "version": "1.0.0",
                "tree_id": "trail-craft",
                "tree_name": "Trail Craft",
                "ring_titles": {
                    "2": "SHOULD NOT OVERRIDE PACK-A",
                    "3": "RING 3 · EXPEDITION LEAD",
                },
                "ring_horizon_label": "Expedition Domains Ahead",
            },
        )
        _write_json(
            temp_packs / "pack-b" / "domains" / "d-beta" / "domain.json",
            {
                "id": "d-beta",
                "name": "Beta",
                "short_name": "Beta",
                "ring": 3,
                "order": 1,
                "icon": "compass",
                "accent_hint": "#00ABA9",
                "description": "Expedition domain",
                "unlock_rules": None,
            },
        )
        _write_json(
            temp_packs / "pack-b" / "domains" / "d-beta" / "skills" / "lead.json",
            {
                "id": "d-beta.lead",
                "domain_id": "d-beta",
                "name": "Lead Trip",
                "summary": "Lead an expedition.",
                "order": 1,
                "unlock_rules": None,
                "scale": _sample_scale("Lead"),
            },
        )

        cat = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertEqual(len(cat["trees"]), 1)
        tree = cat["trees"][0]
        self.assertEqual(tree["id"], "trail-craft")
        self.assertEqual(
            tree["ring_titles"],
            {
                "1": "RING 1 · BASE CAMP",
                "2": "RING 2 · BACKCOUNTRY",
                "3": "RING 3 · EXPEDITION LEAD",
            },
        )
        self.assertEqual(tree["ring_horizon_label"], "Expedition Domains Ahead")

        # Verify build_learner_state propagates trees with ring_titles & ring_horizon_label
        admin = auth.create_user(self.conn, "Guide", is_super_admin=True)
        state = ledger.build_learner_state(self.conn, admin["id"], cat)
        self.assertEqual(state["trees"][0]["ring_titles"], tree["ring_titles"])
        self.assertEqual(state["trees"][0]["ring_horizon_label"], "Expedition Domains Ahead")

    def test_non_destructive_overrides_hide_toggle_and_disabled_prereq_bypass(self) -> None:
        temp_packs = Path(self.tmpdir.name) / "packs"
        _build_pack_tree(temp_packs / "demo", pack_id="demo")

        disk_before = (temp_packs / "demo" / "domains" / "d-alpha" / "skills" / "one.json").read_text(
            encoding="utf-8"
        )

        # Save non-destructive override
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.one",
            pack_id="demo",
            override_data={"name": "Custom Skill One", "summary": "Overridden summary"},
            packs_dir=temp_packs,
        )
        # Disk file must NOT be modified
        disk_after = (temp_packs / "demo" / "domains" / "d-alpha" / "skills" / "one.json").read_text(
            encoding="utf-8"
        )
        self.assertEqual(disk_before, disk_after)

        cat = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertEqual(cat["skills"]["d-alpha.one"]["name"], "Custom Skill One")
        self.assertTrue(cat["skills"]["d-alpha.one"]["is_overridden"])

        # Clear override with empty dict -> restores disk values
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.one",
            pack_id="demo",
            override_data={},
            packs_dir=temp_packs,
        )
        cat_restored = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertEqual(cat_restored["skills"]["d-alpha.one"]["name"], "Skill One")
        self.assertFalse(cat_restored["skills"]["d-alpha.one"]["is_overridden"])

        # Hide/disable prerequisite skill d-alpha.one -> downstream d-alpha.two MUST unlock via bypass!
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.one",
            pack_id="demo",
            disabled=True,
            packs_dir=temp_packs,
        )
        cat_active = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertNotIn("d-alpha.one", cat_active["skills"])
        self.assertIn("d-alpha.one", cat_active["disabled_skill_ids"])

        cat_all = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=True)
        self.assertIn("d-alpha.one", cat_all["skills"])
        self.assertTrue(cat_all["skills"]["d-alpha.one"]["disabled"])

        eval_res = graph.evaluate_learner_graph(cat_active, {})
        self.assertEqual(eval_res["skills"]["d-alpha.two"]["status"], "unlocked")

    def test_custom_skill_creation_in_temp_packs_dir(self) -> None:
        temp_packs = Path(self.tmpdir.name) / "packs"
        _build_pack_tree(temp_packs / "demo", pack_id="demo")

        created1 = packs.create_custom_skill(
            self.conn,
            domain_id="d-alpha",
            name="Campfire Cooking",
            summary="Cook a full meal over coals.",
            unlock_rules=None,
            scale=_sample_scale("Camp"),
            packs_dir=temp_packs,
        )
        self.assertEqual(created1["id"], "d-alpha.campfire-cooking")
        self.assertEqual(created1["pack_id"], "local-custom")
        self.assertTrue((temp_packs / "local-custom" / "pack.json").is_file())
        self.assertTrue(
            (temp_packs / "local-custom" / "domains" / "d-alpha" / "skills" / "campfire-cooking.json").is_file()
        )

        # Duplicate name gets unique -2 slug
        created2 = packs.create_custom_skill(
            self.conn,
            domain_id="d-alpha",
            name="Campfire Cooking",
            summary="Second variant.",
            unlock_rules={"all_of": [{"type": "skill_min", "skill_id": "d-alpha.one", "min_level": 2.0}]},
            scale=_sample_scale("Camp2"),
            packs_dir=temp_packs,
        )
        self.assertEqual(created2["id"], "d-alpha.campfire-cooking-2")

        cat = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertIn("d-alpha.campfire-cooking", cat["skills"])
        self.assertIn("d-alpha.campfire-cooking-2", cat["skills"])

        # Unknown domain_id is rejected rather than writing an orphaned skill file
        with self.assertRaises(ValueError):
            packs.create_custom_skill(
                self.conn,
                domain_id="nonexistent-domain",
                name="Orphan Skill",
                summary="Should fail.",
                unlock_rules=None,
                scale=_sample_scale("Orphan"),
                packs_dir=temp_packs,
            )

    def test_fixed_point_dag_rules_and_conditional_lockout(self) -> None:
        synthetic = {
            "packs": {"p": {"id": "p", "name": "P", "version": "1.0.0"}},
            "domains": {
                "d1": {"id": "d1", "name": "D1", "short_name": "D1", "ring": 1, "order": 1, "unlock_rules": None},
                "d2": {
                    "id": "d2",
                    "name": "D2",
                    "short_name": "D2",
                    "ring": 2,
                    "order": 2,
                    "unlock_rules": {
                        "any_of": [
                            {"type": "skill_min", "skill_id": "d1.a", "min_level": 3.0},
                            {"type": "domain_count", "domain_id": "d1", "min_level": 2.0, "count": 2},
                        ]
                    },
                },
                "d3": {
                    "id": "d3",
                    "name": "D3",
                    "short_name": "D3",
                    "ring": 3,
                    "order": 3,
                    "unlock_rules": {
                        "all_of": [
                            {"type": "domain_unlocked", "domain_id": "d2"},
                            {"type": "skill_min", "skill_id": "d2.x", "min_level": 2.0},
                        ]
                    },
                },
            },
            "skills": {
                "d1.a": {"id": "d1.a", "domain_id": "d1", "name": "A", "summary": "A", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "d1.b": {"id": "d1.b", "domain_id": "d1", "name": "B", "summary": "B", "order": 2, "unlock_rules": None, "scale": _sample_scale()},
                "d2.x": {"id": "d2.x", "domain_id": "d2", "name": "X", "summary": "X", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "d3.y": {"id": "d3.y", "domain_id": "d3", "name": "Y", "summary": "Y", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
            },
            "quizzes": {},
            "disabled_domain_ids": [],
            "disabled_skill_ids": [],
        }

        # Initially d2 and d3 locked
        res0 = graph.evaluate_learner_graph(synthetic, {})
        self.assertTrue(res0["domains"]["d1"]["unlocked"])
        self.assertFalse(res0["domains"]["d2"]["unlocked"])
        self.assertFalse(res0["domains"]["d3"]["unlocked"])
        self.assertTrue(len(res0["domains"]["d2"]["unmet_requirements"]) > 0)

        # Satisfy domain_count(d1, >=2.0, 2) via d1.a=2.0, d1.b=2.0 -> unlocks d2 & d2.x
        # Also d2.x=2.5 -> multi-hop unlocks d3 & d3.y in same fixed-point pass!
        res1 = graph.evaluate_learner_graph(synthetic, {"d1.a": 2.0, "d1.b": 2.0, "d2.x": 2.5, "d3.y": 3.0})
        self.assertTrue(res1["domains"]["d2"]["unlocked"])
        self.assertTrue(res1["domains"]["d3"]["unlocked"])
        self.assertEqual(res1["skills"]["d3.y"]["status"], "unlocked")
        self.assertEqual(res1["skills"]["d3.y"]["effective_level"], 3.0)

        # Conditional lockout: d1.b revoked to 0.0 -> d2 locks, d2.x & d3.y become locked_suspended with effective_level=0.0
        res2 = graph.evaluate_learner_graph(synthetic, {"d1.a": 2.0, "d2.x": 2.5, "d3.y": 3.0})
        self.assertFalse(res2["domains"]["d2"]["unlocked"])
        self.assertEqual(res2["skills"]["d2.x"]["status"], "locked_suspended")
        self.assertEqual(res2["skills"]["d2.x"]["achieved_level"], 2.5)
        self.assertEqual(res2["skills"]["d2.x"]["effective_level"], 0.0)
        self.assertEqual(res2["skills"]["d3.y"]["status"], "locked_suspended")
        self.assertEqual(res2["skills"]["d3.y"]["effective_level"], 0.0)

        # Auto-restores when prereq re-earned (via d1.a=3.0)
        res3 = graph.evaluate_learner_graph(synthetic, {"d1.a": 3.0, "d2.x": 2.5, "d3.y": 3.0})
        self.assertEqual(res3["skills"]["d2.x"]["status"], "unlocked")
        self.assertEqual(res3["skills"]["d2.x"]["effective_level"], 2.5)
        self.assertEqual(res3["skills"]["d3.y"]["status"], "unlocked")
        self.assertEqual(res3["skills"]["d3.y"]["effective_level"], 3.0)

    def test_ring_breadth_unlock_rule_core_only_disabled_and_lockout(self) -> None:
        cat = {
            "packs": {
                "core": {"id": "core", "name": "Core", "version": "1.0.0"},
                "ext": {"id": "ext", "name": "Extension", "version": "1.0.0"},
            },
            "domains": {
                "r1-a": {
                    "id": "r1-a",
                    "name": "Safety & Readiness",
                    "short_name": "Safety",
                    "ring": 1,
                    "order": 1,
                    "pack_id": "core",
                    "description": "Core R1 A",
                    "unlock_rules": None,
                },
                "r1-b": {
                    "id": "r1-b",
                    "name": "Everyday Math & Money",
                    "short_name": "Math",
                    "ring": 1,
                    "order": 2,
                    "pack_id": "core",
                    "description": "Core R1 B",
                    "unlock_rules": None,
                },
                "r1-ext": {
                    "id": "r1-ext",
                    "name": "Creative Arts",
                    "short_name": "Arts",
                    "ring": 1,
                    "order": 3,
                    "pack_id": "ext",
                    "description": "Optional R1 extension",
                    "unlock_rules": None,
                },
                "r2-cap": {
                    "id": "r2-cap",
                    "name": "Practical",
                    "short_name": "Practical",
                    "ring": 2,
                    "order": 4,
                    "pack_id": "core",
                    "description": "Ring 2",
                    "unlock_rules": {"all_of": [{"type": "skill_min", "skill_id": "r1-a.s1", "min_level": 2.0}]},
                },
                "r3-adult": {
                    "id": "r3-adult",
                    "name": "Adulthood Core",
                    "short_name": "Adulthood",
                    "ring": 3,
                    "order": 5,
                    "pack_id": "core",
                    "description": "Ring 3 gated by core_only ring_breadth",
                    "unlock_rules": {
                        "all_of": [
                            {"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2, "core_only": True}
                        ]
                    },
                },
                "r3-all": {
                    "id": "r3-all",
                    "name": "All Ring1 Breadth",
                    "short_name": "AllR1",
                    "ring": 3,
                    "order": 6,
                    "pack_id": "core",
                    "description": "Ring 3 gated by core_only=False",
                    "unlock_rules": {
                        "all_of": [
                            {"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 1, "core_only": False}
                        ]
                    },
                },
            },
            "skills": {
                "r1-a.s1": {"id": "r1-a.s1", "domain_id": "r1-a", "name": "A1", "summary": "A1", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "r1-a.s2": {"id": "r1-a.s2", "domain_id": "r1-a", "name": "A2", "summary": "A2", "order": 2, "unlock_rules": None, "scale": _sample_scale()},
                "r1-b.s1": {"id": "r1-b.s1", "domain_id": "r1-b", "name": "B1", "summary": "B1", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "r1-b.s2": {"id": "r1-b.s2", "domain_id": "r1-b", "name": "B2", "summary": "B2", "order": 2, "unlock_rules": None, "scale": _sample_scale()},
                "r1-ext.s1": {"id": "r1-ext.s1", "domain_id": "r1-ext", "name": "E1", "summary": "E1", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "r2-cap.capstone": {
                    "id": "r2-cap.capstone",
                    "domain_id": "r2-cap",
                    "name": "R2 Capstone",
                    "summary": "Needs ring_breadth",
                    "order": 1,
                    "unlock_rules": {
                        "all_of": [
                            {"type": "ring_breadth", "ring": 1, "min_level": 2.0, "count_per_domain": 2}
                        ]
                    },
                    "scale": _sample_scale(),
                },
                "r3-adult.fin": {"id": "r3-adult.fin", "domain_id": "r3-adult", "name": "Budget", "summary": "Budget", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
                "r3-all.skill": {"id": "r3-all.skill", "domain_id": "r3-all", "name": "AllS", "summary": "AllS", "order": 1, "unlock_rules": None, "scale": _sample_scale()},
            },
            "quizzes": {},
            "disabled_domain_ids": [],
            "disabled_skill_ids": [],
        }

        # Valid catalog, zero false cycle errors
        self.assertEqual(graph.validate_catalog(cat), [])
        self.assertEqual(graph.detect_cycles(cat), [])

        # Progress in r1-a only (2 skills at 2.0) -> 1/2 ready, positive unmet milestone line!
        ev1 = graph.evaluate_learner_graph(cat, {"r1-a.s1": 2.0, "r1-a.s2": 3.0})
        self.assertFalse(ev1["domains"]["r3-adult"]["unlocked"])
        self.assertEqual(
            ev1["domains"]["r3-adult"]["unmet_requirements"],
            ["Ring 1 Foundations (2+ skills at 2.0 in each domain): 1/2 ready — pick any 2 in Everyday Math & Money"],
        )
        rb1 = ev1["ring_breadth"]["1"]
        self.assertEqual(rb1["core_domains_total"], 2)
        self.assertEqual(rb1["domains_at_2"], 1)
        self.assertEqual(rb1["domains_at_3"], 1)
        self.assertFalse(rb1["roots_ready_2"])
        self.assertFalse(rb1["proven_roots_3"])
        self.assertEqual(rb1["per_domain"]["r1-a"], {"count_at_2": 2, "count_at_3": 1})
        self.assertNotIn("r1-ext", rb1["per_domain"])

        # Complete both core Ring 1 domains (2 skills >= 2.0 each; ext still 0.0) ->
        # r3-adult & r2-cap.capstone UNLOCK (core_only=True ignores ext!), while r3-all stays LOCKED (core_only=False)
        ev2 = graph.evaluate_learner_graph(
            cat,
            {"r1-a.s1": 2.0, "r1-a.s2": 3.0, "r1-b.s1": 2.0, "r1-b.s2": 3.0, "r3-adult.fin": 3.0},
        )
        self.assertTrue(ev2["domains"]["r3-adult"]["unlocked"])
        self.assertEqual(ev2["skills"]["r2-cap.capstone"]["status"], "unlocked")
        self.assertEqual(ev2["skills"]["r3-adult.fin"]["status"], "unlocked")
        self.assertEqual(ev2["skills"]["r3-adult.fin"]["effective_level"], 3.0)
        self.assertFalse(ev2["domains"]["r3-all"]["unlocked"])
        self.assertTrue(ev2["ring_breadth"]["1"]["roots_ready_2"])
        self.assertTrue(ev2["ring_breadth"]["1"]["proven_roots_3"])

        # Conditional lockout: drop r1-b.s2 to 1.5 -> r3-adult locks and r3-adult.fin becomes locked_suspended!
        ev_lock = graph.evaluate_learner_graph(
            cat,
            {"r1-a.s1": 2.0, "r1-a.s2": 3.0, "r1-b.s1": 2.0, "r1-b.s2": 1.5, "r3-adult.fin": 3.0},
        )
        self.assertFalse(ev_lock["domains"]["r3-adult"]["unlocked"])
        self.assertEqual(ev_lock["skills"]["r3-adult.fin"]["status"], "locked_suspended")
        self.assertEqual(ev_lock["skills"]["r3-adult.fin"]["achieved_level"], 3.0)
        self.assertEqual(ev_lock["skills"]["r3-adult.fin"]["effective_level"], 0.0)

        # Admin-disabled Ring 1 domain r1-b is ignored -> r1-a alone satisfies ring_breadth!
        cat_dis = copy.deepcopy(cat)
        cat_dis["disabled_domain_ids"] = ["r1-b"]
        ev_dis = graph.evaluate_learner_graph(cat_dis, {"r1-a.s1": 2.0, "r1-a.s2": 2.0})
        self.assertTrue(ev_dis["domains"]["r3-adult"]["unlocked"])
        self.assertEqual(ev_dis["ring_breadth"]["1"]["core_domains_total"], 1)
        self.assertTrue(ev_dis["ring_breadth"]["1"]["roots_ready_2"])

        # Fallback when NO "core" pack exists: core_only=True falls back to all enabled Ring 1 domains
        cat_no_core = copy.deepcopy(cat)
        cat_no_core["packs"] = {"ext": {"id": "ext", "name": "Ext", "version": "1.0.0"}}
        for d in cat_no_core["domains"].values():
            d["pack_id"] = "ext"
        ev_fb = graph.evaluate_learner_graph(
            cat_no_core, {"r1-a.s1": 2.0, "r1-a.s2": 2.0, "r1-b.s1": 2.0, "r1-b.s2": 2.0}
        )
        # r1-ext only has 0 skills >= 2.0, so fallback evaluates all 3 Ring 1 domains -> 2/3 ready
        self.assertFalse(ev_fb["domains"]["r3-adult"]["unlocked"])
        self.assertIn("2/3 ready", ev_fb["domains"]["r3-adult"]["unmet_requirements"][0])

        # Schema validation errors for malformed ring_breadth
        bad_cat = copy.deepcopy(cat)
        bad_cat["domains"]["r3-adult"]["unlock_rules"] = {
            "all_of": [
                {"type": "ring_breadth", "ring": 0, "min_level": 2.3, "count_per_domain": 0, "core_only": "yes"}
            ]
        }
        errs = graph.validate_catalog(bad_cat)
        self.assertTrue(any("ring_breadth 'ring'" in e for e in errs))
        self.assertTrue(any("ring_breadth 'min_level'" in e for e in errs))
        self.assertTrue(any("ring_breadth 'count_per_domain'" in e for e in errs))
        self.assertTrue(any("ring_breadth 'core_only'" in e for e in errs))

    def test_skill_type_and_resources_validation_and_passthrough(self) -> None:
        temp_packs = Path(self.tmpdir.name) / "packs_res"
        _build_pack_tree(temp_packs / "demo", pack_id="demo")

        # load_catalog defaults skill_type='capability' and resources=[]
        cat = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=False)
        self.assertEqual(cat["skills"]["d-alpha.one"]["skill_type"], "capability")
        self.assertEqual(cat["skills"]["d-alpha.one"]["resources"], [])

        valid_book = {
            "title": "The Complete Cookbook for Young Chefs",
            "type": "book",
            "author_or_source": "America's Test Kitchen",
            "isbn": "978-1492670025",
            "age_band": "8-12",
            "covers_levels": ["2.0", "3.0"],
            "duration_or_scope": "Ch. 1 (~15 pages)",
            "notes": "Youth-facing illustrated safety & prep fundamentals.",
            "co_review_recommended": False,
        }
        valid_video = {
            "title": "Knife Skills Basics",
            "type": "video",
            "author_or_source": "America's Test Kitchen",
            "url": "https://www.youtube.com/watch?v=example123",
            "age_band": "all-ages",
            "covers_levels": ["2.0"],
            "duration_or_scope": "6 min (captioned)",
            "notes": "Clear close-ups of pinch grip and claw hand.",
        }

        # create_custom_skill supports skill_type & resources (depth-1 habit allowed in Ring 1)
        created = packs.create_custom_skill(
            self.conn,
            domain_id="d-alpha",
            name="Weekly Reset Habit",
            summary="Reset workspace weekly.",
            unlock_rules={"all_of": [{"type": "skill_min", "skill_id": "d-alpha.one", "min_level": 2.0}]},
            scale=_sample_scale("Reset"),
            packs_dir=temp_packs,
            skill_type="habit",
            resources=[valid_book, valid_video],
        )
        self.assertEqual(created["skill_type"], "habit")
        self.assertEqual(len(created["resources"]), 2)

        # Reject Ring 1 Day-1 root habit in create_custom_skill
        with self.assertRaises(ValueError):
            packs.create_custom_skill(
                self.conn,
                domain_id="d-alpha",
                name="Day 1 Habit",
                summary="Should be rejected.",
                unlock_rules=None,
                scale=_sample_scale("BadHabit"),
                packs_dir=temp_packs,
                skill_type="habit",
            )

        # Reject javascript: URL in save_override
        bad_js_res = dict(valid_video, url="javascript:alert(1)")
        with self.assertRaises(ValueError):
            packs.save_override(
                self.conn,
                entity_type="skill",
                entity_id="d-alpha.one",
                pack_id="demo",
                override_data={"resources": [bad_js_res]},
                packs_dir=temp_packs,
            )

        # Validate catalog catches Ring 1 Day-1 root habit, invalid skill_type, http:// & javascript: URLs, missing video url
        cat_loaded = packs.load_catalog(self.conn, packs_dir=temp_packs, include_disabled=True)
        self.assertEqual(graph.validate_catalog(cat_loaded), [])

        bad_cat = copy.deepcopy(cat_loaded)
        bad_cat["skills"]["d-alpha.one"]["skill_type"] = "habit"  # Ring 1 Day-1 root!
        bad_cat["skills"]["d-alpha.two"]["skill_type"] = "magic"
        bad_cat["skills"]["d-alpha.three"]["resources"] = [
            dict(valid_book, url="http://insecure.example.com"),
            dict(valid_video, url="javascript:void(0)"),
            {
                "title": "Missing URL Video",
                "type": "video",
                "author_or_source": "Org",
                "age_band": "99-100",
                "covers_levels": ["1.0"],
                "duration_or_scope": "5 min",
                "notes": "Bad fields.",
                "co_review_recommended": "yes",
            },
        ]
        errs = graph.validate_catalog(bad_cat)
        self.assertTrue(any("Ring 1 Day-1 root skill cannot have skill_type='habit'" in e for e in errs))
        self.assertTrue(any("'skill_type' must be 'capability' or 'habit'" in e for e in errs))
        self.assertTrue(any("must start with 'https://'" in e and "http://" in e for e in errs))
        self.assertTrue(any("must start with 'https://'" in e and "javascript:" in e for e in errs))
        self.assertTrue(any("'url' is required when type is 'video'" in e for e in errs))
        self.assertTrue(any("'age_band' must be one of" in e for e in errs))
        self.assertTrue(any("'covers_levels' contains invalid values" in e for e in errs))
        self.assertTrue(any("'co_review_recommended' must be a boolean" in e for e in errs))

    def test_quiz_v2_validation_and_strict_v2_flag(self) -> None:
        def _v2_q(qid: str, cidx: int, critical: bool = False) -> dict:
            return {
                "id": qid,
                "criterion_index": cidx,
                "critical_safety": critical,
                "prompt": f"Scenario question {qid}?",
                "options": [
                    {"id": "a", "label": "Wrong choice 1", "correct": False},
                    {"id": "b", "label": "Right choice", "correct": True},
                    {"id": "c", "label": "Wrong choice 2", "correct": False},
                    {"id": "u", "label": "I'm not sure yet", "correct": False, "is_unsure": True},
                ],
                "explanation": "Clear 1-sentence formative explanation.",
            }

        cat = {
            "packs": {"core": {"id": "core", "name": "Core", "version": "1.0.0"}},
            "domains": {
                "d1": {
                    "id": "d1",
                    "name": "Safety",
                    "short_name": "Safety",
                    "ring": 1,
                    "order": 1,
                    "pack_id": "core",
                    "description": "Safety",
                    "unlock_rules": None,
                }
            },
            "skills": {
                "d1.s3": {
                    "id": "d1.s3",
                    "domain_id": "d1",
                    "name": "Three Criteria Skill",
                    "summary": "Has 3 criteria",
                    "order": 1,
                    "unlock_rules": None,
                    "scale": {
                        "2.0": {"label": "Foundational", "criteria": ["C0", "C1", "C2"]},
                        "3.0": {"label": "Target", "criteria": ["T0"]},
                        "4.0": {"label": "Advanced", "criteria": ["A0"]},
                    },
                },
                "d1.s4": {
                    "id": "d1.s4",
                    "domain_id": "d1",
                    "name": "Four Criteria Skill",
                    "summary": "Has 4 criteria",
                    "order": 2,
                    "unlock_rules": None,
                    "scale": {
                        "2.0": {"label": "Foundational", "criteria": ["C0", "C1", "C2", "C3"]},
                        "3.0": {"label": "Target", "criteria": ["T0"]},
                        "4.0": {"label": "Advanced", "criteria": ["A0"]},
                    },
                },
            },
            "quizzes": {
                "d1": {
                    "schema_version": 2,
                    "domain_id": "d1",
                    "title": "Safety — Fast-Forward Check",
                    "description": "Check your 2.0 foundations.",
                    "max_level": 2.0,
                    "skill_checks": [
                        {
                            "skill_id": "d1.s3",
                            "questions": [_v2_q("s3-1", 0, True), _v2_q("s3-2", 1), _v2_q("s3-3", 2)],
                        },
                        {
                            "skill_id": "d1.s4",
                            "questions": [
                                _v2_q("s4-1", 0),
                                _v2_q("s4-2", 1),
                                _v2_q("s4-3", 2),
                                _v2_q("s4-4", 3, True),
                            ],
                        },
                    ],
                }
            },
            "disabled_domain_ids": [],
            "disabled_skill_ids": [],
        }

        # Valid v2 quiz passes strict_v2=True with 0 errors
        self.assertEqual(graph.validate_catalog(cat, strict_v2=True), [])
        self.assertEqual(graph.get_quiz_schema_version(cat["quizzes"]["d1"]), 2)
        self.assertEqual(graph.get_quiz_covered_skill_ids(cat["quizzes"]["d1"]), {"d1.s3", "d1.s4"})

        # Missing criterion_index 2 (repeats 0,0,1) + max_level > 2.0 + 4-bullet skill with only 3 qs + bad critical_safety
        bad = copy.deepcopy(cat)
        bad["quizzes"]["d1"]["max_level"] = 3.0
        bad["quizzes"]["d1"]["skill_checks"][0]["questions"][2]["criterion_index"] = 0
        bad["quizzes"]["d1"]["skill_checks"][0]["questions"][0]["critical_safety"] = "high"
        bad["quizzes"]["d1"]["skill_checks"][0]["questions"][1]["explanation"] = "   "
        bad["quizzes"]["d1"]["skill_checks"][1]["questions"].pop()  # only 3 qs for 4 bullets!
        errs = graph.validate_catalog(bad, strict_v2=True)
        self.assertTrue(any("exceeds strict maximum 2.0" in e for e in errs))
        self.assertTrue(any("missing questions covering scale['2.0'].criteria indices [2]" in e for e in errs))
        self.assertTrue(any("'critical_safety' must be a boolean" in e for e in errs))
        self.assertTrue(any("missing or empty 'explanation'" in e for e in errs))
        self.assertTrue(any("has 4 bullets in scale['2.0'].criteria and requires 4 questions" in e for e in errs))

        # Missing skill coverage + missing is_unsure option + 2 correct options + missing/duplicate option ids
        bad2 = copy.deepcopy(cat)
        bad2["quizzes"]["d1"]["skill_checks"].pop()  # missing d1.s4
        bad2["quizzes"]["d1"]["skill_checks"][0]["questions"][0]["options"][-1]["is_unsure"] = False
        bad2["quizzes"]["d1"]["skill_checks"][0]["questions"][0]["options"][0]["correct"] = True
        bad2["quizzes"]["d1"]["skill_checks"][0]["questions"][1]["options"][0]["id"] = "   "
        bad2["quizzes"]["d1"]["skill_checks"][0]["questions"][1]["options"][2]["id"] = "b"  # duplicate of options[1]
        errs2 = graph.validate_catalog(bad2, strict_v2=True)
        self.assertTrue(any("must cover 100% of enabled skills" in e and "d1.s4" in e for e in errs2))
        self.assertTrue(any("must have exactly 1 option with 'is_unsure: true'" in e for e in errs2))
        self.assertTrue(any("must have exactly 1 option with 'correct: true'" in e for e in errs2))
        self.assertTrue(any("options[0]: missing or empty 'id'" in e for e in errs2))
        self.assertTrue(any("options[2]: duplicate option id 'b'" in e for e in errs2))

        # Legacy v1 quiz passes default validate_catalog, fails under strict_v2=True
        v1_cat = copy.deepcopy(cat)
        v1_cat["quizzes"]["d1"] = {
            "domain_id": "d1",
            "title": "Legacy Quiz",
            "questions": [
                {
                    "id": "q1",
                    "skill_id": "d1.s3",
                    "prompt": "Legacy prompt?",
                    "options": [{"label": "Yes", "estimated_level": 2.0}],
                }
            ],
        }
        self.assertEqual(graph.validate_catalog(v1_cat, strict_v2=False), [])
        v1_strict_errs = graph.validate_catalog(v1_cat, strict_v2=True)
        self.assertTrue(any("legacy v1 quiz schema is not allowed under --strict-v2" in e for e in v1_strict_errs))


class TestGitHubSyncAndZipSlip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.db_path = self.root / "sync.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.local_packs = self.root / "local_packs"
        self.upstream_root = self.root / "upstream_pack"
        _build_pack_tree(self.local_packs / "demo", pack_id="demo")
        _build_pack_tree(self.upstream_root, pack_id="demo")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_three_way_sync_all_categories_and_resolutions(self) -> None:
        # Establish baseline hashes by running initial clean sync check/apply
        sync.save_pack_source(self.conn, "demo", "https://github.com/example/demo-pack", "main", "")
        sources = sync.list_pack_sources(self.conn)
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["pack_id"], "demo")

        init_report = sync.check_github_sync(
            self.conn,
            pack_id="demo",
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: self.upstream_root,
        )
        self.assertEqual(init_report["clean_updates"], [])
        sync.apply_github_sync(self.conn, init_report["sync_token"], {}, packs_dir=self.local_packs)

        # Now set up local state & upstream changes for all 5 categories:
        # 1) clean_updates: d-alpha.one updated upstream only
        one_up = json.loads((self.upstream_root / "domains/d-alpha/skills/one.json").read_text())
        one_up["summary"] = "Updated upstream summary v2"
        _write_json(self.upstream_root / "domains/d-alpha/skills/one.json", one_up)

        # 2) modified_conflicts (keep_mine vs take_upstream):
        #    - d-alpha.two modified locally via SQLite override AND modified upstream -> keep_mine
        #    - d-alpha.three modified locally on disk AND modified upstream -> take_upstream
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.two",
            pack_id="demo",
            override_data={"summary": "My local family summary"},
            packs_dir=self.local_packs,
        )
        two_up = json.loads((self.upstream_root / "domains/d-alpha/skills/two.json").read_text())
        two_up["summary"] = "Upstream summary two v2"
        _write_json(self.upstream_root / "domains/d-alpha/skills/two.json", two_up)

        three_loc = json.loads((self.local_packs / "demo/domains/d-alpha/skills/three.json").read_text())
        three_loc["summary"] = "Local disk tweak three"
        _write_json(self.local_packs / "demo/domains/d-alpha/skills/three.json", three_loc)
        three_up = json.loads((self.upstream_root / "domains/d-alpha/skills/three.json").read_text())
        three_up["summary"] = "Upstream three v2"
        _write_json(self.upstream_root / "domains/d-alpha/skills/three.json", three_up)

        # 3) disabled_updates (keep_disabled vs enable_update):
        #    - d-alpha.four disabled locally and updated upstream -> test keep_disabled first
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.four",
            pack_id="demo",
            disabled=True,
            packs_dir=self.local_packs,
        )
        four_up = json.loads((self.upstream_root / "domains/d-alpha/skills/four.json").read_text())
        four_up["summary"] = "Upstream four v2"
        _write_json(self.upstream_root / "domains/d-alpha/skills/four.json", four_up)

        # 4) new_items (add vs skip): d-alpha.five (add) and d-alpha.six (skip)
        for slug, name in (("five", "Skill Five"), ("six", "Skill Six")):
            _write_json(
                self.upstream_root / f"domains/d-alpha/skills/{slug}.json",
                {
                    "id": f"d-alpha.{slug}",
                    "domain_id": "d-alpha",
                    "name": name,
                    "summary": f"{name} summary",
                    "order": 5,
                    "unlock_rules": None,
                    "scale": _sample_scale(name),
                },
            )

        # 5) removed_upstream: local-only file d-alpha.local-only absent upstream
        _write_json(
            self.local_packs / "demo/domains/d-alpha/skills/local-only.json",
            {
                "id": "d-alpha.local-only",
                "domain_id": "d-alpha",
                "name": "Local Only",
                "summary": "Exists only locally",
                "order": 9,
                "unlock_rules": None,
                "scale": _sample_scale("LocalOnly"),
            },
        )

        report = sync.check_github_sync(
            self.conn,
            pack_id="demo",
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: self.upstream_root,
        )

        self.assertEqual([x["entity_id"] for x in report["clean_updates"]], ["d-alpha.one"])
        self.assertEqual(
            {x["entity_id"] for x in report["modified_conflicts"]},
            {"d-alpha.two", "d-alpha.three"},
        )
        self.assertEqual([x["entity_id"] for x in report["disabled_updates"]], ["d-alpha.four"])
        self.assertEqual(
            {x["entity_id"] for x in report["new_items"]},
            {"d-alpha.five", "d-alpha.six"},
        )
        self.assertEqual([x["entity_id"] for x in report["removed_upstream"]], ["d-alpha.local-only"])

        res = sync.apply_github_sync(
            self.conn,
            report["sync_token"],
            resolutions={
                "skill:d-alpha.two": "keep_mine",
                "skill:d-alpha.three": "take_upstream",
                "skill:d-alpha.four": "keep_disabled",
                "skill:d-alpha.five": "add",
                "skill:d-alpha.six": "skip",
                "skill:d-alpha.local-only": "keep_mine",
            },
            packs_dir=self.local_packs,
        )
        self.assertEqual(res["applied_clean"], 1)
        self.assertEqual(res["added"], 1)
        self.assertEqual(res["skipped"], 1)

        cat = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertEqual(cat["skills"]["d-alpha.one"]["summary"], "Updated upstream summary v2")
        self.assertEqual(cat["skills"]["d-alpha.two"]["summary"], "My local family summary")
        self.assertEqual(cat["skills"]["d-alpha.three"]["summary"], "Upstream three v2")
        self.assertNotIn("d-alpha.four", cat["skills"])  # kept disabled
        self.assertIn("d-alpha.five", cat["skills"])
        self.assertNotIn("d-alpha.six", cat["skills"])
        self.assertIn("d-alpha.local-only", cat["skills"])

        # Now test enable_update on disabled_updates and take_upstream on removed_upstream
        four_up["summary"] = "Upstream four v3"
        _write_json(self.upstream_root / "domains/d-alpha/skills/four.json", four_up)
        report2 = sync.check_github_sync(
            self.conn,
            pack_id="demo",
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: self.upstream_root,
        )
        self.assertEqual([x["entity_id"] for x in report2["disabled_updates"]], ["d-alpha.four"])
        sync.apply_github_sync(
            self.conn,
            report2["sync_token"],
            resolutions={
                "skill:d-alpha.four": "enable_update",
                "skill:d-alpha.local-only": "take_upstream",
            },
            packs_dir=self.local_packs,
        )
        cat2 = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertIn("d-alpha.four", cat2["skills"])
        self.assertEqual(cat2["skills"]["d-alpha.four"]["summary"], "Upstream four v3")
        self.assertNotIn("d-alpha.local-only", cat2["skills"])

        # Expired/used sync_token rejected
        with self.assertRaises(ValueError):
            sync.apply_github_sync(self.conn, report2["sync_token"], {}, packs_dir=self.local_packs)

    def test_zip_slip_traversal_and_symlink_protection(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("repo-main/pack.json", json.dumps({"id": "demo", "name": "Demo", "version": "1.0.0"}))
            zf.writestr("../../outside_evil.txt", "pwned")

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        evil_bytes = buf.getvalue()
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(evil_bytes)):
            with self.assertRaises(ValueError) as ctx:
                sync._download_github_zipball("https://github.com/example/demo-pack", "main", "")
            self.assertIn("Unsafe zip entry path", str(ctx.exception))

    def test_sync_path_traversal_and_override_and_graph_hardening(self) -> None:
        # 1. Path traversal in pack_id is rejected
        with self.assertRaises(ValueError):
            sync.save_pack_source(self.conn, "../escape", "https://github.com/example/repo")
        with self.assertRaises(ValueError):
            sync.save_pack_source(self.conn, "a/b", "https://github.com/example/repo")

        # 2. Protected structural keys in save_override are stripped (cannot rewrite domain_id)
        saved = packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.one",
            pack_id="demo-pack",
            override_data={"domain_id": "evil-domain", "summary": "Custom summary"},
            packs_dir=self.local_packs,
        )
        self.assertNotIn("domain_id", saved["override_data"])
        self.assertEqual(saved["override_data"]["summary"], "Custom summary")

        # 3. Malformed numeric values and deep nesting in graph rules fail gracefully without crashing
        bad_catalog = {
            "packs": {"p": {"id": "p"}},
            "domains": {"d1": {"id": "d1", "name": "D1", "ring": 1, "order": 1, "pack_id": "p", "unlock_rules": None}},
            "skills": {
                "d1.bad": {
                    "id": "d1.bad",
                    "domain_id": "d1",
                    "name": "Bad",
                    "unlock_rules": {"type": "skill_min", "skill_id": "d1.bad", "min_level": "not-a-number"},
                }
            },
            "quizzes": {},
        }
        res = graph.evaluate_learner_graph(bad_catalog, {})
        self.assertEqual(res["skills"]["d1.bad"]["status"], "locked")

        # Deep nesting beyond _MAX_RULE_DEPTH does not raise RecursionError
        deep_rule: dict = {"type": "skill_min", "skill_id": "d1.bad", "min_level": 2.0}
        for _ in range(45):
            deep_rule = {"all_of": [deep_rule]}
        bad_catalog["skills"]["d1.bad"]["unlock_rules"] = deep_rule
        res_deep = graph.evaluate_learner_graph(bad_catalog, {})
        self.assertEqual(res_deep["skills"]["d1.bad"]["status"], "locked")

        # 4. Resilient drop-in pack loading skips malformed optional packs & flags ID collisions without overwriting core
        broken_dir = self.local_packs / "zzz-broken-pack"
        broken_dir.mkdir(parents=True, exist_ok=True)
        (broken_dir / "pack.json").write_text("{not valid json", encoding="utf-8")

        collide_dir = self.local_packs / "zzz-collide-pack"
        (collide_dir / "domains" / "d-alpha").mkdir(parents=True, exist_ok=True)
        (collide_dir / "pack.json").write_text(
            json.dumps({"id": "zzz-collide-pack", "name": "Collide", "version": "1.0.0"}),
            encoding="utf-8",
        )
        (collide_dir / "domains" / "d-alpha" / "domain.json").write_text(
            json.dumps({"id": "d-alpha", "name": "Hijacked Alpha", "ring": 1, "order": 1}),
            encoding="utf-8",
        )
        cat_resilient = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=True)
        self.assertEqual(cat_resilient["domains"]["d-alpha"]["pack_id"], "demo")
        codes = {w["code"] for w in cat_resilient.get("warnings", [])}
        self.assertIn("pack_load_error", codes)
        self.assertIn("domain_id_collision", codes)

    def test_soft_and_hard_dependencies_multi_tree_and_github_install_remove(self) -> None:
        # 1. Soft dependency: disabling life-ring-1 lets life-ring-3 run standalone cleanly
        res_dis = packs.set_pack_disabled(
            self.conn, "life-ring-1", disabled=True, cascade=False, packs_dir=REPO_PACKS_DIR
        )
        self.assertTrue(res_dis["ok"])
        self.assertIn("life-ring-3", {p["id"] for p in res_dis["soft_dependents"]})

        cat_no_r1 = packs.load_catalog(self.conn, packs_dir=REPO_PACKS_DIR, include_disabled=False)
        self.assertNotIn("life-ring-1", cat_no_r1["packs"])
        self.assertIn("life-ring-3", cat_no_r1["packs"])
        # Ring 2 and Ring 3 still share the Life Curriculum tree via tree_id
        self.assertEqual(len(cat_no_r1["trees"]), 1)
        self.assertEqual(cat_no_r1["trees"][0]["id"], "life-curriculum")
        # Personal Finance soft prerequisites auto-satisfy when Ring 1 is disabled
        ev_no_r1 = graph.evaluate_learner_graph(cat_no_r1, {})
        self.assertTrue(ev_no_r1["domains"]["personal-finance"]["unlocked"])

        # 2. Hard dependency: enabling backcountry-aquatics when life-ring-2 is disabled requires confirmation
        packs.set_pack_disabled(
            self.conn, "life-ring-2", disabled=True, cascade=False, packs_dir=REPO_PACKS_DIR
        )
        en_confirm = packs.set_pack_disabled(
            self.conn, "backcountry-aquatics", disabled=False, cascade=False, packs_dir=REPO_PACKS_DIR
        )
        self.assertFalse(en_confirm["ok"])
        self.assertTrue(en_confirm["requires_confirmation"])
        self.assertEqual([p["id"] for p in en_confirm["affected_packs"]], ["life-ring-2"])

        en_cascade = packs.set_pack_disabled(
            self.conn, "backcountry-aquatics", disabled=False, cascade=True, packs_dir=REPO_PACKS_DIR
        )
        self.assertTrue(en_cascade["ok"])
        self.assertEqual(set(en_cascade["updated_pack_ids"]), {"backcountry-aquatics", "life-ring-2"})

        # Disabling life-ring-2 while backcountry-aquatics is enabled requires confirmation
        dis_confirm = packs.set_pack_disabled(
            self.conn, "life-ring-2", disabled=True, cascade=False, packs_dir=REPO_PACKS_DIR
        )
        self.assertFalse(dis_confirm["ok"])
        self.assertTrue(dis_confirm["requires_confirmation"])
        self.assertEqual([p["id"] for p in dis_confirm["affected_packs"]], ["backcountry-aquatics"])

        # 3. Inspect & install an independent pack from a mock GitHub repo -> creates a 2nd tree!
        mock_repo = Path(self.tmpdir.name) / "mock_it_repo"
        it_dir = mock_repo / "packs" / "it-support"
        (it_dir / "domains" / "helpdesk" / "skills").mkdir(parents=True, exist_ok=True)
        (it_dir / "pack.json").write_text(
            json.dumps(
                {
                    "id": "it-support",
                    "name": "IT Support Technician",
                    "version": "1.0.0",
                    "description": "Independent workplace IT track.",
                    "ring_titles": {"1": "TIER 1 · HELPDESK"},
                }
            ),
            encoding="utf-8",
        )
        (it_dir / "domains" / "helpdesk" / "domain.json").write_text(
            json.dumps(
                {
                    "id": "helpdesk",
                    "name": "Helpdesk Fundamentals",
                    "short_name": "Helpdesk",
                    "ring": 1,
                    "order": 1,
                    "description": "Triage and resolve common tickets.",
                    "unlock_rules": None,
                }
            ),
            encoding="utf-8",
        )
        (it_dir / "domains" / "helpdesk" / "skills" / "ticket-triage.json").write_text(
            json.dumps(
                {
                    "id": "helpdesk.ticket-triage",
                    "domain_id": "helpdesk",
                    "name": "Ticket Triage",
                    "summary": "Prioritize and route incoming support requests.",
                    "order": 1,
                    "unlock_rules": None,
                    "scale": {
                        "2.0": {"label": "Foundational", "criteria": ["Classifies severity accurately."]},
                        "3.0": {"label": "Mastery", "criteria": ["Triages a full queue independently."]},
                        "4.0": {"label": "Above", "criteria": ["Coaches a teammate on triage."]},
                    },
                }
            ),
            encoding="utf-8",
        )

        inspected = sync.inspect_github_repo(
            self.conn,
            repo_url="https://github.com/example/it-curriculum",
            branch="main",
            packs_dir=self.local_packs,
            fetcher=lambda r, b, s: mock_repo,
        )
        self.assertEqual(len(inspected["packs"]), 1)
        self.assertEqual(inspected["packs"][0]["pack_id"], "it-support")
        self.assertTrue(inspected["packs"][0]["valid"])

        # Passing a repo_install session_token to apply_github_sync must fail cleanly with ValueError
        with self.assertRaises(ValueError):
            sync.apply_github_sync(
                self.conn,
                sync_token=inspected["session_token"],
                resolutions={},
                packs_dir=self.local_packs,
            )

        installed = sync.install_packs_from_session(
            self.conn,
            session_token=inspected["session_token"],
            pack_ids=["it-support"],
            packs_dir=self.local_packs,
        )
        self.assertTrue(installed["ok"])
        self.assertEqual(installed["installed_pack_ids"], ["it-support"])

        cat_two_trees = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        tree_ids = [t["id"] for t in cat_two_trees["trees"]]
        self.assertEqual(len(tree_ids), 2)
        self.assertIn("it-support", tree_ids)
        self.assertIn("demo", tree_ids)

        # 4. Removing it-support cleans up files & pack_sources cleanly
        rem = sync.remove_pack(self.conn, "it-support", cascade=False, packs_dir=self.local_packs)
        self.assertTrue(rem["ok"])
        self.assertFalse((self.local_packs / "it-support").exists())
        cat_after_rem = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertEqual(len(cat_after_rem["trees"]), 1)

    def test_catalog_mtime_cache_hits_and_invalidates_on_edit(self) -> None:
        from unittest import mock

        packs.clear_catalog_cache()
        with mock.patch("lc_engine.packs._scan_raw_packs_from_disk", wraps=packs._scan_raw_packs_from_disk) as spy:
            cat1 = packs.load_catalog(self.conn, packs_dir=self.local_packs)
            cat2 = packs.load_catalog(self.conn, packs_dir=self.local_packs)
            self.assertEqual(spy.call_count, 1)
            first_sid = next(iter(cat1["skills"]))
            self.assertEqual(cat1["skills"][first_sid]["name"], cat2["skills"][first_sid]["name"])

            # Mutating returned dict must not pollute cached raw catalog
            cat1["skills"][first_sid]["name"] = "MUTATED"
            cat3 = packs.load_catalog(self.conn, packs_dir=self.local_packs)
            self.assertEqual(spy.call_count, 1)
            self.assertNotEqual(cat3["skills"][first_sid]["name"], "MUTATED")

            # Editing a skill JSON file on disk invalidates cache automatically
            sfile = next(self.local_packs.rglob("skills/*.json"))
            raw = json.loads(sfile.read_text(encoding="utf-8"))
            target_sid = raw.get("id") or f"{sfile.parent.parent.name}.{sfile.stem}"
            raw["name"] = "Skill One Updated"
            sfile.write_text(json.dumps(raw), encoding="utf-8")

            cat4 = packs.load_catalog(self.conn, packs_dir=self.local_packs)
            self.assertEqual(spy.call_count, 2)
            self.assertEqual(cat4["skills"][target_sid]["name"], "Skill One Updated")

    def test_arbitrary_n_rings_validation_and_breadth_rules(self) -> None:
        base_scale = {
            "2.0": {"label": "Foundational", "criteria": ["Knows basics"]},
            "3.0": {"label": "Mastery", "criteria": ["Does it independently"]},
            "4.0": {"label": "Transfer", "criteria": ["Teaches others"]},
        }
        catalog = {
            "packs": {"p1": {"id": "p1", "name": "Five Ring Pack", "version": "1.0.0", "enabled": True}},
            "domains": {
                "d1": {
                    "id": "d1",
                    "pack_id": "p1",
                    "name": "Ring 1 Domain",
                    "short_name": "R1",
                    "description": "Foundations",
                    "ring": 1,
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": None,
                },
                "d4": {
                    "id": "d4",
                    "pack_id": "p1",
                    "name": "Ring 4 Domain",
                    "short_name": "R4",
                    "description": "Fourth ring specialization",
                    "ring": 4,
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": {"type": "skill_min", "skill_id": "d1.s1", "min_level": 2.0},
                },
                "d5": {
                    "id": "d5",
                    "pack_id": "p1",
                    "name": "Ring 5 Capstone",
                    "short_name": "R5",
                    "description": "Fifth ring capstone",
                    "ring": 5,
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": {
                        "type": "ring_breadth",
                        "ring": 4,
                        "min_level": 2.0,
                        "count_per_domain": 1,
                        "core_only": False,
                    },
                },
            },
            "skills": {
                "d1.s1": {
                    "id": "d1.s1",
                    "domain_id": "d1",
                    "pack_id": "p1",
                    "name": "Root Skill",
                    "summary": "Start here",
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": None,
                    "scale": base_scale,
                },
                "d4.s1": {
                    "id": "d4.s1",
                    "domain_id": "d4",
                    "pack_id": "p1",
                    "name": "Ring 4 Skill",
                    "summary": "Tier 4 skill",
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": None,
                    "scale": base_scale,
                },
                "d5.s1": {
                    "id": "d5.s1",
                    "domain_id": "d5",
                    "pack_id": "p1",
                    "name": "Ring 5 Skill",
                    "summary": "Tier 5 skill",
                    "order": 1,
                    "enabled": True,
                    "unlock_rules": None,
                    "scale": base_scale,
                },
            },
            "quizzes": {},
        }

        # Valid 5-ring catalog passes validation cleanly
        self.assertEqual(graph.validate_catalog(catalog), [])

        # Day 1: d4 and d5 locked
        ev0 = graph.evaluate_learner_graph(catalog, {})
        self.assertIn("d1", ev0["unlocked_domains"])
        self.assertNotIn("d4", ev0["unlocked_domains"])
        self.assertNotIn("d5", ev0["unlocked_domains"])

        # After d1.s1 reaches 2.0: d4 unlocks, d5 still gated by Ring 4 breadth
        ev1 = graph.evaluate_learner_graph(catalog, {"d1.s1": 2.0})
        self.assertIn("d4", ev1["unlocked_domains"])
        self.assertNotIn("d5", ev1["unlocked_domains"])

        # After d4.s1 reaches 2.0: Ring 4 breadth satisfied -> d5 unlocks
        ev2 = graph.evaluate_learner_graph(catalog, {"d1.s1": 2.0, "d4.s1": 2.0})
        self.assertIn("d5", ev2["unlocked_domains"])

        # Boundary checks: ring 0, negative, > MAX_RING, and bool rejected
        for bad_ring in (0, -1, graph.MAX_RING + 1, True):
            bad_cat = json.loads(json.dumps(catalog))
            bad_cat["domains"]["d4"]["ring"] = bad_ring
            errs = graph.validate_catalog(bad_cat)
            self.assertTrue(
                any("domain 'd4': 'ring'" in e for e in errs),
                f"Expected ring validation error for {bad_ring!r}, got {errs}",
            )

    def test_custom_pack_svg_icons_sanitize_load_validate_and_sync(self) -> None:
        from lc_engine import icons as lc_icons

        # 1. Valid stroke & filled SVGs parse cleanly into safe primitives
        valid_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" '
            'fill="none" stroke="currentColor">'
            '<title>Custom Kayak</title>'
            '<g><path d="M4 20c5-4 19-4 24 0Z"/><circle cx="16" cy="10" r="3"/></g>'
            '</svg>'
        )
        parsed = lc_icons.parse_svg_icon_text(valid_svg, label="kayak.svg")
        self.assertEqual(parsed["viewBox"], ["0", "0", "32", "32"])
        self.assertFalse(parsed["filled"])
        self.assertEqual(len(parsed["shapes"]), 2)
        self.assertEqual(parsed["shapes"][0]["tag"], "path")
        self.assertEqual(parsed["shapes"][1]["tag"], "circle")

        filled_svg = (
            '<svg viewBox="0 0 24 24" fill="currentColor" stroke="none">'
            '<polygon points="12,2 22,20 2,20"/>'
            '</svg>'
        )
        parsed_filled = lc_icons.parse_svg_icon_text(filled_svg, label="tri.svg")
        self.assertTrue(parsed_filled["filled"])
        self.assertEqual(parsed_filled["shapes"][0]["tag"], "polygon")

        # 2. Malicious / malformed SVGs are rejected
        bad_svgs = [
            '<svg viewBox="0 0 24 24"><script>alert(1)</script><path d="M0 0h24"/></svg>',
            '<svg viewBox="0 0 24 24"><path d="M0 0h24" onload="alert(1)"/></svg>',
            '<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg viewBox="0 0 24 24"><path d="M0 0h24"/></svg>',
            '<svg viewBox="0 0 24 24"><foreignObject><div>hi</div></foreignObject></svg>',
            '<svg viewBox="0 0 24 24"></svg>',
        ]
        for bad in bad_svgs:
            with self.assertRaises(ValueError):
                lc_icons.parse_svg_icon_text(bad, label="bad.svg")

        # 3. Pack loader discovers icons/*.svg, invalidates cache, and surfaces errors in validate_catalog
        icons_dir = self.local_packs / "demo" / "icons"
        icons_dir.mkdir(parents=True, exist_ok=True)
        (icons_dir / "kayak.svg").write_text(valid_svg, encoding="utf-8")

        cat = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertIn("kayak", cat["icons"])
        self.assertEqual(cat["packs"]["demo"]["icon_count"], 1)
        self.assertEqual(graph.validate_catalog(cat), [])

        # Unsafe SVG in pack icons/ surfaces as validation error without crashing catalog load
        (icons_dir / "evil.svg").write_text(bad_svgs[0], encoding="utf-8")
        cat_bad = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertNotIn("evil", cat_bad["icons"])
        errs = graph.validate_catalog(cat_bad)
        self.assertTrue(any("evil.svg" in e for e in errs))
        (icons_dir / "evil.svg").unlink()

        # 4. 3-way GitHub sync tracks and applies new/updated icons/*.svg
        up_icons = self.upstream_root / "icons"
        up_icons.mkdir(parents=True, exist_ok=True)
        (up_icons / "kayak.svg").write_text(valid_svg, encoding="utf-8")
        (up_icons / "paddle.svg").write_text(filled_svg, encoding="utf-8")

        sync.save_pack_source(
            self.conn,
            "demo",
            "https://github.com/example/demo",
            "main",
            "",
        )
        preview = sync.check_github_sync(
            self.conn,
            pack_id="demo",
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: self.upstream_root,
        )
        new_paths = [it["rel_path"] for it in preview["new_items"]]
        self.assertIn("icons/paddle.svg", new_paths)

        applied = sync.apply_github_sync(
            self.conn,
            preview["sync_token"],
            resolutions={},
            packs_dir=self.local_packs,
        )
        self.assertGreaterEqual(applied["added"], 1)
        self.assertTrue((icons_dir / "paddle.svg").is_file())
        cat_synced = packs.load_catalog(self.conn, packs_dir=self.local_packs, include_disabled=False)
        self.assertIn("paddle", cat_synced["icons"])

    def test_check_all_github_syncs_reports_versions_and_customizations(self) -> None:
        # Install a second pack from the same repo to verify multi-pack batch checking
        _build_pack_tree(self.local_packs / "pack-b", pack_id="pack-b")
        up_repo = self.root / "multi_upstream"
        _build_pack_tree(up_repo / "packs" / "demo", pack_id="demo")
        _build_pack_tree(up_repo / "packs" / "pack-b", pack_id="pack-b")

        # Configure sources for both packs pointing at the same repo
        sync.save_pack_source(self.conn, "demo", "https://github.com/example/suite", "main", "packs/demo")
        sync.save_pack_source(self.conn, "pack-b", "https://github.com/example/suite", "main", "packs/pack-b")

        # Baseline sync check/apply so stored hashes match v1.0.0
        init_batch = sync.check_all_github_syncs(
            self.conn,
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: up_repo,
        )
        self.assertEqual(init_batch["checked_count"], 2)
        self.assertEqual(init_batch["up_to_date_count"], 2)
        self.assertEqual(init_batch["updates"], [])
        self.assertEqual(init_batch["errors"], [])

        # Customize one skill in demo locally AND bump upstream demo to 1.1.0 touching that same skill
        packs.save_override(
            self.conn,
            entity_type="skill",
            entity_id="d-alpha.one",
            pack_id="demo",
            override_data={"summary": "Local custom summary"},
            packs_dir=self.local_packs,
        )
        demo_manifest = json.loads((up_repo / "packs/demo/pack.json").read_text())
        demo_manifest["version"] = "1.1.0"
        _write_json(up_repo / "packs/demo/pack.json", demo_manifest)
        demo_skill = json.loads((up_repo / "packs/demo/domains/d-alpha/skills/one.json").read_text())
        demo_skill["summary"] = "Upstream v1.1.0 summary"
        _write_json(up_repo / "packs/demo/domains/d-alpha/skills/one.json", demo_skill)

        # Leave pack-b untouched upstream -> should report up to date while demo reports 1.0.0 -> 1.1.0 + customized
        batch = sync.check_all_github_syncs(
            self.conn,
            packs_dir=self.local_packs,
            fetcher=lambda _r, _b, _s: up_repo,
        )
        self.assertEqual(batch["checked_count"], 2)
        self.assertEqual(batch["up_to_date_count"], 1)
        self.assertEqual(len(batch["updates"]), 1)
        upd = batch["updates"][0]
        self.assertEqual(upd["pack_id"], "demo")
        self.assertEqual(upd["local_version"], "1.0.0")
        self.assertEqual(upd["upstream_version"], "1.1.0")
        self.assertTrue(upd["has_customizations"])
        self.assertEqual(upd["conflict_skills_count"], 1)

        # Also exercise the fetcher=None path (grouping by repo/branch via _download_github_repo_root)
        from unittest import mock

        with mock.patch.object(
            sync,
            "_download_github_repo_root",
            return_value=(None, up_repo, "https://github.com/example/suite", "main", "", "abc1234"),
        ) as dl_spy:
            batch_dl = sync.check_all_github_syncs(self.conn, packs_dir=self.local_packs)
            # Both packs share the same repo+branch -> downloaded exactly ONCE
            self.assertEqual(dl_spy.call_count, 1)
            self.assertEqual(batch_dl["errors"], [])
            self.assertEqual(batch_dl["checked_count"], 2)
            self.assertEqual(len(batch_dl["updates"]), 1)

    def test_multi_tree_recommends_isolation_tree_description_and_ring_breadth_by_tree(self) -> None:
        multi_root = Path(self.tmpdir.name) / "multi_tree_packs"
        # Tree 1: life-ring-1 with explicit tree_description + 2 Ring 1 domains
        _write_json(
            multi_root / "life-ring-1/pack.json",
            {
                "id": "life-ring-1",
                "name": "Life Ring 1",
                "version": "1.0.0",
                "description": "Ring 1 pack description",
                "tree_id": "life-curriculum",
                "tree_name": "Life Curriculum",
                "tree_description": "Core everyday life skills tree summary.",
            },
        )
        for did, dname in (("life-a", "Life A"), ("life-b", "Life B")):
            _write_json(
                multi_root / f"life-ring-1/domains/{did}/domain.json",
                {
                    "id": did,
                    "name": dname,
                    "short_name": dname,
                    "ring": 1,
                    "order": 1,
                    "description": dname,
                    "unlock_rules": None,
                },
            )
            for idx in (1, 2):
                _write_json(
                    multi_root / f"life-ring-1/domains/{did}/skills/s{idx}.json",
                    {
                        "id": f"{did}.s{idx}",
                        "domain_id": did,
                        "name": f"{dname} Skill {idx}",
                        "summary": "Skill",
                        "order": idx,
                        "unlock_rules": None,
                        "scale": {
                            "2.0": {"label": "F", "criteria": ["c"]},
                            "3.0": {"label": "M", "criteria": ["c"]},
                            "4.0": {"label": "A", "criteria": ["c"]},
                        },
                    },
                )

        # Tree 2: cyber-1 softly recommends life-ring-1 -> MUST stay its own independent tree!
        _write_json(
            multi_root / "cyber-1/pack.json",
            {
                "id": "cyber-1",
                "name": "Cybersecurity Fundamentals",
                "version": "1.0.0",
                "description": "Hands-on networking and defensive security track.",
                "recommends": ["life-ring-1"],
            },
        )
        _write_json(
            multi_root / "cyber-1/domains/net-basics/domain.json",
            {
                "id": "net-basics",
                "name": "Networking Basics",
                "short_name": "Networking",
                "ring": 1,
                "order": 1,
                "description": "Packets and protocols.",
                "unlock_rules": None,
            },
        )
        _write_json(
            multi_root / "cyber-1/domains/net-basics/skills/tcp-ip.json",
            {
                "id": "net-basics.tcp-ip",
                "domain_id": "net-basics",
                "name": "TCP/IP Basics",
                "summary": "Understand IP addressing and ports.",
                "order": 1,
                "unlock_rules": None,
                "scale": {
                    "2.0": {"label": "F", "criteria": ["c"]},
                    "3.0": {"label": "M", "criteria": ["c"]},
                    "4.0": {"label": "A", "criteria": ["c"]},
                },
            },
        )

        cat = packs.load_catalog(self.conn, packs_dir=multi_root, include_disabled=False)
        trees_by_id = {t["id"]: t for t in cat["trees"]}
        self.assertEqual(set(trees_by_id.keys()), {"life-curriculum", "cyber-1"})
        self.assertEqual(
            trees_by_id["life-curriculum"]["description"],
            "Core everyday life skills tree summary.",
        )
        self.assertEqual(
            trees_by_id["cyber-1"]["description"],
            "Hands-on networking and defensive security track.",
        )

        ev = graph.evaluate_learner_graph(cat, {"life-a.s1": 2.0, "life-a.s2": 2.0})
        # Top-level ring_breadth and life-curriculum ring_breadth count ONLY life-curriculum's 2 Ring 1 domains
        self.assertEqual(ev["ring_breadth"]["1"]["core_domains_total"], 2)
        self.assertEqual(ev["ring_breadth"]["1"]["domains_at_2"], 1)
        self.assertEqual(ev["ring_breadth_by_tree"]["life-curriculum"]["1"]["core_domains_total"], 2)
        self.assertEqual(ev["ring_breadth_by_tree"]["cyber-1"]["1"]["core_domains_total"], 1)
        self.assertEqual(ev["ring_breadth_by_tree"]["cyber-1"]["1"]["domains_at_2"], 0)


if __name__ == "__main__":
    unittest.main()
