"""Tests for the packs-core (read-only image packs) / packs-local (mutable volume) storage split."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest import mock

from lc_engine import db, packs, sync

_ENV_VARS = ("WC_PACKS_CORE_DIR", "WC_PACKS_LOCAL_DIR", "LC_PACKS_DIR")


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _scale(tag: str) -> dict:
    return {
        "2.0": {"label": "Foundations", "criteria": [f"{tag} 2.0 criterion"]},
        "3.0": {"label": "Proficient", "criteria": [f"{tag} 3.0 criterion"]},
        "4.0": {"label": "Advanced", "criteria": [f"{tag} 4.0 criterion"]},
    }


def _make_pack(
    base: Path,
    pack_id: str,
    domain_id: str,
    name: Optional[str] = None,
    requires: Optional[list] = None,
    dir_name: Optional[str] = None,
) -> Path:
    root = base / (dir_name or pack_id)
    manifest = {
        "id": pack_id,
        "name": name or f"Pack {pack_id}",
        "version": "1.0.0",
        "description": f"{pack_id} description",
        "author": "Tester",
        "source_repo": f"https://github.com/example/{pack_id}",
        "source_branch": "main",
        "source_path": "",
    }
    if requires:
        manifest["requires"] = requires
    _write_json(root / "pack.json", manifest)
    _write_json(
        root / "domains" / domain_id / "domain.json",
        {
            "id": domain_id,
            "name": f"Domain {domain_id}",
            "short_name": domain_id,
            "ring": 1,
            "order": 1,
            "icon": "compass",
            "accent_hint": "#00ABA9",
            "description": "Root domain",
            "unlock_rules": None,
        },
    )
    _write_json(
        root / "domains" / domain_id / "skills" / "one.json",
        {
            "id": f"{domain_id}.one",
            "domain_id": domain_id,
            "name": f"{domain_id} Skill One",
            "summary": "First skill",
            "order": 1,
            "unlock_rules": None,
            "scale": _scale(domain_id),
        },
    )
    return root


def _clean_env(**overrides: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _ENV_VARS}
    env.update(overrides)
    return env


class PacksSplitTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.core = self.root / "packs-core"
        self.local = self.root / "packs-local"
        self.core.mkdir()
        self.local.mkdir()
        self.conn = db.init_db(db.get_connection(self.root / "split.db"))
        packs.clear_catalog_cache()

    def tearDown(self) -> None:
        self.conn.close()
        packs.clear_catalog_cache()
        self.tmpdir.cleanup()

    def split_env(self):
        return mock.patch.dict(
            os.environ,
            _clean_env(WC_PACKS_CORE_DIR=str(self.core), WC_PACKS_LOCAL_DIR=str(self.local)),
            clear=True,
        )


class TestDirResolution(PacksSplitTestBase):
    def test_no_env_falls_back_to_repo_packs_unchanged(self) -> None:
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            self.assertEqual(packs.get_packs_dir(), packs._DEFAULT_PACKS_DIR)
            self.assertIsNone(packs.get_packs_core_dir())
            self.assertEqual(packs.get_pack_search_dirs(), [packs._DEFAULT_PACKS_DIR])
            self.assertEqual(packs.get_pack_search_dirs(self.local), [self.local])

    def test_writable_dir_precedence(self) -> None:
        legacy = self.root / "legacy"
        with mock.patch.dict(os.environ, _clean_env(LC_PACKS_DIR=str(legacy)), clear=True):
            self.assertEqual(packs.get_packs_dir(), legacy)
            self.assertEqual(packs.get_pack_search_dirs(), [legacy])
        with mock.patch.dict(
            os.environ,
            _clean_env(LC_PACKS_DIR=str(legacy), WC_PACKS_LOCAL_DIR=str(self.local)),
            clear=True,
        ):
            self.assertEqual(packs.get_packs_dir(), self.local)
            explicit = self.root / "explicit"
            self.assertEqual(packs.get_packs_dir(explicit), explicit)

    def test_search_dirs_core_first_and_explicit_dir_isolation(self) -> None:
        with self.split_env():
            self.assertEqual(packs.get_packs_dir(), self.local)
            self.assertEqual(packs.get_packs_core_dir(), self.core)
            self.assertEqual(packs.get_pack_search_dirs(), [self.core, self.local])
            # Explicit path that resolves to the default writable dir still sees core packs
            self.assertEqual(packs.get_pack_search_dirs(self.local), [self.core, self.local])
            self.assertEqual(
                packs.get_pack_search_dirs(str(self.local / ".." / "packs-local")),
                [self.core, self.local / ".." / "packs-local"],
            )
            # Any other explicit dir is isolated from core
            other = self.root / "other"
            self.assertEqual(packs.get_pack_search_dirs(other), [other])

    def test_core_equal_to_writable_is_deduped_as_local(self) -> None:
        with mock.patch.dict(
            os.environ,
            _clean_env(WC_PACKS_CORE_DIR=str(self.local), WC_PACKS_LOCAL_DIR=str(self.local)),
            clear=True,
        ):
            self.assertEqual(packs.get_pack_search_dirs(), [self.local])
            _make_pack(self.local, "solo", "solo-d")
            cat = packs.load_catalog(self.conn, include_disabled=True)
            self.assertEqual(cat["packs"]["solo"]["storage"], "local")


class TestMergedCatalog(PacksSplitTestBase):
    def test_core_and_local_merged_with_storage_field(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        _make_pack(self.local, "local-b", "local-d")
        with self.split_env():
            cat = packs.load_catalog(self.conn, include_disabled=True)
        self.assertEqual(cat["packs"]["core-a"]["storage"], "core")
        self.assertEqual(cat["packs"]["local-b"]["storage"], "local")
        self.assertIn("core-d.one", cat["skills"])
        self.assertIn("local-d.one", cat["skills"])
        self.assertEqual(cat["warnings"], [])

    def test_storage_is_local_without_core_dir(self) -> None:
        _make_pack(self.local, "local-b", "local-d")
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            cat = packs.load_catalog(self.conn, packs_dir=self.local, include_disabled=True)
        self.assertEqual(cat["packs"]["local-b"]["storage"], "local")

    def test_explicit_temp_dir_excludes_core_packs(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        other = self.root / "other"
        _make_pack(other, "iso", "iso-d")
        with self.split_env():
            cat = packs.load_catalog(self.conn, packs_dir=other, include_disabled=True)
            self.assertEqual(set(cat["packs"]), {"iso"})
            cat_local = packs.load_catalog(self.conn, packs_dir=self.local, include_disabled=True)
            self.assertIn("core-a", cat_local["packs"])

    def test_core_wins_pack_and_domain_collisions(self) -> None:
        _make_pack(self.core, "core-a", "core-d", name="Core Original")
        _make_pack(self.local, "core-a", "shadow-d", name="Local Shadow")
        _make_pack(self.local, "intruder", "core-d")
        with self.split_env():
            cat = packs.load_catalog(self.conn, include_disabled=True)
        self.assertEqual(cat["packs"]["core-a"]["name"], "Core Original")
        self.assertEqual(cat["packs"]["core-a"]["storage"], "core")
        self.assertNotIn("shadow-d", cat["domains"])
        self.assertEqual(cat["domains"]["core-d"]["pack_id"], "core-a")
        codes = {(w["code"], w["entity_id"]) for w in cat["warnings"]}
        self.assertIn(("pack_id_collision", "core-a"), codes)
        self.assertIn(("domain_id_collision", "core-d"), codes)

    def test_local_custom_sorts_last_overall(self) -> None:
        _make_pack(self.core, "zz-core", "zz-d")
        _make_pack(self.local, "local-custom", "zz-d", dir_name="local-custom")
        with self.split_env():
            cat = packs.load_catalog(self.conn, include_disabled=True)
        # local-custom loads after core packs, so the core domain wins
        self.assertEqual(cat["domains"]["zz-d"]["pack_id"], "zz-core")
        self.assertEqual(list(cat["packs"])[-1], "local-custom")

    def test_cache_invalidates_on_core_edit(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        with self.split_env():
            cat1 = packs.load_catalog(self.conn, include_disabled=True)
            self.assertEqual(set(cat1["packs"]), {"core-a"})
            _make_pack(self.core, "core-b", "core-e")
            cat2 = packs.load_catalog(self.conn, include_disabled=True)
            self.assertEqual(set(cat2["packs"]), {"core-a", "core-b"})

    def test_save_override_finds_base_hash_in_core(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        with self.split_env():
            cat = packs.load_catalog(self.conn, include_disabled=True)
            res = packs.save_override(self.conn, "skill", "core-d.one", "core-a", disabled=True)
        self.assertEqual(res["base_hash"], cat["skills"]["core-d.one"]["base_hash"])


class TestWritesStayLocal(PacksSplitTestBase):
    def test_custom_skill_lands_in_local_dir(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        with self.split_env():
            created = packs.create_custom_skill(
                self.conn,
                domain_id="core-d",
                name="Team Runbook",
                summary="Local team skill",
                unlock_rules=None,
                scale=_scale("custom"),
            )
            cat = packs.load_catalog(self.conn, include_disabled=True)
        expected = self.local / "local-custom" / "domains" / "core-d" / "skills" / "team-runbook.json"
        self.assertTrue(expected.is_file())
        self.assertFalse((self.core / "local-custom").exists())
        self.assertEqual(created["id"], "core-d.team-runbook")
        self.assertEqual(cat["skills"]["core-d.team-runbook"]["pack_id"], "local-custom")
        self.assertEqual(cat["packs"]["local-custom"]["storage"], "local")

    def test_remove_pack_refuses_core_but_removes_local(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        _make_pack(self.local, "local-b", "local-d")
        with self.split_env():
            with self.assertRaises(ValueError) as ctx:
                sync.remove_pack(self.conn, "core-a")
            self.assertIn("core pack", str(ctx.exception))
            self.assertIn("disable", str(ctx.exception))
            self.assertTrue((self.core / "core-a" / "pack.json").is_file())

            res = sync.remove_pack(self.conn, "local-b")
            self.assertTrue(res["ok"])
            self.assertFalse((self.local / "local-b").exists())
            cat = packs.load_catalog(self.conn, include_disabled=True)
            self.assertEqual(set(cat["packs"]), {"core-a"})

    def test_remove_pack_refuses_when_cascade_dependent_is_core(self) -> None:
        _make_pack(self.local, "local-base", "base-d")
        _make_pack(self.core, "core-dep", "dep-d", requires=["local-base"])
        with self.split_env():
            with self.assertRaises(ValueError) as ctx:
                sync.remove_pack(self.conn, "local-base", cascade=True)
            self.assertIn("core-dep", str(ctx.exception))
        self.assertTrue((self.local / "local-base" / "pack.json").is_file())

    def test_sync_checks_refuse_or_skip_core_pack(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        upstream = self.root / "upstream"
        _make_pack(upstream, "core-a", "core-d", name="Upstream")
        with self.split_env():
            with self.assertRaises(ValueError) as ctx:
                sync.check_github_sync(
                    self.conn, pack_id="core-a", fetcher=lambda _r, _b, _s: upstream / "core-a"
                )
            self.assertIn("core pack", str(ctx.exception))
            # Without a pack_id hint, the upstream id is still detected as core
            with self.assertRaises(ValueError):
                sync.check_github_sync(
                    self.conn,
                    repo_url="https://github.com/example/core-a",
                    fetcher=lambda _r, _b, _s: upstream / "core-a",
                )
            # Bulk check silently skips core packs
            report = sync.check_all_github_syncs(
                self.conn, fetcher=lambda _r, _b, _s: upstream / "core-a"
            )
            self.assertEqual(report["checked_count"], 0)
            self.assertEqual(report["errors"], [])
        self.assertEqual(list(self.local.iterdir()), [])

    def test_sync_local_pack_still_works_with_core_present(self) -> None:
        _make_pack(self.core, "core-a", "core-d")
        _make_pack(self.local, "local-b", "local-d")
        upstream = self.root / "upstream"
        _make_pack(upstream, "local-b", "local-d")
        with self.split_env():
            rep = sync.check_github_sync(
                self.conn, pack_id="local-b", fetcher=lambda _r, _b, _s: upstream / "local-b"
            )
            applied = sync.apply_github_sync(self.conn, rep["sync_token"], {})
        self.assertEqual(applied["pack_id"], "local-b")
        self.assertFalse((self.core / "local-b").exists())


if __name__ == "__main__":
    unittest.main()
