# WorkCurriculum — On-Demand Persona Simulation Gate (Level 9)

> **When to run**: Manually at major milestone gates, UX changes, or **right after generating a new curriculum pack with `WorkCurriculumBuilder`** — *never* inside automated `unittest` suites (keeping WorkCurriculum's zero-outbound-LLM invariant intact).

Automated tests prove your code is *correct* and *secure*. **Persona Simulation** stress-tests whether the lived experience actually works for real adults at work before you onboard real team members.

---

## 1. Generate a Compact Live Dossier

Run the zero-dependency dossier script against either a newly authored curriculum pack/bundle or the starter pack:

```bash
# Inspect a pack directory built with WorkCurriculumBuilder:
python3 scripts/persona_sim_brief.py --pack builder/examples/incident-response-starter

# Or inspect an exported import bundle:
python3 scripts/persona_sim_brief.py --bundle /tmp/my-team-bundle.json
```

This prints a clean, secret-free Markdown snapshot of the pack's Day-1 frontier, unlock gates, `work_activity` contexts, `2.0 / 3.0 / 4.0` scales, resources, and Level 2.0 Knowledge Checks.

---

## 2. Launch 5 Fresh Adversarial Personas in Your Coding Agent

Paste the dossier (plus screenshots of any new UI screens if auditing UI) into **Antigravity** (or `/teamwork`) with this prompt so each persona runs in a **fresh, independent context**:

> *"Run a Persona Simulation Gate on the attached WorkCurriculum dossier/screens using 5 fresh parallel subagents — one per persona below. Each persona must review ONLY from the lived user experience (never excusing friction because of backend elegance) and return: (1) First impression in 1 sentence, (2) Top 1–3 friction points or loopholes tagged `P1`/`P2`/`P3` with exact skill/screen locators, (3) Where I would abandon or work around this tool, and (4) One concrete simplification. Synthesize into a deduplicated P1/P2/P3 list and wait for my approval before editing any files."*

### The 5 WorkCurriculum Personas

1. **Day-1 New Hire (Zero Context)**
   - First week on the job; hasn't read `CONTRACTS.md` or Marzano theory.
   - Tests: *Do I immediately know what to click first? Are Day-1 roots genuinely achievable in my first week without gatekeeping or jargon? Do `2.0` resources tell me how to ramp fast?*
2. **Skeptical Senior Engineer (High Bar, Low Tolerance for Fluff)**
   - Allergic to corporate HR theater, condescending tone, and checkbox busywork.
   - Tests: *Does this respect adult competence? Are `3.0` criteria real operational craft rather than schoolwork? Does `4.0` feel genuinely voluntary and worthwhile?*
3. **Time-Crunched Manager (15-Minute 1-on-1)**
   - Sitting beside a direct report with 10 minutes left in a weekly 1-on-1.
   - Tests: *Can I see what they're focused on, calibrate a `2.5` or approve a `3.0` in 1–2 clicks, or tailor an individual `ind-*` skill without hunting through nested tabs?*
4. **Compliance / PIP-Minded Director (Adversarial Misuse Persona)**
   - Actively tries to turn WorkCurriculum into a stack-ranking scoreboard, overdue-ticket tracker, or PIP evidence dossier.
   - Tests: *Are there any loopholes in wording, metrics, `work_context[]`, or UI labels that leak gamification, quotas, deadlines, or HR judgment?*
5. **Neurodivergent / Accessibility-First IC**
   - Relies on external scaffolds (checklists, runbooks, written notes), screen legibility, and clear bounded expectations.
   - Tests: *Are self-chosen scaffolds explicitly honored at `3.0`? Are there hidden executive-function traps, unbounded multi-month streaks, ambiguous criteria, or inaccessible UI controls?*

---

## 3. Triage & Compound

- Fix **P1 clarity, safety, or Method I violations** before rolling the pack or UI out to real teammates.
- Record any recurring authoring or UX lessons in `docs/solutions/` (or promote universal ones to `SoftwarePrinter`).
