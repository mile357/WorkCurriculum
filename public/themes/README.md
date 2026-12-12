# WorkCurriculum — Modern Field Atlas Theme

WorkCurriculum uses a single cohesive visual system — **Modern Field Atlas** (`public/themes/atlas/`) — engineered for crisp readability, developmental clarity, and calm everyday team & 1-on-1 usability:

- **Field Atlas (Light Mode):** Warm archival paper canvas, cartographic grid lines, crisp drafting arcs, and grounded contrast.
- **Star Chart (Dark Mode):** Deep midnight observatory slate, subtle starfield depth, luminous constellation paths, and calm contrast.
- **Curated Personal Accents:** Individual ownership via 7 contrast-checked accent hues that never collide with invariant semantic mastery states (Proficient emerald, Mentor 4.0 gold, Pending amber, Lockout crimson).

Base tokens are loaded synchronously in `public/styles.css` for zero-flash first paint, while `GET /api/themes` serves `public/themes/atlas/theme.json` for mode/accent metadata.
