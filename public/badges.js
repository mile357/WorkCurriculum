/**
 * WorkCurriculum — National Park / Field Atlas Round SVG Badge System
 *
 * Single source of truth for:
 *   - 151 visually unique minimalist SVG emblems (one per core skill)
 *   - 15 domain badge emblems + general icon-name fallbacks for custom/extension packs
 *   - Circular SVG badge rendering for Home rail, Login digital sash, Skill Detail, and Tree Map
 */

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  return node;
}

/**
 * General icon-name fallbacks (used by domain.icon, optional skill.badge_icon,
 * custom team skills, and community extension packs).
 */
export const ICON_NAME_PATHS = {
  flame: [
    "M12 3c2 3 5 5.5 5 9a5 5 0 1 1-10 0c0-2 1-4 2.5-5.5C9.5 8 10.5 9 11 9c-.5-2 0-4.2 1-6Z",
  ],
  compass: [
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "m15.5 8.5-2.2 5.2-5.3 2.3 2.2-5.2 5.3-2.3Z",
  ],
  heart: [
    "M12 20s-7-4.5-8.5-9A4.8 4.8 0 0 1 12 6.8 4.8 4.8 0 0 1 20.5 11c-1.5 4.5-8.5 9-8.5 9Z",
  ],
  "heart-pulse": [
    "M12 20s-7-4.5-8.5-9A4.8 4.8 0 0 1 12 6.8 4.8 4.8 0 0 1 20.5 11c-1.5 4.5-8.5 9-8.5 9Z",
    "M7.5 12h2.2l1.3-2.6 2 5 1.3-2.4h2.2",
  ],
  activity: [
    "M3 12h4l2.5-6 4 12 2.5-6H21",
  ],
  cross: [
    "M9 3h6v6h6v6h-6v6H9v-6H3V9h6V3Z",
  ],
  wrench: [
    "M14.7 6.3a4 4 0 0 0-5.4 5.4l-5 5a1.5 1.5 0 0 0 2.1 2.1l5-5a4 4 0 0 0 5.4-5.4l-2.3 2.3-2.1-2.1 2.3-2.3Z",
  ],
  home: [
    "M3 11.5 12 4l9 7.5M5.5 10.5V20h13v-9.5",
    "M9.5 20v-5.5h5V20",
  ],
  shield: [
    "M12 3 5 6v5.5c0 4.5 3 8.2 7 9.5 4-1.3 7-5 7-9.5V6l-7-3Z",
  ],
  book: [
    "M4 5.5A2.5 2.5 0 0 1 6.5 3H12v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z",
    "M20 5.5A2.5 2.5 0 0 0 17.5 3H12v17h5.5A2.5 2.5 0 0 1 20 22V5.5Z",
  ],
  calculator: [
    "M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z",
    "M8 7h8M8 12h2M12 12h2M16 12h.01M8 16h2M12 16h2M16 16h.01",
  ],
  clock: [
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "M12 7v5l3 2",
  ],
  target: [
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z",
    "M12 12h.01",
  ],
  wallet: [
    "M4 7a2 2 0 0 1 2-2h12v14H6a2 2 0 0 1-2-2V7Z",
    "M16 11h4v4h-4a2 2 0 0 1 0-4Z",
  ],
  scale: [
    "M12 3v18M6 21h12M5 7h14",
    "m5 7-2.5 6h5L5 7Zm14 0-2.5 6h5L19 7Z",
  ],
  flask: [
    "M9 3h6M10 3v5.5L5.2 17.5A2 2 0 0 0 7 20.5h10a2 2 0 0 0 1.8-3L14 8.5V3",
  ],
  atom: [
    "M12 12h.01",
    "M12 4c2.8 0 5 3.6 5 8s-2.2 8-5 8-5-3.6-5-8 2.2-8 5-8Z",
    "M5.1 8c1.4-2.4 5.6-2.5 9.4-.3 3.8 2.2 5.8 5.9 4.4 8.3-1.4 2.4-5.6 2.5-9.4.3C5.7 14.1 3.7 10.4 5.1 8Z",
    "M18.9 8c1.4 2.4-.6 6.1-4.4 8.3-3.8 2.2-8 2.1-9.4-.3-1.4-2.4.6-6.1 4.4-8.3 3.8-2.2 8-2.1 9.4.3Z",
  ],
  landmark: [
    "M3 20h18M4 17h16M6 17V10M10 17V10M14 17V10M18 17V10M3 10l9-6 9 6H3Z",
  ],
  users: [
    "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM4 19a5 5 0 0 1 10 0M16.5 11a2.5 2.5 0 1 0 0-5M17 14.5a4 4 0 0 1 3 4.5",
  ],
  briefcase: [
    "M4 8h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1Z",
    "M9 8V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3M3 13h18",
  ],
  waves: [
    "M3 9c2-1.5 4-1.5 6 0s4 1.5 6 0 4-1.5 6 0",
    "M3 15c2-1.5 4-1.5 6 0s4 1.5 6 0 4-1.5 6 0",
  ],
  palette: [
    "M12 3a9 9 0 1 0 0 18h1.5a2.5 2.5 0 0 0 0-5H12a2 2 0 0 1 0-4h4a5 5 0 0 0 5-5 4 4 0 0 0-9-4Z",
  ],
  leaf: [
    "M5 20c1.5-8 6-13 15-15-1 9-6 14-14 15H5Z",
    "M5 20 13 12",
  ],
  mountain: [
    "M3 19 9.5 7l4.5 7 2.5-3.5L21 19H3Z",
  ],
  cpu: [
    "M7 7h10v10H7V7Z",
    "M10 10h4v4h-4v-4Z",
    "M9 3v4M15 3v4M9 17v4M15 17v4M3 9h4M3 15h4M17 9h4M17 15h4",
  ],
};

/**
 * Distinct domain badge emblems for all 17 core domains (plus legacy aliases).
 */
export const DOMAIN_ICON_PATHS = {
  "career-adult-logistics": ICON_NAME_PATHS.briefcase,
  "career-tech-logistics": ICON_NAME_PATHS.briefcase,
  "civics-law-community": ICON_NAME_PATHS.landmark,
  "communication-agency": [
    "M4 5.5A2.5 2.5 0 0 1 6.5 3H12v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z",
    "M20 5.5A2.5 2.5 0 0 0 17.5 3H12v17h5.5A2.5 2.5 0 0 1 20 22V5.5Z",
    "M7 8h2.5M14.5 8H17",
  ],
  "cooking-nutrition": ICON_NAME_PATHS.flame,
  "digital-life-tech": ICON_NAME_PATHS.cpu,
  "everyday-craft-home": ICON_NAME_PATHS.home,
  "everyday-math-money": ICON_NAME_PATHS.calculator,
  "first-aid-health": ICON_NAME_PATHS["heart-pulse"],
  "first-aid-response": ICON_NAME_PATHS["heart-pulse"],
  "home-maintenance-trades": ICON_NAME_PATHS.wrench,
  "movement-body-health": ICON_NAME_PATHS.activity,
  "outdoors-wilderness": [
    "M3 19 9 8l4 6.5 2.8-3.8L21 19H3Z",
    "M17.5 6.5a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6Z",
  ],
  "personal-finance": ICON_NAME_PATHS.wallet,
  "relationships-social": ICON_NAME_PATHS.users,
  "rhetoric-philosophy": ICON_NAME_PATHS.scale,
  "safety-readiness": ICON_NAME_PATHS.shield,
  "science-world": ICON_NAME_PATHS.atom,
  "self-leadership-habits": ICON_NAME_PATHS.compass,
};

/**
 * 151 visually unique minimalist SVG emblems — one for every core skill.
 * Designed in a crisp 24x24 single-stroke National Park / Field Atlas grammar.
 */
export const SKILL_ICON_PATHS = {
  // === 1. Career & Adult Logistics (7) + Digital Life & Tech (6) ===
  "career-adult-logistics.workplace-professionalism": [
    "M12 4a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z",
    "M6 20v-2a6 6 0 0 1 12 0v2",
    "M12 12v4.5M10.5 14l1.5 2.5 1.5-2.5",
  ],
  "career-adult-logistics.resumes-interviews": [
    "M6 3h9l4 4v14H6V3Z",
    "M10 10a1.6 1.6 0 1 0 0-3.2 1.6 1.6 0 0 0 0 3.2Z",
    "M8.5 14h7M8.5 17h5",
  ],
  "career-adult-logistics.project-planning": [
    "M4 6h16M4 12h16M4 18h16",
    "M6 4.5h5v3H6v-3ZM10 10.5h7v3h-7v-3ZM13 16.5h6v3h-6v-3Z",
  ],
  "career-adult-logistics.driving-dmv-readiness": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M12 12a2 2 0 1 0 0-.01",
    "M4.5 11h5.5M14 11h5.5M12 14v6",
  ],
  "career-adult-logistics.trip-travel-planning": [
    "M6 8h12a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 18 20H6a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 6 8Z",
    "M9 8V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V8M9 12v5M15 12v5",
  ],
  "career-adult-logistics.adult-paperwork": [
    "M4 9l8-4 8 4v9l-8 3-8-3V9Z",
    "M12 5v16M4 9l8 3 8-3",
  ],
  "career-adult-logistics.lifelong-learning": [
    "M4 18V7l8-3 8 3v11",
    "M12 4v16M7 10.5l2.5-1M14.5 9.5l2.5 1M8 17c1.3-.8 2.6-1 4-1s2.7.2 4 1",
  ],
  "digital-life-tech.online-scam-privacy-defense": [
    "M7 11V8a5 5 0 0 1 10 0v3",
    "M5 11h14v9H5v-9Z",
    "M12 14.5v2.5",
  ],
  "digital-life-tech.digital-file-hygiene": [
    "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z",
    "M9 13.5 11.2 15.5 15.5 11",
  ],
  "digital-life-tech.digital-balance": [
    "M6 4h12M6 20h12",
    "M8 4v3.5l4 4.5 4-4.5V4",
    "M8 20v-3.5l4-4.5 4 4.5V20",
  ],
  "digital-life-tech.tech-troubleshooting": [
    "M4 6h16v10H4V6Z",
    "M9 20h6M12 16v4",
    "M10 10.5 12 8.5l2 2M12 8.5V13",
  ],
  "digital-life-tech.spreadsheets-productivity": [
    "M4 5h16v14H4V5Z",
    "M4 10h16M4 14.5h16M10 5v14M15.5 5v14",
  ],
  "digital-life-tech.digital-citizenship-ai-literacy": [
    "M12 3l1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8L12 3Z",
    "M5 17.5h14M8 20.5h8",
  ],

  // Legacy aliases for Career, Tech & Life Logistics
  "career-tech-logistics.digital-file-hygiene": [
    "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z",
    "M9 13.5 11.2 15.5 15.5 11",
  ],
  "career-tech-logistics.cybersecurity-privacy": [
    "M7 11V8a5 5 0 0 1 10 0v3",
    "M5 11h14v9H5v-9Z",
    "M12 14.5v2.5",
  ],
  "career-tech-logistics.workplace-professionalism": [
    "M12 4a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5Z",
    "M6 20v-2a6 6 0 0 1 12 0v2",
    "M12 12v4.5M10.5 14l1.5 2.5 1.5-2.5",
  ],
  "career-tech-logistics.spreadsheets-productivity": [
    "M4 5h16v14H4V5Z",
    "M4 10h16M4 14.5h16M10 5v14M15.5 5v14",
  ],
  "career-tech-logistics.tech-troubleshooting": [
    "M4 6h16v10H4V6Z",
    "M9 20h6M12 16v4",
    "M10 10.5 12 8.5l2 2M12 8.5V13",
  ],
  "career-tech-logistics.resumes-interviews": [
    "M6 3h9l4 4v14H6V3Z",
    "M10 10a1.6 1.6 0 1 0 0-3.2 1.6 1.6 0 0 0 0 3.2Z",
    "M8.5 14h7M8.5 17h5",
  ],
  "career-tech-logistics.driving-travel-logistics": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M12 12a2 2 0 1 0 0-.01",
    "M4.5 11h5.5M14 11h5.5M12 14v6",
  ],
  "career-tech-logistics.project-planning": [
    "M4 6h16M4 12h16M4 18h16",
    "M6 4.5h5v3H6v-3ZM10 10.5h7v3h-7v-3ZM13 16.5h6v3h-6v-3Z",
  ],
  "career-tech-logistics.adult-paperwork": [
    "M4 9l8-4 8 4v9l-8 3-8-3V9Z",
    "M12 5v16M4 9l8 3 8-3",
  ],
  "career-tech-logistics.lifelong-learning": [
    "M4 18V7l8-3 8 3v11",
    "M12 4v16M7 10.5l2.5-1M14.5 9.5l2.5 1M8 17c1.3-.8 2.6-1 4-1s2.7.2 4 1",
  ],

  // === 2. Civics, Law & Community (11) ===
  "civics-law-community.government-voting": [
    "M5 11h14v9H5v-9Z",
    "M8 11V5h8v6",
    "M10 7.5 11.5 9 14.5 6",
  ],
  "civics-law-community.constitutional-rights": [
    "M7 4h11a2 2 0 0 1 0 4H7a2 2 0 0 0 0 4v8h10a2 2 0 0 0 2-2v-6",
    "M10 12h5M10 15.5h4",
  ],
  "civics-law-community.community-service": [
    "M5 13c0-3 2.5-5 7-5s7 2 7 5",
    "M8 13v5M16 13v5M4 18h16",
    "M12 4v4M10 6h4",
  ],
  "civics-law-community.local-government": [
    "M4 20h16M6 20V9l6-4 6 4v11",
    "M10 20v-5h4v5M10 11h4",
  ],
  "civics-law-community.contracts-rights": [
    "M5 4h11l3 3v13H5V4Z",
    "M8 9h7M8 12.5h5",
    "M8 17c1.5-1.5 2.5 1 4 0s2-1.5 3.5 0",
  ],
  "civics-law-community.taxes-public-services": [
    "M3 10h18M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 18h18",
    "M4 10 12 4l8 6",
    "M12 6.8v1.6",
  ],
  "civics-law-community.media-policy-analysis": [
    "M4 5h12v14H4V5Z",
    "M16 9h4v8a2 2 0 0 1-2 2h-2",
    "M7 9h6M7 12.5h6M7 16h4",
  ],
  "civics-law-community.community-leadership": [
    "M12 5v14M12 5l6 2.5-6 2.5",
    "M6 19h12M8.5 15.5 12 12l3.5 3.5",
  ],
  "civics-law-community.jury-legal-process": [
    "M14 5 19 10l-3 3-5-5 3-3Z",
    "M12.5 9.5 6 16",
    "M4 19h10",
  ],
  "civics-law-community.public-advocacy": [
    "M4 10v4h3l8 4V6l-8 4H4Z",
    "M18 9.5a3.5 3.5 0 0 1 0 5M7 14l1 5",
  ],
  "civics-law-community.mentoring-youth": [
    "M8 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M4 19v-2.5A4 4 0 0 1 12 16.5V19",
    "M16.5 11a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z",
    "M14 19v-1.5a2.8 2.8 0 0 1 5.5 0V19",
  ],

  // === 3. Communication & Boundaries (11) ===
  "communication-agency.active-listening": [
    "M7 11a5 5 0 0 1 10 0c0 2.8-2 4-2.5 5.5-.5 1.5-1.5 2.5-3 2.5a2.5 2.5 0 0 1-2.5-2.5",
    "M10 11a2 2 0 0 1 4 0c0 1.2-1 1.8-1.5 2.8",
  ],
  "communication-agency.personal-boundaries": [
    "M12 3 5 6v5.5c0 4.5 3 8.2 7 9.5 4-1.3 7-5 7-9.5V6l-7-3Z",
    "M9 12h6M12 9v6",
  ],
  "communication-agency.clear-explaining": [
    "M4 6h16v9H9l-4 3v-3H4V6Z",
    "M8 10h8M8 13h5",
  ],
  "communication-agency.i-messages-win-win": [
    "M4 7h9v6H7l-3 2V7Z",
    "M11 11h9v6h-3l3 2v-2h-9v-6Z",
  ],
  "communication-agency.reading-guides-meaning": [
    "M4 5.5A2.5 2.5 0 0 1 6.5 3H12v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z",
    "M20 5.5A2.5 2.5 0 0 0 17.5 3H12v17h5.5A2.5 2.5 0 0 1 20 22V5.5Z",
    "M15 3v6l1.5-1.2L18 9V3",
  ],
  "communication-agency.clear-writing": [
    "M16.5 4.5 19.5 7.5 9 18H6v-3L16.5 4.5Z",
    "M14 7l3 3M5 20h14",
  ],
  "communication-agency.everyday-correspondence": [
    "M4 6h16v12H4V6Z",
    "M4 7l8 6 8-6",
  ],
  "communication-agency.note-taking-summary": [
    "M7 4h10v16H7V4Z",
    "M10 8h5M10 12h5M10 16h3M5 7h2M5 12h2M5 17h2",
  ],
  "communication-agency.fact-checking-basics": [
    "M6 3h9l4 4v14H6V3Z",
    "M9.5 13 11.5 15 15.5 10.5",
  ],
  "communication-agency.forms-manuals": [
    "M6 4h12v16H6V4Z",
    "M9 8.5h1.5v1.5H9V8.5ZM13 9.2h3M9 13h1.5v1.5H9V13ZM13 13.7h3M9 17h7",
  ],
  "communication-agency.storytelling-presentations": [
    "M5 5h14v9H5V5Z",
    "M12 14v5M8 19h8",
    "M9 11l2-2 2 1.5 2.5-2.5",
  ],

  // === 4. Cooking & Nutrition (11) ===
  "cooking-nutrition.food-safety": [
    "M12 4v10",
    "M12 18a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M15 6h3M15 9h2M15 12h3",
  ],
  "cooking-nutrition.knife-skills": [
    "M18 4 7 15l2.5 2.5L20 7V4h-2Z",
    "M7 15 4 18l2.5 2.5 3-3",
  ],
  "cooking-nutrition.nutrition-labels": [
    "M6 4h12v16H6V4Z",
    "M8.5 7.5h7M8.5 10.5h7M8.5 13.5h4M8.5 16.5h5.5",
  ],
  "cooking-nutrition.heat-methods": [
    "M4 13h13a1 1 0 0 1 1 1v1a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4v-2Z",
    "M18 14h3M8 9c0-1.5 1.5-2 1.5-3.5M12 9c0-1.5 1.5-2 1.5-3.5",
  ],
  "cooking-nutrition.breakfast-eggs-grains": [
    "M12 19c4 0 7-3 7-7s-3-7-7-7-7 3-7 7 3 7 7 7Z",
    "M12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
  ],
  "cooking-nutrition.meal-planning": [
    "M5 9h14l-1.5 10h-11L5 9Z",
    "M8.5 9 11 4.5M15.5 9 13 4.5M9 13v3M12 13v3M15 13v3",
  ],
  "cooking-nutrition.protein-cooking": [
    "M5 13c0-4 3.5-7 8-7 3.5 0 6 2 6 5 0 3.5-3 6-7 6-4 0-7-1.5-7-4Z",
    "M10 11.5a1.8 1.8 0 1 0 0 .01M14.5 10l-1 4",
  ],
  "cooking-nutrition.soups-sauces-veggies": [
    "M5 11h14v5a5 5 0 0 1-5 5h-4a5 5 0 0 1-5-5v-5Z",
    "M3 11h18M9 7.5c0-1.2 1-2 1-3M14 7.5c0-1.2 1-2 1-3",
  ],
  "cooking-nutrition.baking-bread": [
    "M4 16c0-4.5 3.5-8 8-8s8 3.5 8 8v2H4v-2Z",
    "M9 10.5l1.5 3M13 10.5l1.5 3",
  ],
  "cooking-nutrition.improvising-pantry": [
    "M8 5h8v2H8V5Z",
    "M7 7h10l1 11a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L7 7Z",
    "M9.5 12h5M9.5 15h3",
  ],
  "cooking-nutrition.camp-group-cooking": [
    "M5 19 12 5l7 14",
    "M8 14h8v3a3 3 0 0 1-3 3h-2a3 3 0 0 1-3-3v-3Z",
    "M12 10v4",
  ],

  // === 5. Everyday Craft, Tools & Home (8) ===
  "everyday-craft-home.essential-knots": [
    "M8.5 8.5a3.2 3.2 0 1 1 5 2.6l-3 1.8a3.2 3.2 0 1 0 5 2.6",
    "M6 5l2.5 3.5M15.5 15.5 18 19",
  ],
  "everyday-craft-home.basic-hand-tools": [
    "M14 4h4l2 2-3 3-3-3V4Z",
    "M14 7l-9 9 2.5 2.5 9-9",
  ],
  "everyday-craft-home.hand-sewing-mending": [
    "M18.5 5.5 6 18",
    "M16.5 7.5a1.5 1.5 0 1 0 2-2",
    "M5.5 12c0-2.5 3-3.5 5-1.5s4 1 6.5-1",
  ],
  "everyday-craft-home.laundry-care": [
    "M5 6 9 4l3 2 3-2 4 2 2 4-3 1.5V20H6v-8.5L3 10l2-4Z",
  ],
  "everyday-craft-home.surface-cleaning-sanitation": [
    "M12 4l1.5 4.5L18 10l-4.5 1.5L12 16l-1.5-4.5L6 10l4.5-1.5L12 4Z",
    "M17.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2Z",
  ],
  "everyday-craft-home.stain-garment-care": [
    "M12 4c3 4.2 5.5 7.2 5.5 10a5.5 5.5 0 1 1-11 0C6.5 11.2 9 8.2 12 4Z",
    "M9.5 14.5a2.5 2.5 0 0 0 2.5 2.5",
  ],
  "everyday-craft-home.packing-gear-care": [
    "M7 8h10a2 2 0 0 1 2 2v9H5v-9a2 2 0 0 1 2-2Z",
    "M9 8V6a3 3 0 0 1 6 0v2",
    "M9 13h6M12 13v3",
  ],
  "everyday-craft-home.simple-household-fixes": [
    "M12 4a2.5 2.5 0 0 0-2.5 2.5V12L6 15.5 8.5 18 12 14.5V19h2v-7.5a2.5 2.5 0 0 0-2-7.5Z",
    "M5 6h4M15 18h4",
  ],

  // === 6. Everyday Math & Money (8) ===
  "everyday-math-money.measurement-estimation": [
    "M4 15 15 4l5 5L9 20l-5-5Z",
    "M12 7l2 2M9.5 9.5l1.5 1.5M7 12l2 2",
  ],
  "everyday-math-money.everyday-money-smart": [
    "M12 7c3.5 0 6-1 6-2.2S15.5 2.6 12 2.6 6 3.6 6 4.8 8.5 7 12 7Z",
    "M6 4.8v4.7c0 1.2 2.5 2.2 6 2.2s6-1 6-2.2V4.8",
    "M6 9.5v4.7c0 1.2 2.5 2.2 6 2.2s6-1 6-2.2V9.5",
    "M6 14.2v4.5c0 1.2 2.5 2.2 6 2.2s6-1 6-2.2v-4.5",
  ],
  "everyday-math-money.mental-math-shortcuts": [
    "M13 3 6 13h5l-1 8 8-11h-5l0-7Z",
  ],
  "everyday-math-money.fractions-ratios": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M12 4v8l6.9 4",
  ],
  "everyday-math-money.unit-rates-comparison": [
    "M4 9l6-5h8v8l-8 8-6-6V9Z",
    "M14.5 7.5a1 1 0 1 0 0 .01",
  ],
  "everyday-math-money.reading-charts-data": [
    "M4 19h16",
    "M6 19v-6h3v6M11 19v-10h3v10M16 19v-14h3v14",
  ],
  "everyday-math-money.geometry-spatial": [
    "M5 19V5l14 14H5Z",
    "M8.5 15.5v-4l4 4h-4Z",
  ],
  "everyday-math-money.logical-problem-solving": [
    "M4 7h6v5H4V7ZM14 4h6v5h-6V4ZM14 15h6v5h-6v-5Z",
    "M10 9.5h2v-3h2M10 9.5h2v8h2",
  ],

  // === 7. First Aid & Emergency Response (8) + Movement & Body Health (6) ===
  "first-aid-response.scene-assessment": [
    "M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z",
    "M12 14.8a2.8 2.8 0 1 0 0-5.6 2.8 2.8 0 0 0 0 5.6Z",
  ],
  "first-aid-response.wound-care": [
    "M6 14 14 6a3.5 3.5 0 0 1 5 5l-8 8a3.5 3.5 0 0 1-5-5Z",
    "M10 10l4 4M11.5 12.5h.01M12.5 11.5h.01",
  ],
  "first-aid-response.choking-airway-response": [
    "M12 4v8",
    "M8.5 12c-2.5 0-4.5 2-4.5 4.5S6 20 8.5 20c1.8 0 3.5-1.2 3.5-3.2",
    "M15.5 12c2.5 0 4.5 2 4.5 4.5S18 20 15.5 20c-1.8 0-3.5-1.2-3.5-3.2",
    "M9.5 7 12 4.5 14.5 7",
  ],
  "first-aid-response.cpr-aed-basics": [
    "M12 20s-7-4.5-8.5-9A4.8 4.8 0 0 1 12 6.8 4.8 4.8 0 0 1 20.5 11c-1.5 4.5-8.5 9-8.5 9Z",
    "M12.5 9 10 12.5h3L11.5 16",
  ],
  "first-aid-response.sprains-splinting": [
    "M6 19 18 7",
    "M8 14l2 2M11 11l2 2M14 8l2 2",
    "M5 16l3 3M16 5l3 3",
  ],
  "first-aid-response.environmental-emergencies": [
    "M12 3v18M4.5 7.5l15 9M19.5 7.5l-15 9",
    "M9.5 4.5 12 7l2.5-2.5M9.5 19.5 12 17l2.5 2.5",
  ],
  "first-aid-response.medical-emergencies": [
    "M4 9h16v10H4V9Z",
    "M9 9V6h6v3",
    "M12 11.5v5M9.5 14h5",
  ],
  "first-aid-response.wilderness-first-aid": [
    "M3 19 9 9l4 6 2.5-3.5L21 19H3Z",
    "M12 4v4M10 6h4",
  ],
  "movement-body-health.fitness-fundamentals": [
    "M4 10v4M7 7v10M17 7v10M20 10v4M7 12h10",
  ],
  "movement-body-health.sleep-recovery": [
    "M18 14.5A7 7 0 0 1 9.5 6a7 7 0 1 0 8.5 8.5Z",
    "M16 5l.8 1.8 1.8.8-1.8.8L16 10l-.8-1.6-1.8-.8 1.8-.8L16 5Z",
  ],
  "movement-body-health.personal-hygiene-self-care": [
    "M12 3.5c2.8 3.6 5.2 6.8 5.2 9.7a5.2 5.2 0 1 1-10.4 0c0-2.9 2.4-6.1 5.2-9.7Z",
    "M9.8 14a2.2 2.2 0 0 0 2.2 2.2",
  ],
  "movement-body-health.water-pool-safety": [
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
    "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z",
    "M5.6 5.6 9.2 9.2M14.8 14.8l3.6 3.6M18.4 5.6l-3.6 3.6M9.2 14.8l-3.6 3.6",
  ],
  "movement-body-health.medical-navigation-otc": [
    "M7 4h10v3H7V4Z",
    "M6 7h12v12a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V7Z",
    "M12 11v6M9 14h6",
  ],
  "movement-body-health.personal-training-plan": [
    "M12 20a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z",
    "M12 9v4l2.5 1.5M9.5 3h5M17.5 6.5l1.5-1.5",
  ],

  // Legacy aliases for First Aid & Personal Health
  "first-aid-health.scene-assessment": [
    "M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z",
    "M12 14.8a2.8 2.8 0 1 0 0-5.6 2.8 2.8 0 0 0 0 5.6Z",
  ],
  "first-aid-health.wound-care": [
    "M6 14 14 6a3.5 3.5 0 0 1 5 5l-8 8a3.5 3.5 0 0 1-5-5Z",
    "M10 10l4 4M11.5 12.5h.01M12.5 11.5h.01",
  ],
  "first-aid-health.fitness-fundamentals": [
    "M4 10v4M7 7v10M17 7v10M20 10v4M7 12h10",
  ],
  "first-aid-health.cpr-choking": [
    "M12 20s-7-4.5-8.5-9A4.8 4.8 0 0 1 12 6.8 4.8 4.8 0 0 1 20.5 11c-1.5 4.5-8.5 9-8.5 9Z",
    "M12 9.5v5M9.5 12h5",
  ],
  "first-aid-health.sprains-splinting": [
    "M6 19 18 7",
    "M8 14l2 2M11 11l2 2M14 8l2 2",
    "M5 16l3 3M16 5l3 3",
  ],
  "first-aid-health.environmental-emergencies": [
    "M12 3v18M4.5 7.5l15 9M19.5 7.5l-15 9",
    "M9.5 4.5 12 7l2.5-2.5M9.5 19.5 12 17l2.5 2.5",
  ],
  "first-aid-health.sleep-recovery-hygiene": [
    "M18 14.5A7 7 0 0 1 9.5 6a7 7 0 1 0 8.5 8.5Z",
    "M16 5l.8 1.8 1.8.8-1.8.8L16 10l-.8-1.6-1.8-.8 1.8-.8L16 5Z",
  ],
  "first-aid-health.medical-emergencies": [
    "M4 9h16v10H4V9Z",
    "M9 9V6h6v3",
    "M12 11.5v5M9.5 14h5",
  ],
  "first-aid-health.personal-training-plan": [
    "M12 20a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z",
    "M12 9v4l2.5 1.5M9.5 3h5M17.5 6.5l1.5-1.5",
  ],
  "first-aid-health.wilderness-first-aid": [
    "M3 19 9 9l4 6 2.5-3.5L21 19H3Z",
    "M12 4v4M10 6h4",
  ],

  // === 8. Home Maintenance & Trades (10) ===
  "home-maintenance-trades.hand-power-tools": [
    "M5 7h10v6H5V7Z",
    "M15 9h5v2h-5",
    "M7 13l-1 6h4l1-6",
  ],
  "home-maintenance-trades.fasteners-wall-mounting": [
    "M9 5h6v3H9V5Z",
    "M10.5 8v9l1.5 3 1.5-3V8",
    "M9.5 11l5-1M9.5 14l5-1",
  ],
  "home-maintenance-trades.sewing-gear-repair": [
    "M6 6h12v12H6V6Z",
    "M9 9h6v6H9V9Z",
    "M6 12h3M15 12h3M12 6v3M12 15v3",
  ],
  "home-maintenance-trades.plumbing-electrical-safety": [
    "M6 5v10a4 4 0 0 0 4 4h8",
    "M14 15v8M11 19h6M4 8h4",
  ],
  "home-maintenance-trades.woodworking-joinery": [
    "M4 17 17 4l3 3L7 20H4v-3Z",
    "M10 17l1-2 2 1 1-2 2 1",
  ],
  "home-maintenance-trades.surface-repair-painting": [
    "M5 5h12v4H5V5Z",
    "M17 7h2v4l-7 2v6",
  ],
  "home-maintenance-trades.bicycle-small-machines": [
    "M6.5 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z",
    "M17.5 16.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z",
    "M6.5 13 11 8h4.5l2 5M11 8l2 5h4.5",
  ],
  "home-maintenance-trades.vehicle-basics": [
    "M4 13l2-5h12l2 5v4H4v-4Z",
    "M7.5 17a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6Z",
    "M16.5 17a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6Z",
    "M6 13h12",
  ],
  "home-maintenance-trades.hvac-seasonal-upkeep": [
    "M12 12a2 2 0 1 0 0-.01",
    "M12 10C10.5 6 13.5 4 15.5 6s-.5 4.5-2 4.5",
    "M14 12c4-1.5 6 1.5 4 3.5s-4.5-.5-4.5-2",
    "M12 14c1.5 4-1.5 6-3.5 4s.5-4.5 2-4.5",
    "M10 12c-4 1.5-6-1.5-4-3.5s4.5.5 4.5 2",
  ],
  "home-maintenance-trades.troubleshooting-diagnostics": [
    "M12 15.5a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z",
    "M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1",
  ],

  // === 9. Outdoors & Wilderness (11) ===
  "outdoors-wilderness.leave-no-trace": [
    "M9 12.5c0-3 1.4-5.5 3-5.5s3 2.5 3 5.5c0 2-1.2 3-3 3s-3-1-3-3Z",
    "M10 17.5a2 2 0 0 0 4 0",
    "M7.5 7.5h.01M10 5.5h.01M14 5.5h.01M16.5 7.5h.01",
  ],
  "outdoors-wilderness.outdoor-clothing-gear": [
    "M7 4h10l2 5v10H5V9l2-5Z",
    "M9 9v6M15 9v6M5 13h14",
  ],
  "outdoors-wilderness.scout-knots-lashings": [
    "M5 5l14 14M19 5 5 19",
    "M8.5 12a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0",
  ],
  "outdoors-wilderness.map-compass": [
    "M3 6.5 9 4l6 2.5L21 4v13.5L15 20l-6-2.5L3 20V6.5Z",
    "M9 4v13.5M15 6.5V20",
  ],
  "outdoors-wilderness.fire-craft": [
    "M12 4c2 2.5 4 4.5 4 7a4 4 0 1 1-8 0c0-1.5.7-3 2-4.2 0 1.2.8 2 1.2 2-.4-1.5 0-3.3.8-4.8Z",
    "M5 19l14-4M5 15l14 4",
  ],
  "outdoors-wilderness.shelter-campcraft": [
    "M3 19 12 5l9 14H3Z",
    "M12 19v-6.5l3 6.5",
  ],
  "outdoors-wilderness.water-purification": [
    "M12 3c2.8 3.8 5 6.8 5 9.5a5 5 0 1 1-10 0C7 9.8 9.2 6.8 12 3Z",
    "M4 19c2-1.2 4-1.2 6 0s4 1.2 6 0 2.5-.8 4 0",
  ],
  "outdoors-wilderness.weather-hazards": [
    "M6.5 15a4 4 0 0 1 .5-8 5 5 0 0 1 9.6-1A3.5 3.5 0 0 1 17.5 13H6.5Z",
    "M13 13l-2 4h3l-2 4",
  ],
  "outdoors-wilderness.trail-hiking-planning": [
    "M6 19c1-4 4-4 6-7s4-4 6-7",
    "M5 6h4v4H5V6Z",
    "M15 15l4 4M19 15l-4 4",
  ],
  "outdoors-wilderness.naturalist-tracking": [
    "M12 4 7 11h3l-4 6h12l-4-6h3L12 4Z",
    "M12 17v3",
  ],
  "outdoors-wilderness.backpacking-expedition": [
    "M4 19 10 9l3.5 5 2.5-3.5L20 19H4Z",
    "M10 9V4l4 1.8L10 7.5",
  ],

  // === 10. Personal Finance (11) ===
  "personal-finance.budgeting": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M12 12V4M12 12l7 3M12 12l-5 6",
  ],
  "personal-finance.banking-credit": [
    "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z",
    "M3 10h18M7 15h4",
  ],
  "personal-finance.fraud-consumer-defense": [
    "M12 3 5 6v5.5c0 4.5 3 8.2 7 9.5 4-1.3 7-5 7-9.5V6l-7-3Z",
    "M9 12.2 11 14.2 15.5 9.8",
  ],
  "personal-finance.debt-management": [
    "M9 14l6-6",
    "M7 9a2.5 2.5 0 0 1 0-3.5l1.5-1.5a2.5 2.5 0 0 1 3.5 3.5",
    "M17 15a2.5 2.5 0 0 1 0 3.5l-1.5 1.5a2.5 2.5 0 0 1-3.5-3.5",
    "M5 19l14-14",
  ],
  "personal-finance.taxes-basics": [
    "M6 3h12v18l-3-2-3 2-3-2-3 2V3Z",
    "M9 8h6M9 12h6M9 15.5h3",
  ],
  "personal-finance.insurance-risk": [
    "M4 13a8 8 0 0 1 16 0H4Z",
    "M12 5V3M12 13v5a2 2 0 0 1-4 0",
  ],
  "personal-finance.income-benefits": [
    "M4 7h16v10H4V7Z",
    "M12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M7 12h.01M17 12h.01",
  ],
  "personal-finance.investing-compound": [
    "M4 19h16",
    "M5 17c4 0 8-2.5 13-11",
    "M14 6h4v4",
  ],
  "personal-finance.major-purchases": [
    "M7.5 15a4 4 0 1 1 3.7-2.5L20 12.5v3h-2.5v2H15v-2h-3.8A4 4 0 0 1 7.5 15Z",
    "M7.5 12h.01",
  ],
  "personal-finance.retirement-planning": [
    "M3 16h18M6 16a6 6 0 0 1 12 0",
    "M12 4v3M6.3 6.3l2.1 2.1M17.7 6.3l-2.1 2.1M4 19h16",
  ],
  "personal-finance.values-aligned-giving": [
    "M12 13s-4.5-2.8-5.5-5.5A3 3 0 0 1 12 5.2a3 3 0 0 1 5.5 2.3C16.5 10.2 12 13 12 13Z",
    "M4 16h5l3 2h5a2 2 0 0 1 0 3H9l-5-2v-3Z",
  ],

  // === 11. Relationships & Social Craft (11) ===
  "relationships-social.healthy-boundaries": [
    "M7 5v14M17 5v14",
    "M7 12h4M13 12h4M12 9v6",
  ],
  "relationships-social.hospitality-etiquette": [
    "M5 10h11v5a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4v-5Z",
    "M16 11h2a2 2 0 0 1 0 4h-2M8 6.5c0-1 .8-1.5.8-2.5M12 6.5c0-1 .8-1.5.8-2.5",
  ],
  "relationships-social.friendships-community": [
    "M8 10a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M16 10a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M4 19a4 4 0 0 1 8 0M12 19a4 4 0 0 1 8 0",
  ],
  "relationships-social.teamwork-feedback": [
    "M7 8a5 5 0 0 1 9-1",
    "M16 4v3h-3",
    "M17 16a5 5 0 0 1-9 1",
    "M8 20v-3h3",
  ],
  "relationships-social.cross-cultural-respect": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M4 12h16M12 4c2.5 2.5 3.5 5 3.5 8s-1 5.5-3.5 8c-2.5-2.5-3.5-5-3.5-8s1-5.5 3.5-8Z",
  ],
  "relationships-social.empathy-crisis-support": [
    "M12 19s-6.5-4-8-8a4.5 4.5 0 0 1 8-2.5A4.5 4.5 0 0 1 20 11c-1.5 4-8 8-8 8Z",
    "M9 12c1.5 1.5 4.5 1.5 6 0",
  ],
  "relationships-social.difficult-conversations": [
    "M4 16c2-5 6-7 8-7s6 2 8 7",
    "M4 16h16M8 16v-4.5M16 16v-4.5M12 16v-7",
  ],
  "relationships-social.family-partnership": [
    "M4 11 12 5l8 6v8H4v-8Z",
    "M12 16.5s-3-1.8-3.6-3.6a2 2 0 0 1 3.6-1.2 2 2 0 0 1 3.6 1.2c-.6 1.8-3.6 3.6-3.6 3.6Z",
  ],
  "relationships-social.conflict-resolution": [
    "M12 4 7 12h4l-1 8 7-10h-4l-1-6Z",
    "M4 12h3M17 12h3",
  ],
  "relationships-social.negotiation-compromise": [
    "M3 12 7 8l4 3 4-3 6 4-4 5-5-2-4 2-5-5Z",
    "M9 13l3 2 3-2",
  ],
  "relationships-social.mentoring-youth": [
    "M8 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
    "M4 19v-2.5A4 4 0 0 1 12 16.5V19",
    "M16.5 11a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z",
    "M14 19v-1.5a2.8 2.8 0 0 1 5.5 0V19",
  ],
  "relationships-social.caregiving-intergenerational": [
    "M12 19V9",
    "M12 12c-3.5 0-6-2-6-5 3 0 5.5 1.8 6 5Z",
    "M12 10c3.5 0 6-2 6-5-3 0-5.5 1.8-6 5Z",
    "M7 19h10",
  ],

  // === 12. Rhetoric, Logic & Philosophy (10) ===
  "rhetoric-philosophy.argument-structure": [
    "M12 4 4 19h16L12 4Z",
    "M7 14h10M9.5 9.5h5",
  ],
  "rhetoric-philosophy.logical-fallacies": [
    "M5 5h14v14H5V5Z",
    "M12 5l-2 4 3 3-2 7",
    "M12 12l4-2",
  ],
  "rhetoric-philosophy.cognitive-biases": [
    "M12 4 4 19h16L12 4Z",
    "M12 9.5v4M12 16h.01",
  ],
  "rhetoric-philosophy.media-evaluation": [
    "M10.5 16a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11Z",
    "M14.5 14.5 19.5 19.5",
    "M8.5 10.5h4",
  ],
  "rhetoric-philosophy.socratic-questioning": [
    "M9 8.5a3.2 3.2 0 1 1 5.2 2.5c-1 .8-2.2 1.4-2.2 3",
    "M12 17.5h.01",
    "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Z",
  ],
  "rhetoric-philosophy.steelmanning-discourse": [
    "M5 10h14v4H5v-4Z",
    "M8 14v5h8v-5M3 10l2-2h14l2 2",
  ],
  "rhetoric-philosophy.ethics-reasoning": [
    "M12 3v18M5 20h14M5 8h14",
    "M5 8 3 13h4L5 8ZM19 8l-2 5h4l-2-5Z",
    "M12 6a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Z",
  ],
  "rhetoric-philosophy.persuasive-speaking": [
    "M6 10h12l-1.5 9h-9L6 10Z",
    "M12 10V6M9.5 6h5M5 19h14",
  ],
  "rhetoric-philosophy.philosophical-texts": [
    "M5 19h14M6 19v-2h12v2M8 17V7M12 17V7M16 17V7M6 7h12M5 5h14",
  ],
  "rhetoric-philosophy.decision-uncertainty": [
    "M12 19v-7",
    "M12 12 6 6M12 12l6-6",
    "M6 10V6h4M14 6h4v4",
  ],

  // === 13. Safety & Readiness (9) ===
  "safety-readiness.kitchen-safety": [
    "M8 4h8l4 4v8l-4 4H8l-4-4V8l4-4Z",
    "M12 8.5c1.2 1.6 2.5 2.8 2.5 4.4a2.5 2.5 0 1 1-5 0c0-1.6 1.3-2.8 2.5-4.4Z",
  ],
  "safety-readiness.emergency-call-readiness": [
    "M6.5 4h3l1.5 4-2 1.5a10 10 0 0 0 5.5 5.5L16 13l4 1.5v3a2 2 0 0 1-2 2C10 19.5 4.5 14 4.5 6a2 2 0 0 1 2-2Z",
    "M15 5a4 4 0 0 1 4 4",
  ],
  "safety-readiness.situational-awareness": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
    "M12 12l5.5-5.5",
  ],
  "safety-readiness.online-safety-basics": [
    "M12 3 5 6v5.5c0 4.5 3 8.2 7 9.5 4-1.3 7-5 7-9.5V6l-7-3Z",
    "M9.5 11.5h5v4h-5v-4ZM10.5 11.5V10a1.5 1.5 0 0 1 3 0v1.5",
  ],
  "safety-readiness.fire-electrical-hazards": [
    "M12 4 3.5 19h17L12 4Z",
    "M12.5 9.5 10 13.5h2.5l-1 3.5 3-4h-2.5l.5-3.5Z",
  ],
  "safety-readiness.bike-street-safety": [
    "M4 13a8 8 0 0 1 16 0v2H4v-2Z",
    "M9 15l1.5 4h3L15 15M8 10h8",
  ],
  "safety-readiness.home-security-basics": [
    "M6 4h12v16H6V4Z",
    "M12 12a1.2 1.2 0 1 0 0 .01",
    "M9 12h2M14.5 12h1.5",
  ],
  "safety-readiness.storm-outage-readiness": [
    "M8 6h8l-1.5 4h-5L8 6Z",
    "M9.5 10v10h5V10M12 13v2M6 4l1.5 1M18 4l-1.5 1M12 3v1.5",
  ],
  "safety-readiness.safe-lifting-ladders-ppe": [
    "M8 4v16M16 4v16M8 8h8M8 12h8M8 16h8",
  ],

  // === 14. Science & How the World Works (11) ===
  "science-world.scientific-method": [
    "M10 4h4v5l-3 5-2.5-1.5L10 9V4Z",
    "M7 19h10M12 14v5M14 9a4.5 4.5 0 0 1 2 8",
  ],
  "science-world.everyday-physics": [
    "M6 6v6a6 6 0 0 0 12 0V6",
    "M6 6h3v3H6V6ZM15 6h3v3h-3V6Z",
  ],
  "science-world.ecology-systems": [
    "M5 19c1.5-7.5 6-12.5 14-14-1 8.5-5.5 13-13 14H5Z",
    "M5 19l8-8M9 15v-3M12 12h3",
  ],
  "science-world.everyday-chemistry": [
    "M9 3h6M10 3v5.5L5.2 17.5A2 2 0 0 0 7 20.5h10a2 2 0 0 0 1.8-3L14 8.5V3",
    "M7.5 15h9",
  ],
  "science-world.human-biology": [
    "M7 4c0 4 10 4 10 8s-10 4-10 8",
    "M17 4c0 4-10 4-10 8s10 4 10 8",
    "M9 6h6M9 12h6M9 18h6",
  ],
  "science-world.microbiology-immunity": [
    "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10Z",
    "M12 4v3M12 17v3M4 12h3M17 12h3M6.5 6.5l2 2M15.5 15.5l2 2M17.5 6.5l-2 2M8.5 15.5l-2 2",
    "M10.5 11.5h.01M13.5 13h.01",
  ],
  "science-world.weather-climate": [
    "M5 9h10a2.5 2.5 0 1 0-2.5-2.5",
    "M3 13h14a2.5 2.5 0 1 1-2.5 2.5",
    "M5 17h7",
  ],
  "science-world.earth-space": [
    "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z",
    "M3.5 15.5c2 2 7 1 11-1.5s6.5-5.5 5-7.5-7-1-11 1.5-6.5 5.5-5 7.5Z",
  ],
  "science-world.energy-infrastructure": [
    "M9 19 12 4l3 15",
    "M6 10h12M7.5 14h9M5 19h14",
  ],
  "science-world.interpreting-studies": [
    "M3 18h18",
    "M4 17c3 0 5-11 8-11s5 11 8 11",
    "M12 6v12",
  ],
  "science-world.evaluating-claims": [
    "M10 15a5 5 0 1 0 0-10 5 5 0 0 0 0 10Z",
    "M14 14l5 5",
    "M8 10l1.5 1.5L12.5 8.5",
  ],

  // === 15. Self-Leadership & Habits (9) ===
  "self-leadership-habits.stress-reset-tools": [
    "M4 10c2.5-2 5.5-2 8 0s5.5 2 8 0",
    "M4 14.5c2.5-2 5.5-2 8 0s5.5 2 8 0",
    "M8 6.5c1.5-1 3-1 4.5 0s3 1 4.5 0",
  ],
  "self-leadership-habits.mini-mission-planning": [
    "M12 4c3 2.5 4.5 5.5 4.5 9l-2 2.5h-5L7.5 13C7.5 9.5 9 6.5 12 4Z",
    "M12 10.5a1.2 1.2 0 1 0 0 .01",
    "M7.5 13 5 15.5l2.5 1M16.5 13 19 15.5l-2.5 1M10.5 18.5 12 20.5l1.5-2",
  ],
  "self-leadership-habits.personal-routines": [
    "M12 4a8 8 0 1 1-7.5 10.5",
    "M4 11l.5 3.5L8 13",
    "M12 8v4l2.5 1.5",
  ],
  "self-leadership-habits.time-calendars": [
    "M4 6h16v14H4V6Z",
    "M8 3.5v4M16 3.5v4M4 10.5h16",
    "M9 14.5h2M13 14.5h2M9 17.5h2",
  ],
  "self-leadership-habits.focus-single-tasking": [
    "M12 19a7 7 0 1 0 0-14 7 7 0 0 0 0 14Z",
    "M12 3v3M12 18v3M3 12h3M18 12h3",
    "M12 12h.01",
  ],
  "self-leadership-habits.space-gear-setup": [
    "M4 5h6v6H4V5ZM14 5h6v6h-6V5ZM4 14h6v6H4v-6ZM14 14h6v6h-6v-6Z",
  ],
  "self-leadership-habits.goal-milestone-planning": [
    "M6 19V5",
    "M6 6h10l-2 3.5 2 3.5H6",
    "M4 19h5",
  ],
  "self-leadership-habits.owning-commitments-repair": [
    "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
    "M8.5 12.2 11 14.8 16 9.5",
  ],
  "self-leadership-habits.weekly-reflection": [
    "M5 4h11a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5V4Z",
    "M8.5 4v16M11.5 9h4M11.5 12.5h4M11.5 16h2.5",
  ],
};

/**
 * Registry of sanitized custom SVG icons loaded from installed packs (`packs/<id>/icons/*.svg`).
 * Populated via `setCustomIcons(data.custom_icons)` from `/api/state` and `/api/auth/bootstrap-status`.
 */
let CUSTOM_ICONS = {};

export function setCustomIcons(iconMap) {
  if (!iconMap || typeof iconMap !== "object") {
    CUSTOM_ICONS = {};
    return;
  }
  const next = {};
  for (const [rawKey, val] of Object.entries(iconMap)) {
    const k = String(rawKey || "").toLowerCase().trim();
    if (k && val && typeof val === "object" && Array.isArray(val.shapes) && val.shapes.length > 0) {
      next[k] = val;
    }
  }
  CUSTOM_ICONS = next;
}

function lookupCustomIcon(name) {
  if (!name) return null;
  const k = String(name).toLowerCase().trim();
  if (!k) return null;
  return CUSTOM_ICONS[k] || null;
}

/**
 * Resolves a domain.icon string (or keyword) to 24x24 SVG path strings or a custom pack icon.
 */
export function resolveIconNamePaths(iconName) {
  const key = String(iconName || "").toLowerCase().trim();
  const custom = lookupCustomIcon(key);
  if (custom) return custom;
  if (ICON_NAME_PATHS[key]) return ICON_NAME_PATHS[key];
  if (key.includes("cook") || key.includes("fire") || key.includes("food")) return ICON_NAME_PATHS.flame;
  if (key.includes("out") || key.includes("camp") || key.includes("tree") || key.includes("nav")) return ICON_NAME_PATHS.compass;
  if (key.includes("move") || key.includes("fit") || key.includes("body") || key.includes("pulse")) return ICON_NAME_PATHS["heart-pulse"];
  if (key.includes("aid") || key.includes("med") || key.includes("resp")) return ICON_NAME_PATHS.cross;
  if (key.includes("health") || key.includes("heart")) return ICON_NAME_PATHS.heart;
  if (key.includes("craft") || key.includes("house")) return ICON_NAME_PATHS.home;
  if (key.includes("tool") || key.includes("home") || key.includes("trade") || key.includes("fix")) return ICON_NAME_PATHS.wrench;
  if (key.includes("safe") || key.includes("ready")) return ICON_NAME_PATHS.shield;
  if (key.includes("lit") || key.includes("read") || key.includes("comm")) return ICON_NAME_PATHS.book;
  if (key.includes("num") || key.includes("math")) return ICON_NAME_PATHS.calculator;
  if (key.includes("lead") || key.includes("habit") || key.includes("goal")) return ICON_NAME_PATHS.target;
  if (key.includes("self") || key.includes("time")) return ICON_NAME_PATHS.clock;
  if (key.includes("fin") || key.includes("money")) return ICON_NAME_PATHS.wallet;
  if (key.includes("rhet") || key.includes("phil") || key.includes("think")) return ICON_NAME_PATHS.scale;
  if (key.includes("atom") || key.includes("sci")) return ICON_NAME_PATHS.atom;
  if (key.includes("civic") || key.includes("law")) return ICON_NAME_PATHS.landmark;
  if (key.includes("rel") || key.includes("soc")) return ICON_NAME_PATHS.users;
  if (key.includes("car") || key.includes("tech")) return ICON_NAME_PATHS.briefcase;
  if (key.includes("aqua") || key.includes("swim") || key.includes("water")) return ICON_NAME_PATHS.waves;
  if (key.includes("art") || key.includes("design") || key.includes("paint")) return ICON_NAME_PATHS.palette;
  if (key.includes("eco") || key.includes("garden") || key.includes("plant")) return ICON_NAME_PATHS.leaf;
  return ["M12 3l2.6 5.5 6 .9-4.3 4.2 1 6-5.3-2.8L6.7 19.6l1-6L3.4 9.4l6-.9L12 3Z"];
}

/**
 * Resolves a skill's unique emblem (custom pack SVG icon or 24x24 built-in path strings).
 * Order: explicit skill.badge_icon (custom -> built-in) -> auto-matched custom icon (skillId / slug)
 *        -> unique SKILL_ICON_PATHS[skillId] -> domain icon fallback.
 */
export function getSkillBadgePaths(skillId, badgeIcon = null, domainIcon = null) {
  if (badgeIcon) {
    const customExplicit = lookupCustomIcon(badgeIcon);
    if (customExplicit) return customExplicit;
    const k = String(badgeIcon).toLowerCase().trim();
    if (SKILL_ICON_PATHS[badgeIcon]) return SKILL_ICON_PATHS[badgeIcon];
    if (ICON_NAME_PATHS[k]) return ICON_NAME_PATHS[k];
  }
  if (skillId) {
    const customById = lookupCustomIcon(skillId);
    if (customById) return customById;
    const dotIdx = String(skillId).indexOf(".");
    if (dotIdx > 0) {
      const customBySlug = lookupCustomIcon(String(skillId).slice(dotIdx + 1));
      if (customBySlug) return customBySlug;
    }
    if (SKILL_ICON_PATHS[skillId]) {
      return SKILL_ICON_PATHS[skillId];
    }
  }
  return resolveIconNamePaths(domainIcon);
}

/**
 * Resolves a domain's emblem (custom pack SVG icon or 24x24 built-in path strings).
 * Order: explicit badge_icon -> auto-matched custom icon (domainId) -> custom domain.icon
 *        -> built-in DOMAIN_ICON_PATHS[domainId] -> icon-name fallback.
 */
export function getDomainBadgePaths(domainId, badgeIcon = null, domainIcon = null) {
  if (badgeIcon) {
    const customExplicit = lookupCustomIcon(badgeIcon);
    if (customExplicit) return customExplicit;
    const k = String(badgeIcon).toLowerCase().trim();
    if (ICON_NAME_PATHS[k]) return ICON_NAME_PATHS[k];
  }
  if (domainId) {
    const customById = lookupCustomIcon(domainId);
    if (customById) return customById;
  }
  if (domainIcon) {
    const customByName = lookupCustomIcon(domainIcon);
    if (customByName) return customByName;
  }
  if (domainId && DOMAIN_ICON_PATHS[domainId]) {
    return DOMAIN_ICON_PATHS[domainId];
  }
  return resolveIconNamePaths(domainIcon);
}

/**
 * Appends a centered emblem (built-in 24x24 path array OR sanitized custom pack icon)
 * inside an existing SVG <g> or <svg> container.
 */
export function appendBadgeGlyphToGroup(parentG, pathsOrIcon, opts = {}) {
  const {
    cx = 0,
    cy = 0,
    scale = 0.92,
    strokeWidth = 1.9,
    className = "lc-badge-glyph",
  } = opts;

  if (pathsOrIcon && !Array.isArray(pathsOrIcon) && Array.isArray(pathsOrIcon.shapes)) {
    const vb = Array.isArray(pathsOrIcon.viewBox) && pathsOrIcon.viewBox.length === 4
      ? pathsOrIcon.viewBox.map((n) => Number(n) || 0)
      : [0, 0, 24, 24];
    const [minX, minY, vw, vh] = vb;
    const safeW = vw > 0 ? vw : 24;
    const safeH = vh > 0 ? vh : 24;
    const maxDim = Math.max(safeW, safeH);
    const targetSize = 24 * scale;
    const fitScale = targetSize / maxDim;
    const tx = cx - (minX + safeW / 2) * fitScale;
    const ty = cy - (minY + safeH / 2) * fitScale;
    const isFilled = Boolean(pathsOrIcon.filled);
    const scaledStroke = (strokeWidth * maxDim) / 24;

    const g = svgEl("g", {
      class: className,
      transform: `translate(${tx.toFixed(2)} ${ty.toFixed(2)}) scale(${fitScale.toFixed(4)})`,
    });
    const ALLOWED_SVG_TAGS = new Set(["path", "circle", "rect", "line", "polyline", "polygon", "ellipse"]);
    const ALLOWED_SVG_ATTRS = new Set([
      "d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2",
      "width", "height", "points", "fill", "stroke", "stroke-width",
      "stroke-linecap", "stroke-linejoin", "fill-rule", "clip-rule", "opacity",
    ]);
    for (const shape of pathsOrIcon.shapes) {
      if (!shape || !shape.tag) continue;
      const tag = String(shape.tag).toLowerCase();
      if (!ALLOWED_SVG_TAGS.has(tag)) continue;
      const attrs = {
        fill: isFilled ? "currentColor" : "none",
        stroke: isFilled ? "none" : "currentColor",
      };
      if (!isFilled) {
        attrs["stroke-width"] = scaledStroke.toFixed(2);
        attrs["stroke-linecap"] = "round";
        attrs["stroke-linejoin"] = "round";
      }
      for (const [ak, av] of Object.entries(shape)) {
        const lk = String(ak).toLowerCase();
        if (lk !== "tag" && ALLOWED_SVG_ATTRS.has(lk) && av !== undefined && av !== null) {
          attrs[lk] = String(av);
        }
      }
      g.appendChild(svgEl(tag, attrs));
    }
    parentG.appendChild(g);
    return g;
  }

  const paths = Array.isArray(pathsOrIcon) ? pathsOrIcon : [];
  const g = svgEl("g", {
    class: className,
    transform: `translate(${(cx - 12 * scale).toFixed(2)} ${(cy - 12 * scale).toFixed(2)}) scale(${scale})`,
  });
  for (const d of paths) {
    g.appendChild(
      svgEl("path", {
        d,
        fill: "none",
        stroke: "currentColor",
        "stroke-width": strokeWidth,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
  }
  parentG.appendChild(g);
  return g;
}

/**
 * Builds a complete round National Park / Field Atlas SVG medallion for HTML views
 * (Home Character Progress rail, Login Digital Sash, Skill Detail header).
 *
 * @param {object} badge - { id, kind: "skill"|"domain", tier: "preview"|"solid"|"gold", name, domain_icon, badge_icon }
 * @param {object} opts  - { size?: number, compact?: boolean }
 */
export function createBadgeSvg(badge, opts = {}) {
  const kind = badge?.kind === "domain" ? "domain" : "skill";
  const tier =
    kind === "domain"
      ? "solid"
      : badge?.tier === "gold"
        ? "gold"
        : badge?.tier === "preview"
          ? "preview"
          : "solid";
  const size = Number(opts.size) || (kind === "domain" ? 42 : 38);
  const compact = Boolean(opts.compact);

  const paths =
    kind === "domain"
      ? getDomainBadgePaths(badge.id, badge.badge_icon, badge.domain_icon)
      : getSkillBadgePaths(badge.id, badge.badge_icon, badge.domain_icon);

  const svg = svgEl("svg", {
    class: `lc-badge-svg lc-badge-svg--${kind} lc-badge-svg--${tier}${compact ? " lc-badge-svg--compact" : ""}`,
    viewBox: "0 0 48 48",
    width: size,
    height: size,
    "aria-hidden": "true",
    focusable: "false",
  });

  if (kind === "domain") {
    // Domain Crest: compass-notched circular National Park seal (solid emerald only)
    svg.appendChild(svgEl("circle", { class: "lc-badge-disc", cx: 24, cy: 24, r: 21 }));
    svg.appendChild(svgEl("circle", { class: "lc-badge-outer-ring", cx: 24, cy: 24, r: 21 }));
    svg.appendChild(svgEl("circle", { class: "lc-badge-inner-ring", cx: 24, cy: 24, r: 17.2 }));

    // 8 crisp cardinal & intercardinal compass ticks between outer and inner ring
    for (let i = 0; i < 8; i++) {
      const ang = (i * Math.PI) / 4;
      const isCardinal = i % 2 === 0;
      const r1 = isCardinal ? 17.5 : 18.6;
      const r2 = 20.6;
      svg.appendChild(
        svgEl("line", {
          class: `lc-badge-tick${isCardinal ? " lc-badge-tick--cardinal" : ""}`,
          x1: (24 + Math.cos(ang) * r1).toFixed(2),
          y1: (24 + Math.sin(ang) * r1).toFixed(2),
          x2: (24 + Math.cos(ang) * r2).toFixed(2),
          y2: (24 + Math.sin(ang) * r2).toFixed(2),
        })
      );
    }

    appendBadgeGlyphToGroup(svg, paths, {
      cx: 24,
      cy: 24,
      scale: compact ? 0.96 : 0.94,
      strokeWidth: compact ? 2.05 : 1.9,
      className: "lc-badge-icon",
    });
  } else {
    // Skill Medallion: clean round National Park stamp
    svg.appendChild(svgEl("circle", { class: "lc-badge-disc", cx: 24, cy: 24, r: 20.5 }));
    svg.appendChild(svgEl("circle", { class: "lc-badge-outer-ring", cx: 24, cy: 24, r: 20.5 }));
    if (tier !== "preview") {
      svg.appendChild(svgEl("circle", { class: "lc-badge-inner-ring", cx: 24, cy: 24, r: 16.8 }));
    }
    if (tier === "gold") {
      // Subtle top-left metallic arc highlight
      svg.appendChild(
        svgEl("path", {
          class: "lc-badge-gold-sheen",
          d: "M 11.2 13.5 A 16.8 16.8 0 0 1 32.5 9.4",
        })
      );
    }
    appendBadgeGlyphToGroup(svg, paths, {
      cx: 24,
      cy: 24,
      scale: compact ? 1.0 : 0.96,
      strokeWidth: compact ? 2.1 : 1.9,
      className: "lc-badge-icon",
    });
  }

  return svg;
}

/**
 * Human-readable tier summary for tooltips and screen readers.
 */
export function formatBadgeTitle(badge) {
  if (!badge) return "";
  if (badge.kind === "domain") {
    return `${badge.name} · Domain complete (all skills 3.0+)`;
  }
  if (badge.tier === "gold") {
    return `${badge.name} · Advanced (4.0)`;
  }
  if (badge.tier === "preview") {
    return `${badge.name} · Foundations (2.0)`;
  }
  return `${badge.name} · Proficient (3.0)`;
}
