# 03 — Knowledge Checks (Level 2.0 Cap) & Workplace Learning Resources Guide

This guide defines the authoring standards, JSON contracts, source-vetting rules, and security boundaries for two core WorkCurriculum features:

1. **Objective Knowledge Checks (`quiz.json` v2)** — criterion-referenced checks strictly capped at **Level `2.0`** (`0.0`–`2.0`), with optional **`"partial_coverage": true`** for workplace domains.
2. **Curated Learning & Operational Resources (`resources` on `<skill-slug>.json`)** — verified books, guides, videos, interactives, and internal operational references (`runbook`, `sandbox`, `internal`) tagged by `experience_level`.

---

## Part A: Objective Knowledge Checks (`quiz.json` v2 — Strictly Capped at `2.0`)

### 1. Why the Level `2.0` Cap Matters
Under WorkCurriculum's Marzano + EPA contract:
- **Level `2.0`** is declarative knowledge, system mental models, and scenario/hazard recognition — reliably measurable by short objective questions.
- **Level `3.0`** (*Proficient / Entrusted*) requires **real-world independent performance or applied work entrustment** verified by a Manager or two `4.0` Peer Mentors — it can **NEVER** be granted by a multiple-choice quiz.

Capping Knowledge Checks strictly at **`2.0`** delivers four simultaneous wins:
1. **Marzano & EPA validity**: No unverified `3.0` entrustment without live real-world demonstration.
2. **Gordon L.E.T. trust**: Eliminates subjective *"I rate myself 3.0 → manager downgrades"* friction.
3. **Experienced-hire fast-forwarding**: Experienced engineers and analysts pass a 90-second Knowledge Check straight to `2.0` (*Foundations / Cleared for supervised work*) and jump straight into applied `3.0` work contexts.
4. **Zero compliance-test stigma**: Objective micro-scenarios with instant 1-sentence explanations act as low-friction study tools rather than punitive exams.

---

### 2. Authoring Standards for Knowledge Check Questions

| Dimension | Binding Standard |
|---|---|
| **Domain Coverage (`partial_coverage`)** | By default, `quiz.json` v2 covers **100% of enabled skills** in a domain. Workplace packs may set **`"partial_coverage": true`** when only a subset of domain skills (`>= 1`) benefit from an objective Knowledge Check (e.g., skipping facilitation or open-ended design skills where live walkthroughs are better). |
| **Questions per Covered Skill** | **3 questions default** (4 required whenever `scale["2.0"].criteria` has 4 bullets, and recommended for high-risk operational/security skills; **minimum 3** per covered skill). |
| **100% `2.0` Criterion Coverage** | Every question MUST reference a valid `criterion_index` (`0..k-1` into `skill.scale["2.0"].criteria`), AND **every `2.0` criterion of every covered skill must be covered by at least one question**. |
| **Answer Format & Length Fairness** | **3–4 plausible non-unsure options** (exactly 1 `"correct": true`, comparable lengths so "pick the longest option" fails) **PLUS** exactly 1 zero-shame **`"is_unsure": true`** option (`"I'm not sure yet"`, `"correct": false`, pinned last while non-unsure options shuffle on render). |
| **Formative Explanation** | Every question MUST include a concise 1-sentence `explanation` shown after answering so missed items immediately clarify the underlying principle. |
| **Critical-Risk / Safety Flag** | Tag high-consequence operational or safety misconceptions (e.g., skipping Security escalation on suspected data exfiltration, running unverified destructive production SQL, mixing hazardous chemicals) with **`"critical_safety": true`**. Missing or choosing "unsure" on a `critical_safety` item caps that skill at **`1.0` max** and surfaces a **`Critical risk` / `Safety review required`** highlight for brief live review before `1.5`/`2.0` confirmation. |
| **Adult Tone & Unlimited Retries** | Name checks **"Knowledge Check"** — never *"Exam"* or *"Compliance Test"*. Zero deficit wording or suspicion copy; unlimited zero-stigma retries after reviewing explanations and `resources`. |

---

### 3. Deterministic Scoring Rules (Hard-Capped at `2.0`)

Each covered skill's proposed level is computed deterministically:
- **3-Question Skill Block**: `0/3 → 0.0`, `1/3 → 0.5`, `2/3 → 1.5`, `3/3 → 2.0`.
- **4-Question Skill Block**: `0/4 → 0.0`, `1/4 → 0.5`, `2/4 → 1.0`, `3/4 → 1.5`, `4/4 → 2.0`.
- **Critical-Risk Override**: Any missed/unsure `"critical_safety": true` item caps that skill at **`min(computed, 1.0)`** and sets `safety_review_required: true`.
- **Global Hard Clamp**: Schema validation, `lc_engine/graph.py`, `lc_engine/ledger/placements.py`, and `public/app.js` all hard-clamp Knowledge Check proposals to **`<= 2.0`**.
- **Confirmation Flow (Zero PINs)**: Submitting a Knowledge Check queues a lightweight pending proposal for Manager/Org Admin 1-click confirmation (or confirms immediately when an authorized Manager/Org Admin submits during a side-by-side coaching session — never self-signed).

---

### 4. `quiz.json` v2 Schema (With Optional `partial_coverage`)

```json
{
  "schema_version": 2,
  "domain_id": "incident-triage",
  "title": "Incident Triage & Learning — Knowledge Check",
  "description": "Fast-forward Level 2.0 check for core severity classification and initial triage foundations. Strictly capped at Level 2.0.",
  "max_level": 2.0,
  "partial_coverage": true,
  "skill_checks": [
    {
      "skill_id": "incident-triage.severity-classification",
      "questions": [
        {
          "id": "severity-classification-q1",
          "criterion_index": 0,
          "critical_safety": false,
          "prompt": "A production API outage is preventing all customers in one major region from completing payments. Which factor primarily classifies this as SEV-1 rather than SEV-3?",
          "options": [
            { "id": "a", "label": "The total number of internal chat messages posted about the alert", "correct": false },
            { "id": "b", "label": "Broad customer-facing blast radius affecting a core revenue workflow", "correct": true },
            { "id": "c", "label": "Whether the failing service was deployed during business hours", "correct": false },
            { "id": "u", "label": "I'm not sure yet", "correct": false, "is_unsure": true }
          ],
          "explanation": "Severity tiers are driven by customer blast radius, critical workflow impact, and risk—not message volume or deploy timing."
        }
      ]
    }
  ]
}
```

---

## Part B: Workplace Learning & Operational Resources (`resources` Field on Skills)

### 1. Purpose
A proficiency scale defines *what mastery looks like*; `resources` eliminates blank-page friction by pointing team members directly to the exact runbook, staging sandbox, internal handbook, book chapter, or accredited technical guide needed to prepare for `2.0` and rehearse `3.0`.

### 2. Workplace `resources` JSON Schema

```json
"resources": [
  {
    "title": "Service Alert Triage & Rollback Runbook",
    "type": "runbook",
    "author_or_source": "Internal Platform Operations",
    "experience_level": "foundational",
    "covers_levels": ["2.0", "3.0"],
    "duration_or_scope": "10 min read + checklist",
    "co_review_recommended": false,
    "notes": "Canonical step-by-step stabilization commands, dashboard links, and safety stop-conditions."
  },
  {
    "title": "Incident Game-Day Fault-Injection Sandbox",
    "type": "sandbox",
    "author_or_source": "Internal Reliability Engineering",
    "experience_level": "foundational",
    "covers_levels": ["3.0"],
    "duration_or_scope": "45 min guided simulation",
    "co_review_recommended": false,
    "notes": "Isolated staging environment with safe synthetic alerts for practicing triage and rollback."
  },
  {
    "title": "Effective Troubleshooting",
    "type": "guide",
    "author_or_source": "Google SRE Book",
    "url": "https://sre.google/sre-book/effective-troubleshooting/",
    "experience_level": "foundational",
    "covers_levels": ["2.0", "3.0"],
    "duration_or_scope": "20 min read",
    "co_review_recommended": false,
    "notes": "Structured hypothesis-driven triage workflow separating immediate mitigation from root-cause analysis."
  }
]
```

#### Field Specification
| Field | Required? | Allowed Values / Rules |
|---|---|---|
| `title` | **Required** | Exact verified title of the runbook, sandbox, internal doc, book, video, or guide. |
| `type` | **Required** | One of: `"book"`, `"video"`, `"guide"`, `"interactive"`, `"runbook"`, `"sandbox"`, `"internal"`. |
| `author_or_source` | **Required** | Author, accredited engineering/standards body, or owning internal team (e.g., `"Internal Platform Operations"`). |
| `url` | **Required `https://`** for `video`, `guide`, `interactive`; **Optional** for `book`, `runbook`, `sandbox`, `internal` | Any non-empty `url` MUST start with `https://` with a valid host and zero whitespace (never `http://` or `javascript:`). Leaving `url` omitted on `runbook`/`sandbox`/`internal` keeps shareable or air-gapped packs portable without leaking private intranet hostnames. |
| `isbn` | Recommended for `book` | Check-digit-valid ISBN-13 when present (verified by validators). |
| `experience_level` | **Required** for workplace packs *(legacy packs may use `age_band`)* | One of: `"foundational"`, `"practitioner"`, `"senior"`, `"all-levels"`. *(Optional on the parent skill object as well.)* |
| `covers_levels` | **Required** | Non-empty subset of `["2.0", "3.0", "4.0"]`. |
| `duration_or_scope` | **Required** | Concrete commitment cue — e.g., `"10 min read + checklist"`, `"Ch. 4 (~18 pages)"`, `"45 min guided simulation"`. |
| `co_review_recommended` | Optional (default `false`) | Boolean; set `true` for high-blast-radius or sensitive topics where pairing with a Manager or Peer Mentor first is strongly advised. |
| `notes` | **Required** | 1 crisp sentence explaining *why* this resource matches this exact skill. |

### 3. Internal Resource Host Allowlist (`WC_INTERNAL_RESOURCE_HOSTS`)
For on-prem deployments that want to link `internal`, `runbook`, or `sandbox` resources directly to their intranet wiki, Confluence, staging environment, or Backstage portal while blocking arbitrary external domains:
- Set `WC_INTERNAL_RESOURCE_HOSTS` (comma-separated hostnames or wildcard suffixes, e.g. `wiki.corp.local,*.internal.corp`).
- Both WorkCurriculum's validator and `builder/validate.py --internal-hosts ...` verify that any non-empty `https://` URL on an `internal`, `runbook`, or `sandbox` resource matches the allowlist.

### 4. Strict Source-Vetting & Zero-Hallucination Policy
> **HARD RULE — ZERO HALLUCINATIONS**: Never fabricate a book title, ISBN-13, video ID, or `https://` URL from memory. Every external `https://` URL added to `packs/` must be verified live (`python3 scripts/check_resource_links.py --domain <domain-id> --fail-on-broken`). For internal team docs, runbooks, and staging sandboxes without a public URL, use `type: "runbook"`, `"sandbox"`, or `"internal"` with `url` omitted!

#### Preferred Workplace Resource Mix (1–3 Curated Resources per Skill)
- **Operational Practice First**: Pair one **internal `runbook` or `sandbox`** (how *your* team actually executes and rehearses safely) with one **canonical industry reference** (e.g., Google SRE Book, NIST SP 800-series, OWASP Cheat Sheet Series, Martin Fowler, RFCs, official cloud/language documentation, or a specific book chapter with valid ISBN-13).
- **Avoid**: Link-dumping 8+ URLs, paywalled-only vendor pitches, clickbait blogs, or generic 400-page books without a chapter bookmark in `duration_or_scope`.
