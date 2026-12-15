# WorkCurriculum — On-Demand Persona Simulation Gate (Fresh Eyes Review)

> **When to run**: Right after `python3 validate.py <pack-dir> --strict` passes with **0 errors**, before exporting your final bundle and rolling it out to real team members.

Automated validation (`validate.py --strict`) proves your pack is *structurally valid* and free of banned Method I phrases. **Persona Simulation** stress-tests whether the lived experience actually works for real adults at work — catching multidimensional skills, unlock bottlenecks, obvious quiz distractors, and onboarding friction.

---

## 1. Generate a Compact Live Dossier

Run the zero-dependency dossier script against your pack folder or exported JSON bundle:

```bash
# Inspect a pack directory:
python3 persona_sim_brief.py --pack examples/incident-response-starter

# Or inspect an exported import bundle:
python3 persona_sim_brief.py --bundle incident-response-bundle.json
```

This prints a clean, secret-free Markdown snapshot of the pack's Day-1 frontier, unlock gates, `work_activity` contexts, `2.0 / 3.0 / 4.0` scales, resources, and Level 2.0 Knowledge Checks.

---

## 2. Launch 5 Fresh Adversarial Personas in Your Coding Agent

Paste the dossier (along with [`review/04-review-rubric.md`](04-review-rubric.md)) into your AI coding agent (**Antigravity**, Claude Code, Cursor, or `/teamwork`) with this prompt so each persona runs in a **fresh, independent context**:

> *"Run a Persona Simulation Gate on the attached WorkCurriculum dossier using 5 fresh parallel subagents — one per persona below. Each persona must review ONLY from the lived user experience (never excusing friction because of schema compliance) and return: (1) First impression in 1 sentence, (2) Top 1–3 friction points or loopholes tagged `P1`/`P2`/`P3` with exact skill IDs, (3) Where I would abandon or work around this curriculum, and (4) One concrete simplification. Synthesize into a deduplicated P1/P2/P3 list and wait for my approval before editing any files."*

### The 5 WorkCurriculum Personas

1. **Day-1 New Hire (Zero Context)**
   - First week on the job; hasn't read Marzano theory or team tribal lore.
   - Tests: *Do I immediately know what to pick first? Are Day-1 roots genuinely achievable in my first week without gatekeeping or jargon? Do `2.0` resources tell me how to ramp fast?*
2. **Skeptical Senior Engineer (High Bar, Low Tolerance for Fluff)**
   - Allergic to corporate HR theater, condescending tone, and checkbox busywork.
   - Tests: *Does this respect adult competence? Are `3.0` criteria real operational craft rather than schoolwork? Does `4.0` feel genuinely voluntary and worthwhile?*
3. **Time-Crunched Manager (15-Minute 1-on-1)**
   - Sitting beside a direct report with 10 minutes left in a weekly 1-on-1.
   - Tests: *Can I tell immediately what qualifies for `2.5` vs `3.0`? Are `3.0` criteria verifiable inside a bounded ≤ 1–2 week vehicle without hunting through ambiguous prose?*
4. **Compliance / PIP-Minded Director (Adversarial Misuse Persona)**
   - Actively tries to turn the curriculum into a stack-ranking scoreboard, overdue-ticket tracker, or PIP evidence dossier.
   - Tests: *Are there any loopholes in wording, `work_context[]`, or criteria that leak gamification, quotas, deadlines, or HR judgment?*
5. **Neurodivergent / Accessibility-First IC**
   - Relies on external scaffolds (checklists, runbooks, written notes), explicit boundaries, and clear criteria.
   - Tests: *Are self-chosen scaffolds explicitly honored at `3.0`? Are there hidden executive-function traps, unbounded multi-month streaks, ambiguous criteria, or bundled "X & Y" skills?*

---

## 3. Triage, Fix & Re-Validate

- Fix all **P1 clarity, safety, multidimensional, or Method I issues** found by the 4-Lens Review Panel (`review/04-review-rubric.md`) and the 5 Personas.
- Re-run `python3 validate.py <pack-dir> --strict` and `python3 export_bundle.py <pack-dir> --strict -o <pack-id>-bundle.json` before importing into WorkCurriculum.
