"""Regression & contract tests for DB pack assignments, searchable people picker API, and api.js wire contracts."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

import server
from lc_engine import db, db_packs, org
from lc_engine.identity import local

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
BUILDER_DIR = ROOT_DIR / "builder"
STARTER_PACK_DIR = BUILDER_DIR / "examples" / "incident-response-starter"

JSC_CANDIDATES = (
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    shutil.which("jsc") or "",
)
JSC_BIN = next((p for p in JSC_CANDIDATES if p and Path(p).is_file()), "")


class _HttpSession:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.cookies: Dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Any]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        headers: Dict[str, str] = {
            "Host": f"{self.host}:{self.port}",
            "Origin": f"http://{self.host}:{self.port}",
        }
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        body_bytes: Optional[bytes] = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(json_body).encode("utf-8")

        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        for hdr_key, hdr_val in resp.getheaders():
            if hdr_key.lower() == "set-cookie":
                sc = SimpleCookie()
                sc.load(hdr_val)
                for name, morsel in sc.items():
                    if morsel.value == "" or morsel["max-age"] == "0":
                        self.cookies.pop(name, None)
                    else:
                        self.cookies[name] = morsel.value
        conn.close()
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
        return resp.status, parsed


def _sample_bundle(pack_id: str, name: str) -> Dict[str, Any]:
    dom_id = f"{pack_id}-dom"
    return {
        "pack": {
            "id": pack_id,
            "name": name,
            "version": "1.0.0",
            "description": "Reusable role onboarding track.",
            "tree_id": pack_id,
            "tree_name": name,
        },
        "domains": [
            {
                "id": dom_id,
                "name": f"{name} Core",
                "short_name": "Core",
                "ring": 1,
                "order": 1,
                "icon": "shield",
                "accent_hint": "#1F8A88",
                "description": "Core operational foundations.",
                "unlock_rules": None,
            }
        ],
        "skills": [
            {
                "id": f"{dom_id}.first-skill",
                "domain_id": dom_id,
                "name": "First Capability",
                "summary": "Perform the core operational check independently.",
                "order": 1,
                "skill_type": "capability",
                "unlock_rules": None,
                "scale": {
                    "2.0": {
                        "label": "Foundations",
                        "criteria": [
                            "Explains core system components and safety boundaries.",
                            "Identifies common failure signals in telemetry.",
                        ],
                    },
                    "3.0": {
                        "label": "Proficient",
                        "criteria": [
                            "Completes the operational procedure cleanly using team runbooks.",
                            "Verifies post-action health with zero safety violations.",
                        ],
                    },
                    "4.0": {
                        "label": "Advanced (Complete at least one)",
                        "criteria": [
                            "Hardens the procedure to eliminate a recurring failure mode.",
                            "Mentors a teammate through their first session with criterion-based feedback.",
                        ],
                    },
                },
                "resources": [],
            }
        ],
        "quizzes": [],
        "icons": {},
    }


class TestAssignmentsAndPeopleSearchApi(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(
            os.environ,
            {"WC_PBKDF2_ITERATIONS": "10000", "WC_SETUP_TOKEN": "assign-test-token"},
        )
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.packs_dir = Path(self.tmpdir.name) / "packs"
        self.packs_dir.mkdir(parents=True)
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

        # Org tree:
        #   admin (super admin)
        #   ├── mgr_a (line manager)
        #   │   ├── alice
        #   │   └── bob
        #   ├── mgr_b (line manager)
        #   │   └── carol
        #   └── author (pure can_author_curricula, no reports)
        self.admin = org.create_user(
            self.conn,
            "Org Admin",
            email="admin@example.com",
            job_title="Director",
            is_super_admin=True,
            username="admin",
            password="CorrectHorseBattery1!",
        )

        self.mgr_a = org.create_user(
            self.conn,
            "Manager Alpha",
            email="alpha@example.com",
            job_title="Eng Manager",
            manager_id=self.admin["id"],
            username="mgra",
            password="CorrectHorseBattery2!",
        )

        self.alice = org.create_user(
            self.conn, "Alice Rivera", email="alice@example.com", job_title="Platform Engineer", manager_id=self.mgr_a["id"]
        )
        self.bob = org.create_user(
            self.conn, "Bob Chen", email="bob@example.com", job_title="SRE", manager_id=self.mgr_a["id"]
        )

        self.mgr_b = org.create_user(
            self.conn, "Manager Beta", email="beta@example.com", job_title="Sec Manager", manager_id=self.admin["id"]
        )
        self.carol = org.create_user(
            self.conn, "Carol Singh", email="carol@example.com", job_title="Security Analyst", manager_id=self.mgr_b["id"]
        )

        self.author = org.create_user(
            self.conn,
            "Curriculum Author",
            email="author@example.com",
            job_title="Enablement Lead",
            can_author_curricula=True,
            username="author",
            password="CorrectHorseBattery3!",
        )

        self.httpd = server.WorkCurriculumServer(
            ("127.0.0.1", 0),
            server.WorkCurriculumHandler,
            conn=self.conn,
            public_dir=PUBLIC_DIR,
            packs_dir=self.packs_dir,
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()

    def _login(self, username: str, password: str) -> _HttpSession:
        sess = _HttpSession("127.0.0.1", self.port)
        st, _ = sess.request("POST", "/api/auth/login", {"username": username, "password": password})
        self.assertEqual(st, 200)
        return sess

    def test_import_unassigned_by_default_and_assignment_lifecycle(self) -> None:
        admin_sess = self._login("admin", "CorrectHorseBattery1!")

        # Import two packs with NO assign_to specified -> both start with 0 assignments
        st1, imp1 = admin_sess.request(
            "POST",
            "/api/curricula/import",
            {"bundle": _sample_bundle("se1-platform-ops", "SE1 Platform Ops"), "commit": True},
        )
        self.assertEqual(st1, 201, imp1)
        self.assertEqual(imp1["pack"]["assignments"], [])

        st2, imp2 = admin_sess.request(
            "POST",
            "/api/curricula/import",
            {"bundle": _sample_bundle("sec-oncall", "Security On-Call"), "commit": True},
        )
        self.assertEqual(st2, 201, imp2)

        # Listing db-packs reports active_assignment_count == 0
        st_list, packs_res = admin_sess.request("GET", "/api/curricula/db-packs")
        self.assertEqual(st_list, 200)
        by_id = {p["pack_id"]: p for p in packs_res["packs"]}
        self.assertEqual(by_id["se1-platform-ops"]["active_assignment_count"], 0)
        self.assertEqual(by_id["sec-oncall"]["active_assignment_count"], 0)

        # Assign pack 1 to Alice (single) and pack 2 to Carol (single)
        st_a1, a1 = admin_sess.request(
            "POST",
            "/api/curricula/assignments",
            {"pack_id": "se1-platform-ops", "target_type": "user", "target_user_id": self.alice["id"]},
        )
        self.assertEqual(st_a1, 201, a1)
        self.assertEqual(a1["assignment"]["target_user_name"], "Alice Rivera")
        self.assertEqual(len(a1["assignments"]), 1)

        st_a2, a2 = admin_sess.request(
            "POST",
            "/api/curricula/assignments",
            {"pack_id": "sec-oncall", "target_type": "user", "target_user_id": self.carol["id"]},
        )
        self.assertEqual(st_a2, 201, a2)

        # GET /api/curricula/assignments?pack_id=se1-platform-ops returns ONLY pack 1's assignment
        st_get, got = admin_sess.request("GET", "/api/curricula/assignments?pack_id=se1-platform-ops")
        self.assertEqual(st_get, 200)
        self.assertEqual(len(got["assignments"]), 1)
        self.assertEqual(got["assignments"][0]["pack_id"], "se1-platform-ops")
        self.assertEqual(got["assignments"][0]["target_user_name"], "Alice Rivera")

        # Alice sees the pack in her catalog; Bob does not
        self.assertIn("se1-platform-ops", db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)["packs"])
        self.assertNotIn("se1-platform-ops", db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)["packs"])

        # Remove Alice's assignment -> disappears from active list & get_db_pack, still visible if include_revoked=1
        aid = a1["assignment"]["id"]
        st_del, del_res = admin_sess.request("DELETE", f"/api/curricula/assignments/{aid}")
        self.assertEqual(st_del, 200)
        self.assertIsNotNone(del_res["assignment"]["revoked_at"])

        st_after, after_list = admin_sess.request("GET", "/api/curricula/assignments?pack_id=se1-platform-ops")
        self.assertEqual(st_after, 200)
        self.assertEqual(after_list["assignments"], [])

        st_inc, inc_list = admin_sess.request(
            "GET", "/api/curricula/assignments?pack_id=se1-platform-ops&include_revoked=1"
        )
        self.assertEqual(st_inc, 200)
        self.assertEqual(len(inc_list["assignments"]), 1)
        self.assertIsNotNone(inc_list["assignments"][0]["revoked_at"])

        # Reassign same pack to Bob without re-uploading or changing IDs
        st_bob, bob_asg = admin_sess.request(
            "POST",
            "/api/curricula/assignments",
            {"pack_id": "se1-platform-ops", "target_type": "user", "target_user_id": self.bob["id"]},
        )
        self.assertEqual(st_bob, 201)
        self.assertEqual(bob_asg["assignment"]["target_user_name"], "Bob Chen")
        self.assertNotIn("se1-platform-ops", db_packs.catalog_for(self.conn, self.alice["id"], packs_dir=self.packs_dir)["packs"])
        self.assertIn("se1-platform-ops", db_packs.catalog_for(self.conn, self.bob["id"], packs_dir=self.packs_dir)["packs"])

    def test_batch_assignments_idempotent_and_atomic_authz(self) -> None:
        admin_sess = self._login("admin", "CorrectHorseBattery1!")
        mgra_sess = self._login("mgra", "CorrectHorseBattery2!")

        st, _ = admin_sess.request(
            "POST",
            "/api/curricula/import",
            {"bundle": _sample_bundle("role-sre", "SRE Role Pack"), "commit": True},
        )
        self.assertEqual(st, 201)

        # Manager A attempts mixed batch: Alice (descendant) + Carol (outside subtree) -> atomic 403, ZERO writes
        st_forbid, _ = mgra_sess.request(
            "POST",
            "/api/curricula/assignments",
            {
                "pack_id": "role-sre",
                "target_type": "user",
                "target_user_ids": [self.alice["id"], self.carol["id"]],
            },
        )
        self.assertEqual(st_forbid, 403)
        _, empty_after = admin_sess.request("GET", "/api/curricula/assignments?pack_id=role-sre")
        self.assertEqual(empty_after["assignments"], [])

        # Manager A assigns to Alice + Bob in one batch
        st_batch, batch_res = mgra_sess.request(
            "POST",
            "/api/curricula/assignments",
            {
                "pack_id": "role-sre",
                "target_type": "user",
                "target_user_ids": [self.alice["id"], self.bob["id"], self.alice["id"]],
            },
        )
        self.assertEqual(st_batch, 201, batch_res)
        self.assertEqual(len(batch_res["assignments"]), 2)
        names = [a["target_user_name"] for a in batch_res["assignments"]]
        self.assertEqual(names, ["Alice Rivera", "Bob Chen"])

        # Re-submitting overlapping batch is idempotent (no duplicate rows)
        st_idem, idem_res = admin_sess.request(
            "POST",
            "/api/curricula/assignments",
            {
                "pack_id": "role-sre",
                "target_type": "user",
                "target_user_ids": [self.bob["id"], self.carol["id"]],
            },
        )
        self.assertEqual(st_idem, 201)
        self.assertEqual(len(idem_res["assignments"]), 2)

        _, final_list = admin_sess.request("GET", "/api/curricula/assignments?pack_id=role-sre")
        self.assertEqual(len(final_list["assignments"]), 3)

        # Batch subtree assignment for Manager A & Manager B
        st_sub, sub_res = admin_sess.request(
            "POST",
            "/api/curricula/assignments",
            {
                "pack_id": "role-sre",
                "target_type": "subtree",
                "target_user_ids": [self.mgr_a["id"], self.mgr_b["id"]],
            },
        )
        self.assertEqual(st_sub, 201, sub_res)
        self.assertEqual(len(sub_res["assignments"]), 2)

    def test_people_search_assignable_managers_only_and_over_25_users(self) -> None:
        # Create 30 more users under Manager Alpha so org exceeds legacy 25-user cap
        for i in range(1, 31):
            org.create_user(
                self.conn,
                f"Engineer {i:02d}",
                email=f"eng{i:02d}@example.com",
                job_title="Platform Engineer",
                manager_id=self.mgr_a["id"],
            )

        admin_sess = self._login("admin", "CorrectHorseBattery1!")
        mgra_sess = self._login("mgra", "CorrectHorseBattery2!")

        # Admin requesting limit=200 gets all 37 active users (>25)
        st, res_all = admin_sess.request(
            "GET", "/api/people/search?scope=subtree&assignable_only=1&limit=200"
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(res_all["people"]), 37)

        # managers_only=1 returns only users with direct reports, with subtree_count populated
        st_m, res_mgrs = admin_sess.request(
            "GET", "/api/people/search?scope=subtree&assignable_only=1&managers_only=1&limit=200"
        )
        self.assertEqual(st_m, 200)
        mgr_by_id = {p["id"]: p for p in res_mgrs["people"]}
        self.assertEqual(set(mgr_by_id.keys()), {self.admin["id"], self.mgr_a["id"], self.mgr_b["id"]})
        self.assertEqual(mgr_by_id[self.mgr_a["id"]]["report_count"], 32)
        self.assertEqual(mgr_by_id[self.mgr_a["id"]]["subtree_count"], 32)
        self.assertEqual(mgr_by_id[self.admin["id"]]["subtree_count"], 35)

        # Manager Alpha with assignable_only=1 sees ONLY descendants (never self, never Carol/Admin)
        st_ma, res_ma = mgra_sess.request(
            "GET", "/api/people/search?scope=subtree&assignable_only=1&limit=200"
        )
        self.assertEqual(st_ma, 200)
        ma_ids = {p["id"] for p in res_ma["people"]}
        self.assertNotIn(self.mgr_a["id"], ma_ids)
        self.assertNotIn(self.carol["id"], ma_ids)
        self.assertIn(self.alice["id"], ma_ids)
        self.assertEqual(len(ma_ids), 32)

        # Filtering by manager name matches reports under that manager
        st_q, res_q = admin_sess.request(
            "GET", "/api/people/search?scope=subtree&q=Manager%20Beta&limit=50"
        )
        self.assertEqual(st_q, 200)
        q_names = {p["display_name"] for p in res_q["people"]}
        self.assertIn("Manager Beta", q_names)
        self.assertIn("Carol Singh", q_names)
        self.assertNotIn("Alice Rivera", q_names)


class TestApiJsWireContract(unittest.TestCase):
    def test_api_js_helpers_emit_canonical_snake_case_payloads(self) -> None:
        api_js = (PUBLIC_DIR / "js" / "api.js").read_text(encoding="utf-8")

        # Static guard: guide-packs-panel must never call fetchCurriculumAssignments with a raw string
        panel_js = (PUBLIC_DIR / "js" / "guide" / "guide-packs-panel.js").read_text(encoding="utf-8")
        self.assertNotIn("fetchCurriculumAssignments(pack.id)", panel_js)

        if not JSC_BIN:
            self.skipTest("JavaScriptCore (jsc) not available on this platform")

        # Strip ES `export` keywords and execute all public/js/api.js helpers against a recording fetch()
        runnable = re.sub(r"(?m)^export\s+", "", api_js)
        driver = (
            r"""
class FormData {}
class URLSearchParams {
  constructor() { this._pairs = []; }
  set(k, v) {
    const key = String(k);
    const val = String(v);
    const idx = this._pairs.findIndex(([pk]) => pk === key);
    if (idx >= 0) this._pairs[idx] = [key, val];
    else this._pairs.push([key, val]);
  }
  toString() {
    return this._pairs.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
  }
}
"""
            + runnable
            + r"""
const recorded = [];
globalThis.fetch = async (url, options = {}) => {
  recorded.push({
    url,
    method: options.method || "GET",
    body: options.body ? JSON.parse(options.body) : null,
  });
  return {
    ok: true,
    status: 200,
    text: async () => JSON.stringify({ ok: true }),
  };
};

let done = false;
let errOut = null;
(async () => {
  await fetchDbPacks({ scope: "shared_db", ownerUserId: 7 });
  await importCurriculumBundle({
    bundle: { pack: { id: "demo" } },
    scope: "shared_db",
    ownerUserId: 9,
    expectedRevision: 2,
    assignTo: "none",
    commit: true,
  });
  await cloneSkillToIndividual({
    ownerUserId: 5,
    sourceSkillId: "dom.sk",
    packId: "ind-u5-track",
    expectedRevision: 1,
    overrides: { name: "Tailored" },
  });
  await fetchCurriculumAssignments({ packId: "se1-ai-platform-ops" });
  await fetchCurriculumAssignments("se1-ai-platform-ops");
  await createCurriculumAssignment({
    packId: "se1-ai-platform-ops",
    targetType: "user",
    targetUserId: 42,
  });
  await createCurriculumAssignment({
    packId: "se1-ai-platform-ops",
    targetType: "subtree",
    targetUserIds: [10, 11],
  });
  await revokeCurriculumAssignment(99);
  await searchPeople({
    scope: "subtree",
    query: "alice",
    limit: 100,
    managersOnly: true,
    assignableOnly: true,
  });
  done = true;
  print(JSON.stringify(recorded));
})().catch((e) => { errOut = e; });
if (typeof drainMicrotasks === "function") drainMicrotasks();
if (errOut) throw errOut;
if (!done) throw new Error("Async test did not finish");
"""
        )
        proc = subprocess.run(
            [JSC_BIN, "-e", driver],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"jsc failed:\n{proc.stderr}\n{proc.stdout}")
        calls: List[Dict[str, Any]] = json.loads(proc.stdout.strip())

        # Every emitted URL must match a registered server.py route and use canonical snake_case keys
        for call in calls:
            path_only = call["url"].split("?", 1)[0]
            route, _ = server.resolve_route(call["method"], path_only)
            self.assertIsNotNone(route, f"No server.py route for {call['method']} {path_only}")
            if call["body"] is not None:
                for k in call["body"].keys():
                    self.assertRegex(
                        k,
                        r"^[a-z][a-z0-9_]*$",
                        f"Non-snake_case wire key {k!r} sent to {call['method']} {call['url']}",
                    )

        # Spot-check exact payloads for the assignment & people search helpers
        by_url_and_method = [(c["method"], c["url"], c["body"]) for c in calls]
        self.assertIn(("GET", "/api/curricula/assignments?pack_id=se1-ai-platform-ops", None), by_url_and_method)
        self.assertEqual(
            by_url_and_method.count(("GET", "/api/curricula/assignments?pack_id=se1-ai-platform-ops", None)),
            2,
        )
        self.assertIn(
            (
                "POST",
                "/api/curricula/assignments",
                {"pack_id": "se1-ai-platform-ops", "target_type": "user", "target_user_id": 42},
            ),
            by_url_and_method,
        )
        self.assertIn(
            (
                "POST",
                "/api/curricula/assignments",
                {"pack_id": "se1-ai-platform-ops", "target_type": "subtree", "target_user_ids": [10, 11]},
            ),
            by_url_and_method,
        )
        search_call = calls[-1]
        self.assertEqual(search_call["method"], "GET")
        self.assertIn("scope=subtree", search_call["url"])
        self.assertIn("q=alice", search_call["url"])
        self.assertIn("limit=100", search_call["url"])
        self.assertIn("managers_only=1", search_call["url"])
        self.assertIn("assignable_only=1", search_call["url"])


if __name__ == "__main__":
    unittest.main()
