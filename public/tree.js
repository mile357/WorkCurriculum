/**
 * WorkCurriculum — Interactive Radial Skill Tree Visualization ("Frontier Horizon")
 * Contract: docs/CONTRACTS.md Section 9
 *
 * Exports:
 *   createSkillTree(containerEl, callbacks)
 *     callbacks: { onSelectSkill(skillId), onSelectDomain(domainId), onTakeQuiz(domainId), onToggleActive(skillId) }
 *     returns:   { update(state, opts), focusDomain(domainId), resetView(), destroy() }
 */

import {
  appendBadgeGlyphToGroup,
  getDomainBadgePaths,
  getSkillBadgePaths,
  resolveIconNamePaths,
} from "./badges.js?v=46";

const SVG_NS = "http://www.w3.org/2000/svg";
const VIEW_MODE_STORAGE_KEY = "lc_tree_view_mode";

const NODE_R = 22;
const HIT_R = 34;
const MEDALLION_W = 166;
const MEDALLION_H = 50;
const PORTAL_W = 192;
const PORTAL_H = 54;
const MIN_ZOOM = 0.14;
const MAX_ZOOM = 2.6;
const ZOOM_FAR_THRESHOLD = 0.36;
const DRAG_THRESHOLD_PX = 6;
const BLOOM_DURATION_MS = 1800;

let instanceCounter = 0;

const DEFAULT_RING_TITLES = {
  1: "RING 1",
  2: "RING 2",
  3: "RING 3",
};

const DEFAULT_RING_HORIZON_LABEL = "Outer Ring Domains Ahead";

function toTitleCaseIfAllCaps(text) {
  const s = String(text || "").trim();
  if (!s) return "";
  if (s === s.toUpperCase() && /[A-Z]/.test(s)) {
    return s
      .toLowerCase()
      .replace(/(^|[\s·:/–—-])([a-z])/g, (_, sep, ch) => `${sep}${ch.toUpperCase()}`);
  }
  return s;
}

function getRingOrbitTitle(state, ringNum) {
  const raw = state && state.ring_titles && state.ring_titles[String(ringNum)];
  const clean = String(raw || "").trim();
  return clean || DEFAULT_RING_TITLES[ringNum] || `RING ${ringNum}`;
}

function getRingDisplayTitle(state, ringNum) {
  const raw = state && state.ring_titles && state.ring_titles[String(ringNum)];
  const clean = String(raw || "").trim();
  if (!clean) return `Ring ${ringNum}`;
  return toTitleCaseIfAllCaps(clean);
}

function getRingPillName(state, ringNum) {
  const raw = state && state.ring_titles && state.ring_titles[String(ringNum)];
  const clean = String(raw || "").trim();
  if (!clean) return `Ring ${ringNum}`;
  const stripped = clean.replace(/^ring\s+\d+\s*[·:\-–—]\s*/i, "").trim();
  const base = toTitleCaseIfAllCaps(stripped || clean);
  if (base.length <= 16) return base;
  if (base.includes(" & ")) {
    const firstPart = base.split(" & ")[0].trim();
    if (firstPart) return firstPart;
  }
  const firstWord = base.split(/\s+/)[0];
  return firstWord && firstWord.length >= 3 ? firstWord : truncateText(base, 16);
}

function getRingHorizonLabel(state) {
  const raw = state && state.ring_horizon_label;
  const clean = String(raw || "").trim();
  return clean || DEFAULT_RING_HORIZON_LABEL;
}

function clamp(val, min, max) {
  return Math.max(min, Math.min(max, val));
}

function el(tag, attrs = {}, text = null) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  if (text !== null) node.textContent = String(text);
  return node;
}

function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  if (text !== null) node.textContent = String(text);
  return node;
}

function formatLevel(lvl) {
  const num = Number(lvl) || 0;
  return num.toFixed(1);
}

function isIndividualTrack(entity) {
  return Boolean(entity && (entity.is_individual || entity.pack_scope === "individual"));
}

function buildIndividualTrackGlyph(cx, cy) {
  const badgeG = svgEl("g", {
    class: "node-individual-glyph",
    transform: `translate(${cx} ${cy})`,
    "aria-label": "Individual track — private to this member",
  });
  badgeG.appendChild(svgEl("title", {}, "Individual track — private to this member"));
  badgeG.appendChild(svgEl("circle", { class: "node-individual-glyph-bg", cx: 0, cy: 0, r: 6.8 }));
  badgeG.appendChild(
    svgEl("path", {
      class: "node-individual-glyph-icon",
      d: "M -2.2 -0.6 V -2.1 A 2.2 2.2 0 0 1 2.2 -2.1 V -0.6 M -3.2 -0.6 H 3.2 V 3.4 H -3.2 Z",
    })
  );
  return badgeG;
}

function buildTooltipPrivateChip() {
  const chip = el("span", {
    class: "lc-tree-tooltip-private-chip",
    title: "Individual bespoke track — visible only to this member and their reporting chain; manager sign-off only",
  });
  const icon = svgEl("svg", {
    viewBox: "0 0 16 16",
    width: "11",
    height: "11",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.6",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  icon.append(
    svgEl("path", { d: "M5 7V5a3 3 0 0 1 6 0v2" }),
    svgEl("rect", { x: "3.2", y: "7", width: "9.6", height: "7", rx: "1.6" })
  );
  chip.append(icon, el("span", {}, "Private track"));
  return chip;
}

/**
 * Builds an exact clockwise circular SVG arc path starting at 12 o'clock (0 -> 1 around the rim).
 */
function buildRimArcPath(r, startRatio, endRatio) {
  const clampedStart = clamp(startRatio, 0, 1);
  const clampedEnd = clamp(endRatio, clampedStart, 0.9999);
  const span = clampedEnd - clampedStart;
  if (span <= 0.002) return "";
  const a1 = -Math.PI / 2 + clampedStart * Math.PI * 2;
  const a2 = -Math.PI / 2 + clampedEnd * Math.PI * 2;
  const x1 = Math.cos(a1) * r;
  const y1 = Math.sin(a1) * r;
  const x2 = Math.cos(a2) * r;
  const y2 = Math.sin(a2) * r;
  const largeArc = span > 0.5 ? 1 : 0;
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}

function loadSavedViewMode() {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      const saved = window.localStorage.getItem(VIEW_MODE_STORAGE_KEY);
      if (saved === "full" || saved === "frontier") return saved;
    }
  } catch {
    // Ignore restricted storage environments
  }
  return "frontier";
}

function saveViewMode(mode) {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(VIEW_MODE_STORAGE_KEY, mode);
    }
  } catch {
    // Ignore restricted storage environments
  }
}

/**
 * Recursively extracts skill_min, domain_count/domain_unlocked, and ring_breadth
 * references from unlock_rules.
 */
function extractRuleRefs(rule, out = { skillRefs: [], domainRefs: [], ringBreadthRefs: [] }) {
  if (!rule || typeof rule !== "object") return out;
  if (Array.isArray(rule.all_of)) {
    for (const child of rule.all_of) extractRuleRefs(child, out);
  }
  if (Array.isArray(rule.any_of)) {
    for (const child of rule.any_of) extractRuleRefs(child, out);
  }
  if (rule.type === "skill_min" && rule.skill_id) {
    out.skillRefs.push({
      skillId: rule.skill_id,
      minLevel: Number(rule.min_level) || 0,
    });
  } else if (
    (rule.type === "domain_count" || rule.type === "domain_unlocked") &&
    rule.domain_id
  ) {
    out.domainRefs.push({
      domainId: rule.domain_id,
      type: rule.type,
      minLevel: Number(rule.min_level) || 0,
      count: Number(rule.count) || 1,
    });
  } else if (rule.type === "ring_breadth") {
    out.ringBreadthRefs.push({
      ring: Number(rule.ring) || 1,
      minLevel: Number(rule.min_level) || 2.0,
      countPerDomain: Number(rule.count_per_domain) || 2,
      coreOnly: rule.core_only !== false,
    });
  }
  return out;
}

/**
 * Determines whether a locked skill inside an unlocked domain is 1-hop reachable
 * (its direct prerequisite skills in unlock_rules are currently unlocked/in-progress).
 */
function isRuleOneHopReachable(rule, skillsById, domainsById) {
  if (!rule || typeof rule !== "object") return true;
  if (Array.isArray(rule.all_of)) {
    if (rule.all_of.length === 0) return true;
    return rule.all_of.every((child) => isRuleOneHopReachable(child, skillsById, domainsById));
  }
  if (Array.isArray(rule.any_of)) {
    if (rule.any_of.length === 0) return true;
    return rule.any_of.some((child) => isRuleOneHopReachable(child, skillsById, domainsById));
  }
  if (rule.type === "skill_min" && rule.skill_id) {
    const src = skillsById.get(rule.skill_id);
    if (!src) return true; // disabled or external prereq does not block visibility
    return src.status === "unlocked" || src.status === "mastered";
  }
  if ((rule.type === "domain_count" || rule.type === "domain_unlocked") && rule.domain_id) {
    const dom = domainsById.get(rule.domain_id);
    if (!dom) return true;
    return Boolean(dom.unlocked);
  }
  if (rule.type === "ring_breadth") {
    const targetRing = Number(rule.ring) || 1;
    // If at least one domain in that ring is unlocked, learner is actively building breadth there
    for (const dom of domainsById.values()) {
      if (dom.ring === targetRing && dom.unlocked) return true;
    }
    return false;
  }
  return true;
}

/**
 * Wraps a skill name into at most 2 concise lines for crisp constellation labels.
 */
function wrapLabelLines(name, maxChars = 15) {
  const clean = String(name || "").trim();
  if (!clean) return [""];
  if (clean.length <= maxChars) return [clean];

  const words = clean.split(/\s+/);
  const lines = [];
  let current = "";
  for (const word of words) {
    if (!current) {
      current = word;
    } else if ((current + " " + word).length <= maxChars) {
      current += " " + word;
    } else {
      lines.push(current);
      current = word;
      if (lines.length === 2) break;
    }
  }
  if (lines.length < 2 && current) {
    lines.push(current);
  }
  if (lines.length === 2) {
    if (lines[0].length > maxChars) {
      lines[0] = lines[0].slice(0, maxChars - 1) + "…";
    }
    const joined = lines.join(" ");
    if (lines[1].length > maxChars || (joined.length < clean.length && !lines[1].endsWith("…"))) {
      lines[1] = lines[1].slice(0, maxChars - 1) + "…";
    }
  } else if (lines[0].length > maxChars) {
    lines[0] = lines[0].slice(0, maxChars - 1) + "…";
  }
  return lines;
}

function truncateText(text, maxChars = 24) {
  const clean = String(text || "").trim();
  if (clean.length <= maxChars) return clean;
  return clean.slice(0, Math.max(1, maxChars - 1)).trimEnd() + "…";
}

/**
 * Distills a locked domain's unmet_requirements[0] into a crisp 1-line portal teaser
 * (e.g., "Kitchen Safety 2.0", "Ring 1 Ready 3/5").
 */
function formatPortalTeaser(domain, ring1Name = "Ring 1") {
  const reqs = Array.isArray(domain?.unmet_requirements) ? domain.unmet_requirements : [];
  if (reqs.length === 0) return "Locked Portal";
  const first = String(reqs[0] || "").trim();
  if (!first) return "Locked Portal";

  // Pattern: "Reach Level 2.0 in Kitchen Safety" -> "Kitchen Safety 2.0"
  const reachMatch = first.match(/^Reach\s+Level\s+(\d+(?:\.\d+)?)\s+in\s+(.+)$/i);
  if (reachMatch) {
    const lvl = reachMatch[1];
    const name = reachMatch[2].replace(/\s*\(.*?\)\s*$/, "").trim();
    const extra = reqs.length > 1 ? ` +${reqs.length - 1}` : "";
    const maxName = Math.max(8, 23 - lvl.length - extra.length);
    return `${truncateText(name, maxName)} ${lvl}${extra}`;
  }

  // Pattern: "Ring 1 Foundations (...): 3/5 ready ..." -> "<Ring 1 Name> Ready 3/5"
  const rootsMatch = first.match(/Ring\s+1[^:]*:\s*(\d+\s*\/\s*\d+)/i);
  if (rootsMatch) {
    const ratio = rootsMatch[1].replace(/\s+/g, "");
    const extra = reqs.length > 1 ? ` +${reqs.length - 1}` : "";
    return `${ring1Name} Ready ${ratio}${extra}`;
  }

  // Pattern: "2 skills in Everyday Math at Level 2.0+ (0/2)" -> "2 in Everyday Math 2.0+"
  const countMatch = first.match(/^(\d+)\s+skills?\s+in\s+(.+?)\s+at\s+Level\s+(\d+(?:\.\d+)?\+?)/i);
  if (countMatch) {
    const count = countMatch[1];
    const domName = countMatch[2].trim();
    const lvl = countMatch[3];
    const maxName = Math.max(8, 22 - count.length - lvl.length);
    return `${count} ${truncateText(domName, maxName)} ${lvl}`;
  }

  // Pattern: "Unlock <Domain> domain" -> "Unlock <Domain>"
  const unlockMatch = first.match(/^Unlock\s+(.+?)(?:\s+domain)?$/i);
  if (unlockMatch) {
    return truncateText(`Unlock ${unlockMatch[1]}`, 24);
  }

  const extra = reqs.length > 1 ? ` +${reqs.length - 1}` : "";
  return truncateText(first, 24 - extra.length) + extra;
}

/**
 * Maps domain.icon string to crisp 24x24 single-stroke SVG path strings via badges.js.
 */
function getDomainIconPaths(iconName, domainId = null, badgeIcon = null) {
  if (domainId) {
    return getDomainBadgePaths(domainId, badgeIcon, iconName);
  }
  return resolveIconNamePaths(iconName);
}

/**
 * Computes radial positions, domain sectors, topological sub-tiers, edges, and bounding boxes.
 * World coordinates are 100% deterministic and identical in both "frontier" and "full" modes
 * so blooming a portal or toggling Frontier <-> Full Map never shifts existing nodes.
 */
function computeConstellationLayout(state) {
  const rawDomains = Array.isArray(state?.domains) ? state.domains : [];
  const rawSkills = Array.isArray(state?.skills) ? state.skills : [];
  const activeSet = new Set(Array.isArray(state?.active_skill_ids) ? state.active_skill_ids : []);

  const domainsById = new Map();
  const skillsById = new Map();
  const skillsByDomain = new Map();

  for (const d of rawDomains) {
    if (!d || !d.id) continue;
    const rawRing = Math.floor(Number(d.ring));
    const ring = Number.isFinite(rawRing) && rawRing >= 1 ? rawRing : 1;
    const domainObj = { ...d, ring };
    domainsById.set(d.id, domainObj);
    skillsByDomain.set(d.id, []);
  }

  for (const s of rawSkills) {
    if (!s || !s.id || !domainsById.has(s.domain_id)) continue;
    const skillObj = {
      ...s,
      is_active: Boolean(s.is_active || activeSet.has(s.id)),
      achieved_level: Number(s.achieved_level) || 0,
      effective_level: Number(s.effective_level) || 0,
    };
    skillsById.set(s.id, skillObj);
    skillsByDomain.get(s.domain_id).push(skillObj);
  }

  // Group domains dynamically per ring (supports arbitrary N rings)
  const domainsByRing = {};
  for (const d of domainsById.values()) {
    if (!domainsByRing[d.ring]) domainsByRing[d.ring] = [];
    domainsByRing[d.ring].push(d);
  }
  const activeRings = Object.keys(domainsByRing)
    .map(Number)
    .sort((a, b) => a - b);
  for (const r of activeRings) {
    domainsByRing[r].sort((a, b) => {
      const oa = a.order ?? 9999;
      const ob = b.order ?? 9999;
      if (oa !== ob) return oa - ob;
      return String(a.name || a.id).localeCompare(String(b.name || b.id));
    });
  }

  // Extract rule refs for all skills and domains
  const skillRefsMap = new Map();
  for (const s of skillsById.values()) {
    skillRefsMap.set(s.id, extractRuleRefs(s.unlock_rules));
  }
  const domainRefsMap = new Map();
  for (const d of domainsById.values()) {
    domainRefsMap.set(d.id, extractRuleRefs(d.unlock_rules));
  }

  // Compute intra-domain topological depth per skill (cycle-safe)
  const depthBySkill = new Map();
  const intraParents = new Map();

  for (const [, dSkills] of skillsByDomain.entries()) {
    const localIds = new Set(dSkills.map((s) => s.id));
    for (const s of dSkills) {
      const refs = skillRefsMap.get(s.id);
      const parents = [];
      for (const sr of refs.skillRefs) {
        if (localIds.has(sr.skillId) && sr.skillId !== s.id) {
          parents.push(sr.skillId);
        }
      }
      intraParents.set(s.id, parents);
    }

    const visiting = new Set();
    function getDepth(id) {
      if (depthBySkill.has(id)) return depthBySkill.get(id);
      if (visiting.has(id)) return 0;
      visiting.add(id);
      const parents = intraParents.get(id) || [];
      let maxP = -1;
      for (const pid of parents) {
        maxP = Math.max(maxP, getDepth(pid));
      }
      visiting.delete(id);
      const d = maxP + 1;
      depthBySkill.set(id, d);
      return d;
    }
    for (const s of dSkills) getDepth(s.id);

    // If flat (all depth 0) and >= 5 skills, split evenly into 2 tiers so nodes never crowd
    const maxLocalDepth = dSkills.reduce((m, s) => Math.max(m, depthBySkill.get(s.id) || 0), 0);
    if (maxLocalDepth === 0 && dSkills.length >= 5) {
      dSkills.sort((a, b) => (a.order ?? 999) - (b.order ?? 999));
      const splitAt = Math.ceil(dSkills.length / 2);
      dSkills.forEach((s, idx) => {
        depthBySkill.set(s.id, idx < splitAt ? 0 : 1);
      });
    }
  }

  // Compute compact, zero-overlap dynamic radii per ring (scales to arbitrary N rings)
  const ringMetrics = {};
  let prevOuterR = 72;
  const maxCardHalfW = Math.max(MEDALLION_W, PORTAL_W) / 2;
  const skillStartClearance = maxCardHalfW + NODE_R + 30;

  for (const r of activeRings) {
    const rDomains = domainsByRing[r] || [];
    const count = rDomains.length;
    // Account for horizontal medallion/portal half-width + previous ring's outer skill labels
    const baseGap = r === 1 ? MEDALLION_W / 2 + 24 : maxCardHalfW + 56;
    const bandMinWidth = r === 1 ? 185 : r === 2 ? 215 : 245;
    const slotW = Math.max(MEDALLION_W, PORTAL_W) + 32;
    const minMedallionCircum = count > 1 ? count * slotW : 0;
    const minMedallionR = minMedallionCircum / (2 * Math.PI);
    const medallionR = Math.max(prevOuterR + baseGap, minMedallionR);

    let maxTierNodes = 0;
    let maxDepthInRing = 1;
    for (const d of rDomains) {
      const dSkills = skillsByDomain.get(d.id) || [];
      const tierCounts = new Map();
      for (const s of dSkills) {
        const dp = depthBySkill.get(s.id) || 0;
        maxDepthInRing = Math.max(maxDepthInRing, dp + 1);
        tierCounts.set(dp, (tierCounts.get(dp) || 0) + 1);
      }
      let domainMaxTier = 0;
      for (const c of tierCounts.values()) domainMaxTier = Math.max(domainMaxTier, c);
      maxTierNodes += Math.max(1, domainMaxTier);
    }

    const skillStartR = Math.max(
      medallionR + skillStartClearance,
      (maxTierNodes * 82) / (2 * Math.PI)
    );
    const bandWidth = Math.max(bandMinWidth, maxDepthInRing * 84);
    const skillEndR = skillStartR + bandWidth;

    ringMetrics[r] = {
      medallionR,
      skillStartR,
      skillEndR,
      labelR: Math.max(82, medallionR - 44),
      hasDomains: count > 0,
    };
    prevOuterR = skillEndR;
  }

  // Layout domains & skills
  const domainLayouts = new Map();
  const skillLayouts = new Map();
  const totalDomainCount = domainsById.size;

  for (const r of activeRings) {
    const rDomains = domainsByRing[r] || [];
    if (rDomains.length === 0) continue;

    const metrics = ringMetrics[r];
    const D = rDomains.length;
    const sectors = [];

    if (D === 1) {
      const d = rDomains[0];
      const count = (skillsByDomain.get(d.id) || []).length;
      const span =
        totalDomainCount === 1
          ? clamp(count * 0.25, Math.PI * 0.62, Math.PI * 1.18)
          : clamp(count * 0.22, Math.PI * 0.45, Math.PI * 0.92);
      const start = -Math.PI / 2 - span / 2;
      sectors.push({ domain: d, thetaStart: start, thetaEnd: start + span });
    } else {
      const gap = Math.min(0.08, (Math.PI * 0.34) / D);
      const usableAngle = 2 * Math.PI - D * gap;
      const weights = rDomains.map((d) => Math.max(4, (skillsByDomain.get(d.id) || []).length));
      const totalWeight = weights.reduce((a, b) => a + b, 0);
      const firstSpan = usableAngle * (weights[0] / totalWeight);
      let cursor = -Math.PI / 2 - firstSpan / 2;

      for (let i = 0; i < D; i++) {
        const span = usableAngle * (weights[i] / totalWeight);
        sectors.push({
          domain: rDomains[i],
          thetaStart: cursor,
          thetaEnd: cursor + span,
        });
        cursor += span + gap;
      }
    }

    for (const sec of sectors) {
      const d = sec.domain;
      const dSkills = skillsByDomain.get(d.id) || [];
      const thetaMid = (sec.thetaStart + sec.thetaEnd) / 2;
      const mx = Math.cos(thetaMid) * metrics.medallionR;
      const my = Math.sin(thetaMid) * metrics.medallionR;

      const dLayout = {
        domain: d,
        ring: r,
        thetaStart: sec.thetaStart,
        thetaEnd: sec.thetaEnd,
        thetaMid,
        x: mx,
        y: my,
        minX: mx - PORTAL_W / 2 - 20,
        maxX: mx + PORTAL_W / 2 + 20,
        minY: my - PORTAL_H / 2 - 20,
        maxY: my + PORTAL_H / 2 + 20,
      };

      // Group skills by topological depth
      const tiers = new Map();
      let maxTier = 0;
      for (const s of dSkills) {
        const dp = depthBySkill.get(s.id) || 0;
        maxTier = Math.max(maxTier, dp);
        if (!tiers.has(dp)) tiers.set(dp, []);
        tiers.get(dp).push(s);
      }

      const span = sec.thetaEnd - sec.thetaStart;
      const pad = Math.min(span * 0.14, 0.1);
      const usableStart = sec.thetaStart + pad;
      const usableEnd = sec.thetaEnd - pad;
      const usableSpan = Math.max(0.12, usableEnd - usableStart);

      const numTiers = Math.max(1, maxTier + 1);
      for (let t = 0; t < numTiers; t++) {
        const list = tiers.get(t) || [];
        if (list.length === 0) continue;

        // Barycenter sort by intra-domain parents' placed angles
        list.sort((a, b) => {
          const avgAngle = (skill) => {
            const ps = intraParents.get(skill.id) || [];
            const placed = ps.map((pid) => skillLayouts.get(pid)).filter(Boolean);
            if (placed.length === 0) return null;
            return placed.reduce((sum, p) => sum + p.theta, 0) / placed.length;
          };
          const aa = avgAngle(a);
          const ab = avgAngle(b);
          if (aa !== null && ab !== null && Math.abs(aa - ab) > 0.001) return aa - ab;
          if (aa !== null && ab === null) return -1;
          if (ab !== null && aa === null) return 1;
          const oa = a.order ?? 9999;
          const ob = b.order ?? 9999;
          if (oa !== ob) return oa - ob;
          return String(a.name || a.id).localeCompare(String(b.name || b.id));
        });

        const baseR =
          numTiers === 1
            ? (metrics.skillStartR + metrics.skillEndR) * 0.48
            : metrics.skillStartR + (t / (numTiers - 1)) * (metrics.skillEndR - metrics.skillStartR);

        const arcLen = baseR * usableSpan;
        const needsStagger = list.length > 1 && arcLen / list.length < 90;

        list.forEach((s, idx) => {
          const frac = list.length === 1 ? 0.5 : (idx + 0.5) / list.length;
          const theta = usableStart + frac * usableSpan;
          const staggerOffset = needsStagger ? (idx % 2 === 0 ? -22 : 22) : 0;
          const radius = baseR + staggerOffset;
          const sx = Math.cos(theta) * radius;
          const sy = Math.sin(theta) * radius;

          skillLayouts.set(s.id, {
            skill: s,
            domain: d,
            ring: r,
            theta,
            radius,
            x: sx,
            y: sy,
          });

          dLayout.minX = Math.min(dLayout.minX, sx - 58);
          dLayout.maxX = Math.max(dLayout.maxX, sx + 58);
          dLayout.minY = Math.min(dLayout.minY, sy - 46);
          dLayout.maxY = Math.max(dLayout.maxY, sy + 64);
        });
      }

      domainLayouts.set(d.id, dLayout);
    }
  }

  // Build Edges & Dependency Illumination Graph
  const edges = [];
  const upstreamMap = new Map(); // nodeKey -> Set<nodeKey>
  const downstreamMap = new Map(); // nodeKey -> Set<nodeKey>

  const addGraphLink = (fromKey, toKey) => {
    if (!upstreamMap.has(toKey)) upstreamMap.set(toKey, new Set());
    upstreamMap.get(toKey).add(fromKey);
    if (!downstreamMap.has(fromKey)) downstreamMap.set(fromKey, new Set());
    downstreamMap.get(fromKey).add(toKey);
  };

  // Skill prerequisite edges
  for (const sLayout of skillLayouts.values()) {
    const s = sLayout.skill;
    const toKey = `skill:${s.id}`;
    const refs = skillRefsMap.get(s.id) || { skillRefs: [], domainRefs: [] };

    for (const sr of refs.skillRefs) {
      const srcLayout = skillLayouts.get(sr.skillId);
      if (!srcLayout) continue;
      const fromKey = `skill:${sr.skillId}`;
      addGraphLink(fromKey, toKey);
      const isCross = srcLayout.domain.id !== s.domain_id;
      const satisfied = srcLayout.skill.effective_level >= sr.minLevel;
      edges.push({
        fromKey,
        toKey,
        from: srcLayout,
        to: sLayout,
        isCross,
        satisfied,
        targetLocked: s.status === "locked" || s.status === "locked_suspended",
      });
    }

    for (const dr of refs.domainRefs) {
      const srcDomainLayout = domainLayouts.get(dr.domainId);
      if (!srcDomainLayout) continue;
      const fromKey = `domain:${dr.domainId}`;
      addGraphLink(fromKey, toKey);
      const satisfied = Boolean(srcDomainLayout.domain.unlocked);
      edges.push({
        fromKey,
        toKey,
        from: srcDomainLayout,
        to: sLayout,
        isCross: dr.domainId !== s.domain_id,
        satisfied,
        targetLocked: s.status === "locked" || s.status === "locked_suspended",
      });
    }
  }

  // Domain unlock_rules edges (if domain.unlock_rules is present in state)
  for (const dLayout of domainLayouts.values()) {
    const d = dLayout.domain;
    const toKey = `domain:${d.id}`;
    const refs = domainRefsMap.get(d.id) || { skillRefs: [], domainRefs: [] };

    for (const sr of refs.skillRefs) {
      const srcLayout = skillLayouts.get(sr.skillId);
      if (!srcLayout) continue;
      const fromKey = `skill:${sr.skillId}`;
      addGraphLink(fromKey, toKey);
      edges.push({
        fromKey,
        toKey,
        from: srcLayout,
        to: dLayout,
        isCross: true,
        satisfied: srcLayout.skill.effective_level >= sr.minLevel,
        targetLocked: !d.unlocked,
      });
    }

    for (const dr of refs.domainRefs) {
      const srcDomainLayout = domainLayouts.get(dr.domainId);
      if (!srcDomainLayout) continue;
      const fromKey = `domain:${dr.domainId}`;
      addGraphLink(fromKey, toKey);
      edges.push({
        fromKey,
        toKey,
        from: srcDomainLayout,
        to: dLayout,
        isCross: true,
        satisfied: Boolean(srcDomainLayout.domain.unlocked),
        targetLocked: !d.unlocked,
      });
    }

    // Link domain's entry skills (those with no intra-domain prereqs) to domain medallion visually
    const dSkills = skillsByDomain.get(d.id) || [];
    for (const s of dSkills) {
      if ((intraParents.get(s.id) || []).length === 0) {
        const sLayout = skillLayouts.get(s.id);
        if (!sLayout) continue;
        const fromKey = `domain:${d.id}`;
        const toKeySkill = `skill:${s.id}`;
        addGraphLink(fromKey, toKeySkill);
        edges.push({
          fromKey,
          toKey: toKeySkill,
          from: dLayout,
          to: sLayout,
          isCross: false,
          satisfied: Boolean(d.unlocked),
          targetLocked: s.status === "locked" || s.status === "locked_suspended",
          isEntryAnchor: true,
        });
      }
    }
  }

  // Compute bounding boxes (world & per-ring)
  const worldBounds = { minX: -220, maxX: 220, minY: -220, maxY: 220 };
  const ringBounds = {};

  for (const dLayout of domainLayouts.values()) {
    worldBounds.minX = Math.min(worldBounds.minX, dLayout.minX);
    worldBounds.maxX = Math.max(worldBounds.maxX, dLayout.maxX);
    worldBounds.minY = Math.min(worldBounds.minY, dLayout.minY);
    worldBounds.maxY = Math.max(worldBounds.maxY, dLayout.maxY);

    const rb = ringBounds[dLayout.ring];
    if (!rb) {
      ringBounds[dLayout.ring] = {
        minX: Math.min(dLayout.minX, -120),
        maxX: Math.max(dLayout.maxX, 120),
        minY: Math.min(dLayout.minY, -120),
        maxY: Math.max(dLayout.maxY, 120),
      };
    } else {
      rb.minX = Math.min(rb.minX, dLayout.minX);
      rb.maxX = Math.max(rb.maxX, dLayout.maxX);
      rb.minY = Math.min(rb.minY, dLayout.minY);
      rb.maxY = Math.max(rb.maxY, dLayout.maxY);
    }
  }

  return {
    domainsById,
    skillsById,
    skillsByDomain,
    domainsByRing,
    activeRings,
    ringMetrics,
    domainLayouts,
    skillLayouts,
    depthBySkill,
    skillRefsMap,
    domainRefsMap,
    intraParents,
    edges,
    upstreamMap,
    downstreamMap,
    worldBounds,
    ringBounds,
  };
}

/**
 * Computes which domains, portals, skills, and edges are visible in the current viewMode
 * WITHOUT ever altering world coordinates.
 */
function computeVisibilityProjection(layout, state, viewMode) {
  const unlockedDomains = new Set();
  const portalDomains = new Set();
  const visibleSkills = new Set();
  const frontierNextSkills = new Set();
  const suspendedCountByDomain = new Map();

  for (const s of layout.skillsById.values()) {
    if (s.status === "locked_suspended") {
      suspendedCountByDomain.set(s.domain_id, (suspendedCountByDomain.get(s.domain_id) || 0) + 1);
    }
  }

  const activeRings = layout.activeRings || [];
  const unlockedCountByRing = {};
  for (const r of activeRings) {
    unlockedCountByRing[r] = (layout.domainsByRing[r] || []).filter((d) => d.unlocked).length;
  }

  if (viewMode === "full") {
    for (const dId of layout.domainsById.keys()) unlockedDomains.add(dId);
    for (const sId of layout.skillsById.keys()) visibleSkills.add(sId);
    const hasVisibleRing = {};
    for (const r of activeRings) {
      hasVisibleRing[r] = (layout.domainsByRing[r] || []).length > 0;
    }
    return {
      mode: "full",
      medallionDomains: unlockedDomains,
      portalDomains,
      visibleSkills,
      frontierNextSkills,
      suspendedCountByDomain,
      visibleEdges: layout.edges,
      upstreamMap: layout.upstreamMap,
      downstreamMap: layout.downstreamMap,
      showAtmosphericHorizon: false,
      atmosphericHorizonR: null,
      atmosphericHorizonRing: null,
      hasVisibleRing,
      unlockedCountByRing,
    };
  }

  // "frontier" mode: Rings 1 & 2 are always visible as portals; any outer ring r >= 3
  // reveals its locked portals once at least one domain in the previous active ring is unlocked
  // (or if the learner has suspended history in that domain).
  const ringIndexByNum = new Map(activeRings.map((r, idx) => [r, idx]));
  for (const d of layout.domainsById.values()) {
    if (d.unlocked) {
      unlockedDomains.add(d.id);
    } else if (d.ring <= 2) {
      portalDomains.add(d.id);
    } else {
      const idx = ringIndexByNum.get(d.ring);
      const prevRing = idx != null && idx > 0 ? activeRings[idx - 1] : d.ring - 1;
      const showLockedOuterPortals = (unlockedCountByRing[prevRing] || 0) > 0;
      if (showLockedOuterPortals || (suspendedCountByDomain.get(d.id) || 0) > 0) {
        portalDomains.add(d.id);
      }
    }
  }

  // Determine visible skills (unlocked/mastered/suspended + 1-hop locked inside unlocked domains)
  for (const s of layout.skillsById.values()) {
    if (s.status === "unlocked" || s.status === "mastered" || s.status === "locked_suspended") {
      visibleSkills.add(s.id);
      continue;
    }
    // Locked skill: only eligible as 1-hop silhouette inside an UNLOCKED domain
    if (!unlockedDomains.has(s.domain_id)) continue;

    // Always surface any skill with a pending knowledge-check or sign-off request inside an unlocked domain
    const reqLvl = s.approval && s.approval.pending_request ? Number(s.approval.pending_request.target_level || 0) : 0;
    if (Math.max(Number(s.pending_proposed_level || 0), reqLvl) > Number(s.effective_level || 0)) {
      visibleSkills.add(s.id);
      frontierNextSkills.add(s.id);
      continue;
    }

    const refs = layout.skillRefsMap.get(s.id) || { skillRefs: [], domainRefs: [], ringBreadthRefs: [] };
    let isOneHop = false;
    if (refs.skillRefs.length > 0) {
      isOneHop = isRuleOneHopReachable(s.unlock_rules, layout.skillsById, layout.domainsById);
    } else {
      const depth = layout.depthBySkill.get(s.id) || 0;
      isOneHop = depth <= 1 && isRuleOneHopReachable(s.unlock_rules, layout.skillsById, layout.domainsById);
    }
    if (isOneHop) {
      visibleSkills.add(s.id);
      frontierNextSkills.add(s.id);
    }
  }

  const visibleNodeKeys = new Set();
  for (const dId of unlockedDomains) visibleNodeKeys.add(`domain:${dId}`);
  for (const dId of portalDomains) visibleNodeKeys.add(`domain:${dId}`);
  for (const sId of visibleSkills) visibleNodeKeys.add(`skill:${sId}`);

  // Clone illumination adjacency restricted to visible nodes + derived portal bridges
  const upstreamMap = new Map();
  const downstreamMap = new Map();
  const addLink = (fromKey, toKey) => {
    if (!upstreamMap.has(toKey)) upstreamMap.set(toKey, new Set());
    upstreamMap.get(toKey).add(fromKey);
    if (!downstreamMap.has(fromKey)) downstreamMap.set(fromKey, new Set());
    downstreamMap.get(fromKey).add(toKey);
  };

  const visibleEdges = [];
  const edgeSeen = new Set();

  for (const edge of layout.edges) {
    if (!visibleNodeKeys.has(edge.fromKey) || !visibleNodeKeys.has(edge.toKey)) continue;
    // Skip internal entry anchors for collapsed portals unless the child is locked_suspended
    if (edge.isEntryAnchor && edge.fromKey.startsWith("domain:")) {
      const domId = edge.fromKey.slice(7);
      if (portalDomains.has(domId)) continue;
    }
    const pairKey = `${edge.fromKey}->${edge.toKey}`;
    if (edgeSeen.has(pairKey)) continue;
    edgeSeen.add(pairKey);
    const isNextEdge =
      edge.toKey.startsWith("skill:") && frontierNextSkills.has(edge.toKey.slice(6));
    const isPortalEdge =
      edge.toKey.startsWith("domain:") && portalDomains.has(edge.toKey.slice(7));
    visibleEdges.push({
      ...edge,
      isFrontierNext: isNextEdge,
      isPortalBridge: isPortalEdge,
    });
    addLink(edge.fromKey, edge.toKey);
  }

  // Derive subtle dashed portal bridge edges from visible prerequisite skills to collapsed Domain Portals
  // (works seamlessly even when GET /api/state omits domain.unlock_rules and sends unmet_requirements)
  const skillByLowerName = new Map();
  for (const s of layout.skillsById.values()) {
    if (s.name) skillByLowerName.set(String(s.name).trim().toLowerCase(), s.id);
  }

  for (const portalDomainId of portalDomains) {
    const dLayout = layout.domainLayouts.get(portalDomainId);
    if (!dLayout) continue;
    const d = dLayout.domain;
    const toKey = `domain:${portalDomainId}`;
    const prereqSkillIds = new Set();

    // 1. From unmet_requirements ("Reach Level X.X in <Skill Name>")
    if (Array.isArray(d.unmet_requirements)) {
      for (const req of d.unmet_requirements) {
        const m = String(req || "").match(/Reach\s+Level\s+\d+(?:\.\d+)?\s+in\s+(.+)$/i);
        if (m) {
          const cleanName = m[1].replace(/\s*\(.*?\)\s*$/, "").trim().toLowerCase();
          const sid = skillByLowerName.get(cleanName);
          if (sid) prereqSkillIds.add(sid);
        }
      }
    }

    // 2. Fallback: cross-domain skill_min prerequisites on the domain's entry skills
    if (prereqSkillIds.size === 0) {
      const dSkills = layout.skillsByDomain.get(portalDomainId) || [];
      for (const sk of dSkills) {
        if ((layout.intraParents.get(sk.id) || []).length > 0) continue;
        const refs = layout.skillRefsMap.get(sk.id);
        if (!refs) continue;
        for (const sr of refs.skillRefs) {
          const src = layout.skillsById.get(sr.skillId);
          if (src && src.domain_id !== portalDomainId) {
            prereqSkillIds.add(src.id);
          }
        }
      }
    }

    for (const srcSkillId of prereqSkillIds) {
      const fromKey = `skill:${srcSkillId}`;
      if (!visibleNodeKeys.has(fromKey)) continue;
      const pairKey = `${fromKey}->${toKey}`;
      if (edgeSeen.has(pairKey)) continue;
      const srcLayout = layout.skillLayouts.get(srcSkillId);
      if (!srcLayout) continue;
      edgeSeen.add(pairKey);
      visibleEdges.push({
        fromKey,
        toKey,
        from: srcLayout,
        to: dLayout,
        isCross: true,
        satisfied: false,
        targetLocked: true,
        isPortalBridge: true,
      });
      addLink(fromKey, toKey);
    }
  }

  const hasVisibleRing = {};
  for (const r of activeRings) {
    hasVisibleRing[r] = (layout.domainsByRing[r] || []).some(
      (d) => unlockedDomains.has(d.id) || portalDomains.has(d.id)
    );
  }

  // If one or more outer rings (r >= 3) are still hidden, render one soft atmospheric horizon
  // ring just beyond the outermost visible ring so learners sense depth without clutter.
  const firstHiddenOuterRing =
    activeRings.find((r) => r >= 3 && !hasVisibleRing[r]) ?? null;
  const showAtmosphericHorizon = firstHiddenOuterRing != null;
  let atmosphericHorizonR = null;
  if (showAtmosphericHorizon) {
    let outermostVisibleRing = null;
    for (const r of activeRings) {
      if (r < firstHiddenOuterRing && hasVisibleRing[r]) {
        outermostVisibleRing = r;
      }
    }
    if (outermostVisibleRing != null && layout.ringMetrics[outermostVisibleRing]) {
      const om = layout.ringMetrics[outermostVisibleRing];
      if ((unlockedCountByRing[outermostVisibleRing] || 0) > 0) {
        atmosphericHorizonR = om.skillEndR + 110;
      } else {
        atmosphericHorizonR = om.medallionR + PORTAL_W / 2 + 36;
      }
    } else {
      atmosphericHorizonR = layout.ringMetrics[firstHiddenOuterRing]?.medallionR || 430;
    }
  }

  return {
    mode: "frontier",
    medallionDomains: unlockedDomains,
    portalDomains,
    visibleSkills,
    frontierNextSkills,
    suspendedCountByDomain,
    visibleEdges,
    upstreamMap,
    downstreamMap,
    showAtmosphericHorizon,
    atmosphericHorizonR,
    atmosphericHorizonRing: firstHiddenOuterRing,
    hasVisibleRing,
    unlockedCountByRing,
  };
}

/**
 * Generates an organic curved SVG path between two layout nodes, trimmed cleanly to node perimeters.
 */
function buildEdgePath(edge) {
  const { from, to, isCross } = edge;
  const x1 = from.x;
  const y1 = from.y;
  const x2 = to.x;
  const y2 = to.y;
  const dx = x2 - x1;
  const dy = y2 - y1;
  const dist = Math.hypot(dx, dy);
  if (dist < 4) return "";

  const startPad = edge.fromKey.startsWith("domain:") ? 28 : NODE_R + 3;
  const endPad = edge.toKey.startsWith("domain:") ? 32 : NODE_R + 4;
  if (dist <= startPad + endPad) return "";

  const ux = dx / dist;
  const uy = dy / dist;
  const sx = x1 + ux * startPad;
  const sy = y1 + uy * startPad;
  const ex = x2 - ux * endPad;
  const ey = y2 - uy * endPad;

  if (isCross) {
    // Route smoothly along radial directions so cross-ring edges sweep around the constellation
    const r1 = Math.hypot(x1, y1) || 1;
    const r2 = Math.hypot(x2, y2) || 1;
    const pull = clamp(dist * 0.28, 45, 180);
    const c1x = sx + (x1 / r1) * pull;
    const c1y = sy + (y1 / r1) * pull;
    const c2x = ex - (x2 / r2) * pull;
    const c2y = ey - (y2 / r2) * pull;
    return `M ${sx.toFixed(1)} ${sy.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${ex.toFixed(1)} ${ey.toFixed(1)}`;
  }

  // Gentle arc bow for intra-domain links
  const midX = (sx + ex) / 2;
  const midY = (sy + ey) / 2;
  const perpX = -uy;
  const perpY = ux;
  const curveAmt = clamp(dist * 0.12, 8, 28);
  const cx = midX + perpX * curveAmt;
  const cy = midY + perpY * curveAmt;
  return `M ${sx.toFixed(1)} ${sy.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)}, ${ex.toFixed(1)} ${ey.toFixed(1)}`;
}

/**
 * Traverses upstream or downstream node keys with cycle guard.
 */
function collectReachable(startKey, adjMap) {
  const visited = new Set();
  if (!adjMap) return visited;
  const queue = [startKey];
  while (queue.length > 0) {
    const curr = queue.shift();
    const neighbors = adjMap.get(curr);
    if (!neighbors) continue;
    for (const next of neighbors) {
      if (!visited.has(next)) {
        visited.add(next);
        queue.push(next);
      }
    }
  }
  return visited;
}

export function createSkillTree(containerEl, callbacks = {}) {
  if (!containerEl) {
    throw new Error("createSkillTree requires a valid container element.");
  }

  const instanceId = ++instanceCounter;
  const cb = {
    onSelectSkill: typeof callbacks.onSelectSkill === "function" ? callbacks.onSelectSkill : null,
    onSelectDomain: typeof callbacks.onSelectDomain === "function" ? callbacks.onSelectDomain : null,
    onTakeQuiz: typeof callbacks.onTakeQuiz === "function" ? callbacks.onTakeQuiz : null,
    onToggleActive: typeof callbacks.onToggleActive === "function" ? callbacks.onToggleActive : null,
  };

  // Internal state (restores persisted Frontier / Full Map preference, defaulting to Frontier)
  let currentState = null;
  let layout = null;
  let visibility = null;
  let viewMode = loadSavedViewMode(); // "frontier" | "full"
  let ringFilter = "all"; // 'all' | 1 | 2 | 3
  let focusedDomainId = null;
  let selectedSkillId = null;
  let hoveredKey = null;
  let hasFittedOnce = false;
  let destroyed = false;
  let focusRevealTimer = null;
  let searchOpen = false;
  let searchHighlightedIdx = -1;
  let currentSearchItems = [];

  // Session bloom state (tracks newly unlocked domains/skills/portals for the same learner)
  let lastLearnerId = null;
  let prevUnlockedDomainIds = new Set();
  let prevUnlockedSkillIds = new Set();
  let prevVisiblePortalIds = new Set();
  let bloomDomainIds = new Set();
  let bloomSkillIds = new Set();
  let bloomClearTimer = null;
  let celebrationTimers = [];

  // Camera state
  let cam = { tx: 0, ty: 0, scale: 0.5 };
  let animFrameId = null;
  let hoverShowTimer = null;
  let hoverHideTimer = null;
  let activeTooltipKey = null;

  // Pointer & gesture state
  const activePointers = new Map();
  let dragState = null;
  let pinchState = null;
  let suppressClickUntil = 0;

  // DOM References
  containerEl.innerHTML = "";
  const root = el("div", { class: "lc-tree-root is-zoom-far" });
  const svg = svgEl("svg", {
    class: "lc-tree-svg",
    role: "group",
    "aria-label": "Skill tree",
  });
  const defsEl = svgEl("defs");
  const worldG = svgEl("g", { class: "lc-tree-world" });
  const guidesLayer = svgEl("g", { class: "lc-layer-guides" });
  const edgesLayer = svgEl("g", { class: "lc-layer-edges" });
  const domainsLayer = svgEl("g", { class: "lc-layer-domains" });
  const nodesLayer = svgEl("g", { class: "lc-layer-nodes" });
  const celebrationLayer = svgEl("g", { class: "lc-layer-celebration" });
  worldG.append(guidesLayer, edgesLayer, domainsLayer, nodesLayer, celebrationLayer);
  svg.append(defsEl, worldG);

  // Top HUD: Progressive Ring Pills (top-left) + Expanding Search (top-right)
  const hudTop = el("div", { class: "lc-tree-hud-top" });

  const ringPillsWrap = el("div", {
    class: "lc-tree-ring-pills",
    role: "group",
    "aria-label": "Ring focus and progress",
  });

  const ringPillButtons = new Map();
  let lastRingPillPointerType = "mouse";

  function ensureRingPillButton(r) {
    if (ringPillButtons.has(r)) return ringPillButtons.get(r);
    const btn = el("button", {
      type: "button",
      class: "lc-tree-ring-pill",
      hidden: "hidden",
      "data-ring": String(r),
      "aria-pressed": "false",
    });
    btn.addEventListener("pointerdown", (e) => {
      lastRingPillPointerType = e.pointerType || "mouse";
    });
    btn.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "mouse") {
        scheduleShowTooltip(() => showRingSummaryTooltip(r, btn));
      }
    });
    btn.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "mouse") scheduleHideTooltip();
    });
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const isTouch = lastRingPillPointerType !== "mouse";
      const isRing1Active = r === 1 && ringFilter === 1 && !focusedDomainId;
      const isShowingRing1Tip =
        activeTooltipKey === "ring-pill:1" && tooltipEl.classList.contains("is-visible");

      if (r === 1 && (isTouch || isRing1Active)) {
        if (isShowingRing1Tip) {
          hideTooltip();
          if (!isTouch && isRing1Active) {
            resetView();
          }
        } else {
          if (!isRing1Active) {
            setRingFilter(1);
          }
          showRingSummaryTooltip(1, btn);
        }
        return;
      }

      hideTooltip();
      if (ringFilter === r && !focusedDomainId) {
        resetView();
      } else {
        setRingFilter(r);
      }
    });
    ringPillButtons.set(r, btn);
    // Keep ring pill DOM order sorted ascending by ring number
    const sortedKeys = Array.from(ringPillButtons.keys()).sort((a, b) => a - b);
    const nextKey = sortedKeys.find((k) => k > r);
    if (nextKey != null && ringPillButtons.get(nextKey)?.parentNode === ringPillsWrap) {
      ringPillsWrap.insertBefore(btn, ringPillButtons.get(nextKey));
    } else {
      ringPillsWrap.appendChild(btn);
    }
    return btn;
  }

  // Top-Right Expanding Search (shows unlocked domains immediately; matches domains & skills on type)
  const searchWrap = el("div", { class: "lc-tree-search" });
  const searchBar = el("div", { class: "lc-tree-search-bar" });
  const btnSearchToggle = el("button", {
    type: "button",
    class: "lc-tree-search-toggle",
    "aria-label": "Search domains and skills",
    "aria-expanded": "false",
    title: "Jump to domain or skill (/)",
  });
  const searchIconSvg = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "18",
    height: "18",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2.1",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  searchIconSvg.append(
    svgEl("circle", { cx: "11", cy: "11", r: "7" }),
    svgEl("path", { d: "M 20 20 L 16.2 16.2" })
  );
  btnSearchToggle.appendChild(searchIconSvg);

  const searchInput = el("input", {
    type: "search",
    class: "lc-tree-search-input",
    placeholder: "Jump to domain or skill…",
    "aria-label": "Search domains and skills",
    autocomplete: "off",
    spellcheck: "false",
  });
  const btnSearchClear = el(
    "button",
    {
      type: "button",
      class: "lc-tree-search-clear",
      "aria-label": "Close search",
      title: "Close search (Esc)",
    },
    "✕"
  );
  const searchResultsEl = el("div", {
    class: "lc-tree-search-results",
    role: "listbox",
    "aria-label": "Matching domains and skills",
  });
  searchBar.append(btnSearchToggle, searchInput, btnSearchClear);
  searchWrap.append(searchBar, searchResultsEl);
  hudTop.append(ringPillsWrap, searchWrap);

  // Bottom-Right HUD: Zoom + Fit + Full-Map Globe + Legend
  const hudZoom = el("div", { class: "lc-tree-hud-zoom" });
  const zoomGroup = el("div", { class: "lc-tree-zoom-group" });
  const btnZoomIn = el("button", { type: "button", class: "lc-tree-icon-btn", "aria-label": "Zoom in", title: "Zoom in" }, "+");
  const btnZoomOut = el("button", { type: "button", class: "lc-tree-icon-btn", "aria-label": "Zoom out", title: "Zoom out" }, "−");
  const btnFit = el("button", { type: "button", class: "lc-tree-icon-btn", "aria-label": "Fit view", title: "Fit active frontier" }, "⌖");
  const btnFullMap = el("button", {
    type: "button",
    class: "lc-tree-icon-btn",
    "aria-label": "Show full map (all rings)",
    "aria-pressed": "false",
    title: "Show full map (all rings)",
  });
  const globeSvg = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "18",
    height: "18",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.9",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  globeSvg.append(
    svgEl("circle", { cx: "12", cy: "12", r: "9" }),
    svgEl("ellipse", { cx: "12", cy: "12", rx: "4.2", ry: "9" }),
    svgEl("path", { d: "M 3.5 9.2 H 20.5 M 3.5 14.8 H 20.5" })
  );
  btnFullMap.appendChild(globeSvg);
  const btnLegend = el("button", { type: "button", class: "lc-tree-icon-btn", "aria-label": "Toggle legend", "aria-expanded": "false", title: "Symbol legend" }, "?");
  zoomGroup.append(btnZoomIn, btnZoomOut, btnFit, btnFullMap, btnLegend);
  hudZoom.appendChild(zoomGroup);

  // Tooltip Card
  const tooltipEl = el("div", { class: "lc-tree-tooltip", role: "status", "aria-live": "polite" });
  tooltipEl.addEventListener("pointerenter", () => {
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }
  });
  tooltipEl.addEventListener("pointerleave", () => {
    scheduleHideTooltip();
  });

  // Legend Popover
  const legendEl = buildLegendPopover();

  // Empty State
  const emptyEl = el("div", { class: "lc-tree-empty" });
  emptyEl.append(
    el("div", { class: "lc-tree-empty-title" }, "No Curriculum Loaded"),
    el("div", {}, "Domains and skills will appear here once curriculum packs are available.")
  );

  // Non-blocking floating unlock / celebration cue pill at bottom of map
  const unlockCueEl = el("div", {
    class: "lc-tree-unlock-cue",
    role: "status",
    "aria-live": "polite",
    hidden: "hidden",
  });

  root.append(svg, hudTop, hudZoom, tooltipEl, legendEl, unlockCueEl, emptyEl);
  containerEl.appendChild(root);

  // Rendered element registries for fast highlight updates
  let renderedEdges = [];
  let renderedNodes = new Map();
  let renderedDomains = new Map();

  function buildLegendPopover() {
    const box = el("div", { class: "lc-tree-legend", role: "dialog", "aria-label": "Skill node state legend" });
    const headRow = el("div", {
      style: "display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;",
    });
    headRow.appendChild(el("h3", { class: "lc-tree-legend-title", style: "margin:0;" }, "Skill states"));
    const closeLegendBtn = el(
      "button",
      {
        type: "button",
        class: "lc-tree-icon-btn",
        "aria-label": "Close legend",
        title: "Close legend",
        style: "width:32px;height:32px;min-width:32px;min-height:32px;font-size:13px;",
      },
      "✕"
    );
    closeLegendBtn.addEventListener("click", () => {
      box.classList.remove("is-open");
      btnLegend.setAttribute("aria-expanded", "false");
      btnLegend.focus();
    });
    headRow.appendChild(closeLegendBtn);
    box.appendChild(headRow);
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        box.classList.remove("is-open");
        btnLegend.setAttribute("aria-expanded", "false");
        btnLegend.focus();
      }
    });
    const grid = el("div", { class: "lc-tree-legend-grid" });

    const items = [
      ["Available (0.0)", "available"],
      ["Next up", "next"],
      ["Focused", "active"],
      ["In Progress (0.5–1.5)", "progress"],
      ["Foundations (2.0)", "foundational"],
      ["Proposed (pending)", "proposed"],
      ["Proficient (3.0)", "proficient"],
      ["Advanced (4.0)", "mastered"],
      ["Domain complete", "domain-badge"],
      ["Domain", "portal"],
      ["Paused (re-verify)", "suspended"],
      ["1/2 Peer sign-off", "peer"],
      ["Private track", "individual"],
      ["Locked", "locked"],
    ];

    for (const [label, kind] of items) {
      const row = el("div", { class: "lc-tree-legend-item" });
      const sw = svgEl("svg", { class: "lc-tree-legend-swatch", viewBox: "-14 -14 28 28" });
      if (kind === "locked") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "none", stroke: "var(--border-color)", "stroke-width": 1.8, "stroke-dasharray": "3 2" }));
      } else if (kind === "next") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-canvas)", stroke: "var(--border-strong, var(--border-color))", "stroke-width": 1.8, "stroke-dasharray": "2 3", opacity: 0.78 }));
      } else if (kind === "portal") {
        sw.appendChild(svgEl("circle", { r: 10, fill: "var(--bg-surface)", stroke: "var(--accent-text, var(--accent))", "stroke-width": 1.8, "stroke-dasharray": "4 2" }));
        sw.appendChild(svgEl("circle", { r: 4, fill: "var(--accent-text, var(--accent))" }));
      } else if (kind === "available") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-tile)", stroke: "var(--text-primary)", "stroke-width": 2 }));
      } else if (kind === "active") {
        sw.appendChild(svgEl("circle", { r: 10, fill: "none", stroke: "var(--accent)", "stroke-width": 2, "stroke-dasharray": "2 2" }));
        sw.appendChild(svgEl("circle", { r: 6, fill: "var(--bg-tile)", stroke: "var(--text-primary)", "stroke-width": 1.5 }));
      } else if (kind === "progress") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-tile)", stroke: "var(--border-color)", "stroke-width": 2 }));
        sw.appendChild(svgEl("path", { d: "M 0 -9 A 9 9 0 0 1 9 0", fill: "none", stroke: "var(--accent)", "stroke-width": 3 }));
      } else if (kind === "foundational") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-tile)", stroke: "var(--success-color)", "stroke-width": 1.8, "stroke-dasharray": "3 2.4" }));
        sw.appendChild(svgEl("circle", { r: 3.5, fill: "none", stroke: "var(--success-color)", "stroke-width": 1.4, opacity: 0.78 }));
      } else if (kind === "proposed") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-tile)", stroke: "var(--border-color)", "stroke-width": 1.8 }));
        sw.appendChild(
          svgEl("path", {
            d: "M 0 -9 A 9 9 0 0 1 0 9",
            fill: "none",
            stroke: "var(--warning-color)",
            "stroke-width": 3,
            "stroke-linecap": "round",
            "stroke-dasharray": "1.8 3.6",
          })
        );
      } else if (kind === "proficient") {
        sw.appendChild(svgEl("circle", { r: 9.5, fill: "color-mix(in srgb, var(--success-color) 26%, var(--bg-tile))", stroke: "var(--success-color)", "stroke-width": 2 }));
        sw.appendChild(svgEl("circle", { r: 6.2, fill: "none", stroke: "var(--success-color)", "stroke-width": 1, opacity: 0.6 }));
      } else if (kind === "mastered") {
        sw.appendChild(svgEl("circle", { r: 10.8, fill: "none", stroke: "var(--master-gold, var(--warning-color))", "stroke-width": 1.7 }));
        sw.appendChild(svgEl("circle", { r: 8.2, fill: "color-mix(in srgb, var(--master-gold, var(--warning-color)) 24%, var(--bg-tile))", stroke: "var(--master-gold, var(--warning-color))", "stroke-width": 1.7 }));
      } else if (kind === "domain-badge") {
        sw.appendChild(svgEl("circle", { r: 10, fill: "color-mix(in srgb, var(--success-color) 26%, var(--bg-tile))", stroke: "var(--success-color)", "stroke-width": 2 }));
        sw.appendChild(svgEl("circle", { r: 7.2, fill: "none", stroke: "var(--success-color)", "stroke-width": 1, "stroke-dasharray": "2 1.8", opacity: 0.78 }));
      } else if (kind === "suspended") {
        sw.appendChild(svgEl("circle", { r: 9, fill: "var(--bg-surface)", stroke: "var(--warning-color)", "stroke-width": 2, "stroke-dasharray": "3 2" }));
      } else if (kind === "peer") {
        sw.appendChild(svgEl("circle", { r: 7, fill: "var(--bg-canvas)", stroke: "var(--info-color, var(--accent))", "stroke-width": 1.6 }));
        sw.appendChild(svgEl("path", { d: "M 0 -7 A 7 7 0 0 1 0 7 Z", fill: "var(--info-color, var(--accent))" }));
      } else if (kind === "individual") {
        sw.appendChild(buildIndividualTrackGlyph(0, 0));
      }
      row.append(sw, el("span", {}, label));
      grid.appendChild(row);
    }

    box.appendChild(grid);
    return box;
  }

  function applyWorldTransform() {
    worldG.setAttribute("transform", `translate(${cam.tx.toFixed(2)} ${cam.ty.toFixed(2)}) scale(${cam.scale.toFixed(4)})`);
    root.classList.toggle("is-zoom-far", cam.scale < ZOOM_FAR_THRESHOLD);
  }

  function cancelAnim() {
    if (animFrameId !== null) {
      cancelAnimationFrame(animFrameId);
      animFrameId = null;
    }
  }

  function prefersReducedMotion() {
    return typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function animateCamera(targetTx, targetTy, targetScale, durationMs = 260) {
    cancelAnim();
    const clampedScale = clamp(targetScale, MIN_ZOOM, MAX_ZOOM);
    if (prefersReducedMotion() || durationMs <= 0) {
      cam = { tx: targetTx, ty: targetTy, scale: clampedScale };
      applyWorldTransform();
      return;
    }
    const startTx = cam.tx;
    const startTy = cam.ty;
    const startScale = cam.scale;
    const startTime = performance.now();

    function step(now) {
      if (destroyed) return;
      const t = Math.min(1, (now - startTime) / durationMs);
      const ease = 1 - Math.pow(1 - t, 3);
      cam.tx = startTx + (targetTx - startTx) * ease;
      cam.ty = startTy + (targetTy - startTy) * ease;
      cam.scale = startScale + (clampedScale - startScale) * ease;
      applyWorldTransform();
      if (t < 1) {
        animFrameId = requestAnimationFrame(step);
      } else {
        animFrameId = null;
      }
    }
    animFrameId = requestAnimationFrame(step);
  }

  /**
   * Computes comfortable framing bounds for all currently visible elements in Frontier mode
   * (active Frontier + visible Ring 2 portals, never zoomed way out to empty Ring 3 space).
   */
  function computeFrontierBounds(ringOnly = null) {
    if (!layout || !visibility) return layout ? layout.worldBounds : null;

    let minX = ringOnly ? Infinity : -90;
    let maxX = ringOnly ? -Infinity : 90;
    let minY = ringOnly ? Infinity : -90;
    let maxY = ringOnly ? -Infinity : 90;
    let found = !ringOnly;

    const expand = (x0, x1, y0, y1) => {
      minX = Math.min(minX, x0);
      maxX = Math.max(maxX, x1);
      minY = Math.min(minY, y0);
      maxY = Math.max(maxY, y1);
      found = true;
    };

    for (const dId of visibility.medallionDomains) {
      const dl = layout.domainLayouts.get(dId);
      if (!dl || (ringOnly && dl.ring !== ringOnly)) continue;
      expand(dl.x - MEDALLION_W / 2 - 20, dl.x + MEDALLION_W / 2 + 20, dl.y - MEDALLION_H / 2 - 20, dl.y + MEDALLION_H / 2 + 20);
    }
    for (const dId of visibility.portalDomains) {
      const dl = layout.domainLayouts.get(dId);
      if (!dl || (ringOnly && dl.ring !== ringOnly)) continue;
      expand(dl.x - PORTAL_W / 2 - 24, dl.x + PORTAL_W / 2 + 24, dl.y - PORTAL_H / 2 - 24, dl.y + PORTAL_H / 2 + 24);
    }
    for (const sId of visibility.visibleSkills) {
      const sl = layout.skillLayouts.get(sId);
      if (!sl || (ringOnly && sl.ring !== ringOnly)) continue;
      expand(sl.x - 58, sl.x + 58, sl.y - 46, sl.y + 64);
    }

    if (!found) {
      return ringOnly && layout.ringBounds[ringOnly] ? layout.ringBounds[ringOnly] : layout.worldBounds;
    }

    // Keep slight symmetric clearance for the atmospheric outer horizon arc label when shown
    if (!ringOnly && visibility.showAtmosphericHorizon && visibility.atmosphericHorizonR) {
      minY = Math.min(minY, -visibility.atmosphericHorizonR - 18);
    }

    return { minX, maxX, minY, maxY };
  }

  function getDomainFocusBounds(domainId) {
    if (!layout || !layout.domainLayouts.has(domainId)) return null;
    const dl = layout.domainLayouts.get(domainId);
    if (viewMode === "frontier" && visibility) {
      if (visibility.portalDomains.has(domainId)) {
        return {
          minX: dl.x - PORTAL_W / 2 - 90,
          maxX: dl.x + PORTAL_W / 2 + 90,
          minY: dl.y - PORTAL_H / 2 - 70,
          maxY: dl.y + PORTAL_H / 2 + 70,
        };
      }
      // Unlocked domain in frontier mode: frame medallion + its currently visible skills
      let minX = dl.x - MEDALLION_W / 2 - 24;
      let maxX = dl.x + MEDALLION_W / 2 + 24;
      let minY = dl.y - MEDALLION_H / 2 - 24;
      let maxY = dl.y + MEDALLION_H / 2 + 24;
      const dSkills = layout.skillsByDomain.get(domainId) || [];
      for (const sk of dSkills) {
        if (!visibility.visibleSkills.has(sk.id)) continue;
        const sl = layout.skillLayouts.get(sk.id);
        if (!sl) continue;
        minX = Math.min(minX, sl.x - 58);
        maxX = Math.max(maxX, sl.x + 58);
        minY = Math.min(minY, sl.y - 46);
        maxY = Math.max(maxY, sl.y + 64);
      }
      return { minX, maxX, minY, maxY };
    }
    return dl;
  }

  function getInitialFocusBounds() {
    if (!layout) return null;
    if (viewMode === "frontier") {
      return computeFrontierBounds();
    }
    const unlockedRings = new Set();
    for (const d of layout.domainsById.values()) {
      if (d.unlocked) unlockedRings.add(d.ring);
    }
    if (unlockedRings.size > 0 && !unlockedRings.has(2) && !unlockedRings.has(3) && layout.ringBounds[1]) {
      return layout.ringBounds[1];
    }
    if (unlockedRings.has(2) && !unlockedRings.has(3) && layout.ringBounds[1] && layout.ringBounds[2]) {
      const b1 = layout.ringBounds[1];
      const b2 = layout.ringBounds[2];
      return {
        minX: Math.min(b1.minX, b2.minX),
        maxX: Math.max(b1.maxX, b2.maxX),
        minY: Math.min(b1.minY, b2.minY),
        maxY: Math.max(b1.maxY, b2.maxY),
      };
    }
    return layout.worldBounds;
  }

  function computeFitTransform(bounds, paddingPx = 64) {
    const w = root.clientWidth || containerEl.clientWidth;
    const h = root.clientHeight || containerEl.clientHeight;
    if (!w || !h || !bounds) return null;

    const hudRect = hudTop.getBoundingClientRect();
    const topPad = Math.max(64, (hudRect.height || 52) + 20);
    const availW = Math.max(120, w - paddingPx * 2);
    const availH = Math.max(120, h - topPad - paddingPx);
    const bw = Math.max(80, bounds.maxX - bounds.minX);
    const bh = Math.max(80, bounds.maxY - bounds.minY);
    const scale = clamp(Math.min(availW / bw, availH / bh), MIN_ZOOM, 1.35);
    const cx = (bounds.minX + bounds.maxX) / 2;
    const cy = (bounds.minY + bounds.maxY) / 2;
    const viewCenterY = topPad + availH / 2;
    return {
      tx: w / 2 - cx * scale,
      ty: viewCenterY - cy * scale,
      scale,
    };
  }

  function fitBounds(bounds, animate = true, paddingPx = 54) {
    const target = computeFitTransform(bounds, paddingPx);
    if (!target) return false;
    hasFittedOnce = true;
    if (animate) {
      animateCamera(target.tx, target.ty, target.scale, 280);
    } else {
      cancelAnim();
      cam = target;
      applyWorldTransform();
    }
    return true;
  }

  function zoomAroundPoint(factor, clientX, clientY, animate = false) {
    const rect = svg.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    const nextScale = clamp(cam.scale * factor, MIN_ZOOM, MAX_ZOOM);
    const ratio = nextScale / cam.scale;
    const nextTx = px - (px - cam.tx) * ratio;
    const nextTy = py - (py - cam.ty) * ratio;
    if (animate) {
      animateCamera(nextTx, nextTy, nextScale, 180);
    } else {
      cancelAnim();
      cam = { tx: nextTx, ty: nextTy, scale: nextScale };
      applyWorldTransform();
    }
  }

  function setViewMode(nextMode, { refit = false } = {}) {
    const normalized = nextMode === "full" ? "full" : "frontier";
    if (normalized === viewMode && visibility) return;
    viewMode = normalized;
    saveViewMode(viewMode);
    hideTooltip();

    if (!layout) {
      updateHudSelection();
      return;
    }

    visibility = computeVisibilityProjection(layout, currentState, viewMode);

    // If switching back to Frontier while filtering a ring with no visible content, clear filter cleanly
    let needsRefit = Boolean(refit);
    if (viewMode === "frontier" && ringFilter !== "all" && !visibility.hasVisibleRing[ringFilter]) {
      ringFilter = "all";
      needsRefit = true;
    }
    if (
      viewMode === "frontier" &&
      focusedDomainId &&
      !visibility.medallionDomains.has(focusedDomainId) &&
      !visibility.portalDomains.has(focusedDomainId)
    ) {
      focusedDomainId = null;
      needsRefit = true;
    }
    if (
      viewMode === "frontier" &&
      selectedSkillId &&
      !visibility.visibleSkills.has(selectedSkillId)
    ) {
      selectedSkillId = null;
    }

    // Re-render HUD & SVG in place — existing nodes NEVER move!
    renderRingPills();
    renderTreeSvg();
    if (searchOpen) renderSearchResults();

    if (needsRefit) {
      if (viewMode === "full") {
        fitBounds(layout.worldBounds, true, 52);
      } else {
        fitBounds(computeFrontierBounds(), true, 48);
      }
    }
  }

  function setRingFilter(nextRing) {
    ringFilter = nextRing;
    focusedDomainId = null;
    selectedSkillId = null;
    hideTooltip();
    updateHudSelection();
    updateIllumination();

    if (!layout) return;
    if (viewMode === "frontier") {
      if (nextRing === "all") {
        fitBounds(computeFrontierBounds(), true, 48);
      } else {
        fitBounds(computeFrontierBounds(nextRing), true, 56);
      }
      return;
    }

    if (nextRing === "all") {
      fitBounds(layout.worldBounds, true, 52);
    } else if (layout.ringBounds[nextRing]) {
      fitBounds(layout.ringBounds[nextRing], true, 56);
    }
  }

  function focusDomain(domainId) {
    if (!layout || !layout.domainLayouts.has(domainId)) return;

    // If target domain is hidden behind the atmospheric Ring 3 horizon, switch to Full Map so it's visible
    if (
      viewMode === "frontier" &&
      visibility &&
      !visibility.medallionDomains.has(domainId) &&
      !visibility.portalDomains.has(domainId)
    ) {
      viewMode = "full";
      saveViewMode(viewMode);
      visibility = computeVisibilityProjection(layout, currentState, viewMode);
      renderRingPills();
      renderTreeSvg();
    }

    focusedDomainId = domainId;
    selectedSkillId = null;
    ringFilter = "all";
    hideTooltip();
    updateHudSelection();
    updateIllumination();
    const bounds = getDomainFocusBounds(domainId);
    if (bounds) fitBounds(bounds, true, 64);
  }

  function focusSkill(skillId) {
    if (!layout || !layout.skillLayouts.has(skillId)) return;
    if (focusRevealTimer) {
      clearTimeout(focusRevealTimer);
      focusRevealTimer = null;
    }

    // If target skill is hidden in Frontier mode, switch to Full Map so the user lands right on it
    if (
      viewMode === "frontier" &&
      visibility &&
      !visibility.visibleSkills.has(skillId)
    ) {
      viewMode = "full";
      saveViewMode(viewMode);
      visibility = computeVisibilityProjection(layout, currentState, viewMode);
      renderRingPills();
      renderTreeSvg();
    }

    const sLayout = layout.skillLayouts.get(skillId);
    if (!sLayout) return;

    ringFilter = "all";
    focusedDomainId = null;
    selectedSkillId = skillId;
    hoveredKey = null;
    hideTooltip();
    updateHudSelection();
    updateIllumination();

    const w = root.clientWidth || containerEl.clientWidth || 800;
    const h = root.clientHeight || containerEl.clientHeight || 600;
    const targetScale = clamp(Math.max(cam.scale, 1.05), 0.95, 1.35);
    const targetTx = w / 2 - sLayout.x * targetScale;
    const targetTy = h * 0.42 - sLayout.y * targetScale;
    animateCamera(targetTx, targetTy, targetScale, 240);

    // Once the camera settles on the skill, smoothly open its anchored card beneath the node
    focusRevealTimer = setTimeout(() => {
      focusRevealTimer = null;
      if (destroyed || selectedSkillId !== skillId) return;
      const rendered = renderedNodes.get(skillId);
      if (rendered && rendered.discEl) {
        showSkillTooltip(
          rendered.layout,
          rendered.discEl,
          Boolean(rendered.isFrontierNext),
          `skill:${skillId}`
        );
      }
    }, 260);
  }

  function resetView() {
    if (focusRevealTimer) {
      clearTimeout(focusRevealTimer);
      focusRevealTimer = null;
    }
    ringFilter = "all";
    focusedDomainId = null;
    selectedSkillId = null;
    hoveredKey = null;
    hideTooltip();
    updateHudSelection();
    updateIllumination();
    if (!layout) return;
    if (viewMode === "frontier") {
      fitBounds(computeFrontierBounds(), true, 48);
    } else {
      fitBounds(layout.worldBounds, true, 52);
    }
  }

  // True unless we can positively see that this tree has zero `ring_breadth` unlock rules.
  // (If the payload carries no domain unlock_rules at all, keep the legacy crest.)
  function treeHasRingBreadthRules() {
    const doms = currentState?.domains || [];
    const skills = currentState?.skills || [];
    const hasBreadth = (rule) => {
      if (!rule || typeof rule !== "object") return false;
      if (rule.type === "ring_breadth") return true;
      return (
        (Array.isArray(rule.all_of) && rule.all_of.some(hasBreadth)) ||
        (Array.isArray(rule.any_of) && rule.any_of.some(hasBreadth))
      );
    };
    if (doms.some((d) => hasBreadth(d.unlock_rules)) || skills.some((s) => hasBreadth(s.unlock_rules))) {
      return true;
    }
    const domainRulesKnown = doms.some((d) => Object.prototype.hasOwnProperty.call(d, "unlock_rules"));
    return !domainRulesKnown;
  }

  function getRing1Breadth() {
    if (!treeHasRingBreadthRules()) return null;
    const rb = currentState?.ring_breadth;
    if (!rb || typeof rb !== "object") return null;
    const r1 = rb["1"] || rb[1];
    if (!r1 || typeof r1 !== "object") return null;
    const total = Number(r1.core_domains_total) || 0;
    if (total <= 0) return null;
    return r1;
  }

  function getRingMetricsSummary(ringNum) {
    if (ringNum === 1) {
      const r1 = getRing1Breadth();
      if (r1) {
        const total = Number(r1.core_domains_total) || 0;
        const at2 = Number(r1.domains_at_2) || 0;
        const perDomain = r1.per_domain && typeof r1.per_domain === "object" ? r1.per_domain : {};
        const domains = (layout?.domainsByRing[1] || []).map((d) => {
          const c2 = Number(perDomain[d.id]?.count_at_2) || 0;
          return { domain: d, countAt2: c2, met: c2 >= 2 };
        });
        return {
          ring: 1,
          name: getRingPillName(currentState, 1),
          title: getRingDisplayTitle(currentState, 1),
          total,
          at2,
          at3: Number(r1.domains_at_3) || 0,
          isBreadth: true,
          isReady: Boolean(r1.roots_ready_2),
          isProven: Boolean(r1.proven_roots_3),
          hasUnlocked: true,
          domains,
        };
      }
    }

    const ringDomains = layout ? layout.domainsByRing[ringNum] || [] : [];
    const total = ringDomains.length;
    let at2 = 0;
    let totalProficient = 0;
    let totalSkills = 0;
    let hasUnlocked = false;
    const domains = ringDomains.map((d) => {
      if (d.unlocked) hasUnlocked = true;
      const skills = layout ? layout.skillsByDomain.get(d.id) || [] : [];
      const countAt2 = skills.filter((s) => Number(s.effective_level || 0) >= 2.0).length;
      const proficient =
        d.stats && typeof d.stats.proficient === "number"
          ? d.stats.proficient
          : skills.filter((s) => Number(s.effective_level || 0) >= 3.0).length;
      const domTotal =
        d.stats && typeof d.stats.total === "number" ? d.stats.total : skills.length;
      totalProficient += proficient;
      totalSkills += domTotal;
      const met = ringNum === 1 ? countAt2 >= 2 : domTotal > 0 && proficient >= domTotal;
      if (countAt2 >= 2) at2 += 1;
      return { domain: d, countAt2, proficient, total: domTotal, met };
    });
    return {
      ring: ringNum,
      name: getRingPillName(currentState, ringNum),
      title: getRingDisplayTitle(currentState, ringNum),
      total,
      at2,
      at3: 0,
      totalProficient,
      totalSkills,
      isBreadth: false,
      isReady: total > 0 && at2 >= total,
      isProven: false,
      hasUnlocked,
      domains,
    };
  }

  function renderRingPills() {
    const activeRings = layout?.activeRings || [];
    const activeSet = new Set(activeRings);
    for (const [r, btn] of ringPillButtons.entries()) {
      if (!activeSet.has(r)) {
        btn.hidden = true;
        btn.innerHTML = "";
      }
    }
    const firstActiveRing = activeRings.length > 0 ? activeRings[0] : 1;
    for (const r of activeRings) {
      const btn = ensureRingPillButton(r);
      if (!layout || (layout.domainsByRing[r] || []).length === 0) {
        btn.hidden = true;
        btn.innerHTML = "";
        continue;
      }

      const info = getRingMetricsSummary(r);
      // Lowest active ring (normally Ring 1) always shows; outer rings appear once unlocked or when Full Map (Globe) is active
      const shouldShow = r === firstActiveRing || info.hasUnlocked || viewMode === "full";
      btn.hidden = !shouldShow;
      if (!shouldShow) continue;

      btn.classList.toggle("is-ready", info.isReady);
      btn.classList.toggle("is-proven", info.isProven);
      btn.innerHTML = "";

      if (r === 1 && info.isBreadth) {
        const labelText = info.isReady ? `★ ${info.name} Ready` : info.name;
        btn.append(
          el("span", { class: "lc-tree-ring-pill-label" }, labelText),
          el("span", { class: "lc-tree-ring-pill-count" }, `${info.at2}/${info.total}`)
        );
        const pips = el("span", { class: "lc-tree-roots-pips", "aria-hidden": "true" });
        for (let i = 0; i < info.total; i++) {
          pips.appendChild(
            el("span", { class: `lc-tree-roots-pip${i < info.at2 ? " is-filled" : ""}` })
          );
        }
        btn.appendChild(pips);
        btn.setAttribute(
          "aria-label",
          `Focus ${info.name} ring (${info.at2} of ${info.total} domains 2+ Ready)`
        );
      } else {
        btn.append(
          el("span", { class: "lc-tree-ring-pill-label" }, info.name),
          el("span", { class: "lc-tree-ring-pill-count" }, `${info.at2}/${info.total}`)
        );
        btn.setAttribute(
          "aria-label",
          `Focus ${info.name} ring (${info.at2} of ${info.total} domains 2+ Ready)`
        );
      }
    }
    updateHudSelection();
  }

  function updateHudSelection() {
    root.classList.toggle("lc-tree-mode--frontier", viewMode === "frontier");
    root.classList.toggle("lc-tree-mode--full", viewMode === "full");

    const isFull = viewMode === "full";
    btnFullMap.classList.toggle("is-active", isFull);
    btnFullMap.setAttribute("aria-pressed", isFull ? "true" : "false");
    btnFullMap.setAttribute(
      "title",
      isFull ? "Return to active frontier" : "Show full map (all rings)"
    );
    btnFullMap.setAttribute(
      "aria-label",
      isFull ? "Return to active frontier" : "Show full map (all rings)"
    );

    btnFit.setAttribute("title", isFull ? "Fit all skills" : "Fit active frontier");
    btnFit.setAttribute("aria-label", isFull ? "Fit all skills" : "Fit active frontier");

    for (const [r, btn] of ringPillButtons.entries()) {
      const active = ringFilter === r && !focusedDomainId;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    }
  }

  function openSearch() {
    if (searchOpen) {
      searchInput.focus();
      return;
    }
    searchOpen = true;
    searchHighlightedIdx = -1;
    hideTooltip();
    searchWrap.classList.add("is-open");
    btnSearchToggle.setAttribute("aria-expanded", "true");
    renderSearchResults();
    setTimeout(() => {
      if (searchOpen && !destroyed) searchInput.focus();
    }, 30);
  }

  function closeSearch() {
    if (!searchOpen) return;
    searchOpen = false;
    searchHighlightedIdx = -1;
    searchInput.value = "";
    searchWrap.classList.remove("is-open");
    btnSearchToggle.setAttribute("aria-expanded", "false");
    searchInput.blur();
  }

  function activateSearchItem(item) {
    if (!item) return;
    closeSearch();
    if (item.type === "domain") {
      focusDomain(item.id);
    } else if (item.type === "skill") {
      focusSkill(item.id);
    }
  }

  function updateSearchHighlight() {
    const btns = searchResultsEl.querySelectorAll(".lc-tree-search-item");
    btns.forEach((b, idx) => {
      const isHighlighted = idx === searchHighlightedIdx;
      b.classList.toggle("is-highlighted", isHighlighted);
      b.setAttribute("aria-selected", isHighlighted ? "true" : "false");
      if (isHighlighted) {
        b.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function renderSearchResults() {
    searchResultsEl.innerHTML = "";
    currentSearchItems = [];
    searchHighlightedIdx = -1;

    if (!layout) {
      searchResultsEl.appendChild(el("div", { class: "lc-tree-search-empty" }, "Loading map…"));
      return;
    }

    const rawQ = String(searchInput.value || "").trim().toLowerCase();
    const activeRings = layout.activeRings || [];
    const allDomains = activeRings.flatMap((r) => layout.domainsByRing[r] || []);

    const ringNames = {};
    for (const r of activeRings) {
      ringNames[r] = getRingPillName(currentState, r);
    }

    if (!rawQ) {
      // Default view before typing (Option A): unlocked domains in Frontier, all domains in Full Map
      const listDomains =
        viewMode === "full" ? allDomains : allDomains.filter((d) => d.unlocked);
      if (listDomains.length === 0) {
        searchResultsEl.appendChild(
          el("div", { class: "lc-tree-search-empty" }, "No unlocked domains yet.")
        );
        return;
      }

      searchResultsEl.appendChild(
        el(
          "div",
          { class: "lc-tree-search-section" },
          viewMode === "full" ? "All Domains" : "Active Domains"
        )
      );

      for (const d of listDomains) {
        const stats = d.stats || {};
        const total = Number(stats.total) || (layout.skillsByDomain.get(d.id) || []).length;
        const prof = Number(stats.proficient) || 0;
        const item = { type: "domain", id: d.id };
        const idx = currentSearchItems.length;
        currentSearchItems.push(item);

        const row = el("button", {
          type: "button",
          role: "option",
          class: `lc-tree-search-item${d.unlocked ? "" : " is-locked"}`,
        });
        const main = el("div", { class: "lc-tree-search-item-main" });
        main.append(
          el("span", { class: "lc-tree-search-item-title" }, d.unlocked ? d.name : `🔒 ${d.name}`),
          el("span", { class: "lc-tree-search-item-sub" }, `Ring ${d.ring} · ${ringNames[d.ring] || ""}`)
        );
        row.append(
          main,
          el(
            "span",
            { class: `lc-tree-search-item-meta${prof > 0 && prof >= total ? " is-proficient" : ""}` },
            `${prof}/${total}`
          )
        );
        row.addEventListener("pointerenter", () => {
          searchHighlightedIdx = idx;
          updateSearchHighlight();
        });
        row.addEventListener("click", (e) => {
          e.stopPropagation();
          activateSearchItem(item);
        });
        searchResultsEl.appendChild(row);
      }
      return;
    }

    // Active query: match BOTH domains and skills across all rings
    const tokens = rawQ.split(/\s+/).filter(Boolean);
    const matchesText = (haystack) => {
      const lower = String(haystack || "").toLowerCase();
      return tokens.every((t) => lower.includes(t));
    };

    const matchedDomains = allDomains
      .filter((d) => matchesText(`${d.name} ${d.short_name || ""} ${d.description || ""}`))
      .sort((a, b) => Number(b.unlocked) - Number(a.unlocked) || a.ring - b.ring);

    const allSkills = Array.from(layout.skillsById.values());
    const matchedSkills = allSkills
      .filter((s) => {
        const dom = layout.domainsById.get(s.domain_id);
        return matchesText(`${s.name} ${s.summary || ""} ${dom ? dom.name : ""}`);
      })
      .sort((a, b) => {
        const aUnlocked = a.status !== "locked" ? 1 : 0;
        const bUnlocked = b.status !== "locked" ? 1 : 0;
        if (bUnlocked !== aUnlocked) return bUnlocked - aUnlocked;
        const aNameHit = String(a.name || "").toLowerCase().includes(rawQ) ? 1 : 0;
        const bNameHit = String(b.name || "").toLowerCase().includes(rawQ) ? 1 : 0;
        return bNameHit - aNameHit;
      })
      .slice(0, 18);

    if (matchedDomains.length === 0 && matchedSkills.length === 0) {
      searchResultsEl.appendChild(
        el("div", { class: "lc-tree-search-empty" }, `No domains or skills matching “${searchInput.value.trim()}”`)
      );
      return;
    }

    if (matchedDomains.length > 0) {
      searchResultsEl.appendChild(el("div", { class: "lc-tree-search-section" }, "Domains"));
      for (const d of matchedDomains) {
        const stats = d.stats || {};
        const total = Number(stats.total) || (layout.skillsByDomain.get(d.id) || []).length;
        const prof = Number(stats.proficient) || 0;
        const item = { type: "domain", id: d.id };
        const idx = currentSearchItems.length;
        currentSearchItems.push(item);

        const row = el("button", {
          type: "button",
          role: "option",
          class: `lc-tree-search-item${d.unlocked ? "" : " is-locked"}`,
        });
        const main = el("div", { class: "lc-tree-search-item-main" });
        main.append(
          el("span", { class: "lc-tree-search-item-title" }, d.unlocked ? d.name : `🔒 ${d.name}`),
          el("span", { class: "lc-tree-search-item-sub" }, `Ring ${d.ring} · ${ringNames[d.ring] || ""}`)
        );
        row.append(main, el("span", { class: "lc-tree-search-item-meta" }, `${prof}/${total}`));
        row.addEventListener("pointerenter", () => {
          searchHighlightedIdx = idx;
          updateSearchHighlight();
        });
        row.addEventListener("click", (e) => {
          e.stopPropagation();
          activateSearchItem(item);
        });
        searchResultsEl.appendChild(row);
      }
    }

    if (matchedSkills.length > 0) {
      searchResultsEl.appendChild(el("div", { class: "lc-tree-search-section" }, "Skills"));
      for (const s of matchedSkills) {
        const dom = layout.domainsById.get(s.domain_id);
        const isLocked = s.status === "locked";
        const lvl = Number(s.effective_level || 0);
        const item = { type: "skill", id: s.id };
        const idx = currentSearchItems.length;
        currentSearchItems.push(item);

        const row = el("button", {
          type: "button",
          role: "option",
          class: `lc-tree-search-item${isLocked ? " is-locked" : ""}`,
        });
        const main = el("div", { class: "lc-tree-search-item-main" });
        main.append(
          el("span", { class: "lc-tree-search-item-title" }, isLocked ? `🔒 ${s.name}` : s.name),
          el("span", { class: "lc-tree-search-item-sub" }, dom ? dom.name : s.domain_id)
        );
        const metaText = isLocked
          ? "Locked"
          : s.status === "locked_suspended"
            ? `Paused ${formatLevel(s.achieved_level)}`
            : lvl >= 4.0
              ? "4.0 ★"
              : formatLevel(lvl);
        row.append(
          main,
          el(
            "span",
            { class: `lc-tree-search-item-meta${!isLocked && lvl >= 3.0 ? " is-proficient" : ""}` },
            metaText
          )
        );
        row.addEventListener("pointerenter", () => {
          searchHighlightedIdx = idx;
          updateSearchHighlight();
        });
        row.addEventListener("click", (e) => {
          e.stopPropagation();
          activateSearchItem(item);
        });
        searchResultsEl.appendChild(row);
      }
    }
  }

  function renderTreeSvg() {
    defsEl.innerHTML = "";
    guidesLayer.innerHTML = "";
    edgesLayer.innerHTML = "";
    domainsLayer.innerHTML = "";
    nodesLayer.innerHTML = "";
    renderedEdges = [];
    renderedNodes = new Map();
    renderedDomains = new Map();

    if (!layout || !visibility || layout.domainsById.size === 0) {
      emptyEl.classList.add("is-visible");
      return;
    }
    emptyEl.classList.remove("is-visible");

    const isFrontier = viewMode === "frontier";
    const isDayOne = !(currentState?.skills || []).some((s) => Number(s.effective_level || 0) > 0);

    // 1. Guides & Ring Labels
    for (const r of layout.activeRings || []) {
      const m = layout.ringMetrics[r];
      if (!m || !m.hasDomains) continue;

      if (
        isFrontier &&
        visibility.showAtmosphericHorizon &&
        r === visibility.atmosphericHorizonRing
      ) {
        // Render soft atmospheric outer horizon instead of full hidden ring skeleton
        const horizonR = visibility.atmosphericHorizonR || m.medallionR;
        guidesLayer.appendChild(
          svgEl("circle", {
            class: "lc-tree-horizon-ring",
            cx: 0,
            cy: 0,
            r: horizonR,
          })
        );
        guidesLayer.appendChild(
          svgEl("circle", {
            class: "lc-tree-horizon-ring lc-tree-horizon-ring--outer",
            cx: 0,
            cy: 0,
            r: horizonR + 18,
          })
        );

        const arcId = `lc-horizon-arc-${instanceId}`;
        const labelR = horizonR + 14;
        // Top arc from left (-150 deg) clockwise to right (-30 deg) for upright readable curved text
        const startAng = (-Math.PI * 5) / 6;
        const endAng = -Math.PI / 6;
        const ax1 = Math.cos(startAng) * labelR;
        const ay1 = Math.sin(startAng) * labelR;
        const ax2 = Math.cos(endAng) * labelR;
        const ay2 = Math.sin(endAng) * labelR;
        defsEl.appendChild(
          svgEl("path", {
            id: arcId,
            d: `M ${ax1.toFixed(1)} ${ay1.toFixed(1)} A ${labelR.toFixed(1)} ${labelR.toFixed(1)} 0 0 1 ${ax2.toFixed(1)} ${ay2.toFixed(1)}`,
          })
        );
        const arcText = svgEl("text", { class: "lc-tree-horizon-label" });
        const tp = svgEl(
          "textPath",
          {
            href: `#${arcId}`,
            startOffset: "50%",
            "text-anchor": "middle",
          },
          getRingHorizonLabel(currentState).toUpperCase()
        );
        arcText.appendChild(tp);
        guidesLayer.appendChild(arcText);
        continue;
      }

      const ringHasUnlocked = layout.domainsByRing[r].some((d) =>
        visibility.medallionDomains.has(d.id)
      );
      const ringHasPortal = layout.domainsByRing[r].some((d) =>
        visibility.portalDomains.has(d.id)
      );
      if (isFrontier && !ringHasUnlocked && !ringHasPortal) continue;

      guidesLayer.appendChild(
        svgEl("circle", {
          class: `lc-tree-orbit${isFrontier && !ringHasUnlocked ? " lc-tree-orbit--portal-ring" : ""}`,
          cx: 0,
          cy: 0,
          r: m.medallionR,
        })
      );

      // Only draw outer skill boundary & sector dividers when this ring actually shows internal skills
      if (!isFrontier || ringHasUnlocked) {
        guidesLayer.appendChild(
          svgEl("circle", {
            class: "lc-tree-orbit lc-tree-orbit--boundary",
            cx: 0,
            cy: 0,
            r: m.skillEndR + 28,
          })
        );
      }

      const ringLabel = getRingOrbitTitle(currentState, r);
      guidesLayer.appendChild(
        svgEl("text", { class: "lc-tree-ring-label", x: 0, y: -m.labelR }, ringLabel)
      );

      if ((!isFrontier || ringHasUnlocked) && layout.domainsByRing[r].length > 1) {
        for (const d of layout.domainsByRing[r]) {
          if (isFrontier && !visibility.medallionDomains.has(d.id)) continue;
          const dl = layout.domainLayouts.get(d.id);
          if (!dl) continue;
          const ang = dl.thetaStart;
          guidesLayer.appendChild(
            svgEl("line", {
              class: "lc-tree-sector-divider",
              x1: Math.cos(ang) * (m.medallionR - 18),
              y1: Math.sin(ang) * (m.medallionR - 18),
              x2: Math.cos(ang) * (m.skillEndR + 24),
              y2: Math.sin(ang) * (m.skillEndR + 24),
            })
          );
        }
      }
    }

    // Center Compass / Astrolabe Core Crest & spokes to Ring 1
    const coreG = svgEl("g", { class: "lc-tree-core" });
    coreG.append(
      svgEl("circle", { class: "lc-tree-core-ring-outer", cx: 0, cy: 0, r: 62 }),
      svgEl("circle", { class: "lc-tree-core-ring", cx: 0, cy: 0, r: 52 })
    );
    for (let deg = 0; deg < 360; deg += 30) {
      const rad = (deg * Math.PI) / 180;
      const isCardinal = deg % 90 === 0;
      const rIn = 62;
      const rOut = isCardinal ? 71 : 66;
      coreG.appendChild(
        svgEl("line", {
          class: isCardinal
            ? "lc-tree-compass-tick lc-tree-compass-tick--cardinal"
            : "lc-tree-compass-tick",
          x1: (Math.cos(rad) * rIn).toFixed(1),
          y1: (Math.sin(rad) * rIn).toFixed(1),
          x2: (Math.cos(rad) * rOut).toFixed(1),
          y2: (Math.sin(rad) * rOut).toFixed(1),
        })
      );
    }
    const visibleTrees = (currentState?.trees || []).filter((t) => t.visible !== false);
    const activeTree =
      visibleTrees.find((t) => t.id === currentState?.active_tree_id) ||
      visibleTrees[0] ||
      (currentState?.trees || [])[0] ||
      null;
    const coreLabel = activeTree ? activeTree.name : "";
    coreG.append(svgEl("text", { class: "lc-tree-core-level", x: 0, y: 4 }, "CORE"));
    if (coreLabel) {
      coreG.appendChild(
        svgEl("text", { class: "lc-tree-core-rank", x: 0, y: 22 }, truncateText(String(coreLabel).toUpperCase(), 16))
      );
    }
    const innerRing = layout.activeRings && layout.activeRings.length > 0 ? layout.activeRings[0] : 1;
    for (const d of layout.domainsByRing[innerRing] || []) {
      const dl = layout.domainLayouts.get(d.id);
      if (!dl) continue;
      const dist = Math.hypot(dl.x, dl.y) || 1;
      coreG.appendChild(
        svgEl("line", {
          class: "lc-tree-core-spoke",
          x1: (dl.x / dist) * 62,
          y1: (dl.y / dist) * 62,
          x2: (dl.x / dist) * (dist - 30),
          y2: (dl.y / dist) * (dist - 30),
        })
      );
    }
    guidesLayer.appendChild(coreG);

    // 2. Visible Prerequisite Edges (zero edges to hidden nodes!)
    for (const edge of visibility.visibleEdges) {
      const dStr = buildEdgePath(edge);
      if (!dStr) continue;
      const cls = [
        "lc-edge",
        edge.isCross ? "lc-edge--cross" : "",
        edge.targetLocked ? "lc-edge--locked" : "",
        edge.satisfied ? "lc-edge--satisfied" : "",
        edge.isFrontierNext ? "lc-edge--frontier-next" : "",
        edge.isPortalBridge ? "lc-edge--portal" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const path = svgEl("path", { class: cls, d: dStr });
      edgesLayer.appendChild(path);
      renderedEdges.push({ edge, el: path });
    }

    // 3. Domain Header Medallions (unlocked domains in frontier, all domains in full)
    for (const domainId of visibility.medallionDomains) {
      const dLayout = layout.domainLayouts.get(domainId);
      if (!dLayout) continue;
      const d = dLayout.domain;
      const isBlooming = bloomDomainIds.has(d.id);

      const hasDomainBadge = Boolean(d.badge_earned);
      const isIndivDomain = isIndividualTrack(d);

      const g = svgEl("g", {
        class: [
          "lc-domain-medallion",
          d.unlocked ? "lc-domain-medallion--unlocked" : "lc-domain-medallion--locked",
          hasDomainBadge ? "lc-domain-medallion--badge-earned" : "",
          isIndivDomain ? "lc-domain-medallion--individual" : "",
          isBlooming ? "lc-domain--bloom" : "",
        ]
          .filter(Boolean)
          .join(" "),
        transform: `translate(${dLayout.x.toFixed(1)} ${dLayout.y.toFixed(1)})`,
        tabindex: "0",
        role: "button",
        "aria-label": `${d.name}, ${hasDomainBadge ? "domain badge earned" : d.unlocked ? "unlocked" : "locked"}${isIndivDomain ? ", individual private track" : ""}`,
      });

      const halfW = MEDALLION_W / 2;
      const halfH = MEDALLION_H / 2;

      if (isBlooming) {
        g.appendChild(
          svgEl("rect", {
            class: "lc-domain-bloom-ring",
            x: -halfW - 6,
            y: -halfH - 6,
            width: MEDALLION_W + 12,
            height: MEDALLION_H + 12,
            rx: 12,
          })
        );
      }

      const bgRect = svgEl("rect", {
        class: "lc-domain-bg",
        x: -halfW,
        y: -halfH,
        width: MEDALLION_W,
        height: MEDALLION_H,
        rx: 8,
      });
      g.appendChild(bgRect);

      // Domain icon or earned compass-notched Domain Badge crest on left
      const domainPaths = getDomainIconPaths(d.icon, d.id, d.badge_icon);
      if (hasDomainBadge) {
        const crestCx = -halfW + 23;
        const crestG = svgEl("g", { class: "lc-domain-badge-crest" });
        crestG.appendChild(svgEl("circle", { class: "lc-domain-badge-disc", cx: crestCx, cy: -1, r: 15.5 }));
        crestG.appendChild(svgEl("circle", { class: "lc-domain-badge-inner", cx: crestCx, cy: -1, r: 12.6 }));
        for (let i = 0; i < 8; i++) {
          const ang = (i * Math.PI) / 4;
          const r1 = i % 2 === 0 ? 12.8 : 13.7;
          const r2 = 15.3;
          crestG.appendChild(
            svgEl("line", {
              class: "lc-domain-badge-tick",
              x1: (crestCx + Math.cos(ang) * r1).toFixed(2),
              y1: (-1 + Math.sin(ang) * r1).toFixed(2),
              x2: (crestCx + Math.cos(ang) * r2).toFixed(2),
              y2: (-1 + Math.sin(ang) * r2).toFixed(2),
            })
          );
        }
        appendBadgeGlyphToGroup(crestG, domainPaths, {
          cx: crestCx,
          cy: -1,
          scale: 0.7,
          strokeWidth: 2.1,
          className: "lc-domain-badge-icon",
        });
        g.appendChild(crestG);
      } else {
        appendBadgeGlyphToGroup(g, domainPaths, {
          cx: -halfW + 10 + 12 * 0.92,
          cy: -12 + 12 * 0.92,
          scale: 0.92,
          strokeWidth: 1.9,
          className: "lc-domain-icon",
        });
      }

      // Title & Stats
      const label = d.short_name || d.name || d.id;
      const stats = d.stats || {};
      const total = Number(stats.total) || 0;
      const prof = Number(stats.proficient) || 0;
      const mastered = Number(stats.mastered) || 0;
      const pct = total > 0 ? clamp(prof / total, 0, 1) : 0;

      const textX = hasDomainBadge ? -halfW + 44 : -halfW + 38;
      g.appendChild(
        svgEl("text", { class: "lc-domain-title", x: textX, y: -3 }, truncateText(label, hasDomainBadge ? 15 : 16))
      );
      const metaLabel = d.unlocked
        ? hasDomainBadge
          ? `Complete · ${prof}/${total}${mastered > 0 ? ` · ${mastered} adv` : ""}`
          : `${prof}/${total}${mastered > 0 ? ` · ${mastered} adv` : ""}`
        : "LOCKED";
      g.appendChild(svgEl("text", { class: "lc-domain-meta", x: textX, y: 13 }, metaLabel));

      // Progress bar along bottom of medallion
      const barW = MEDALLION_W - 20;
      g.appendChild(
        svgEl("rect", {
          class: "lc-domain-progress-track",
          x: -halfW + 10,
          y: halfH - 6,
          width: barW,
          height: 3,
          rx: 1.5,
        })
      );
      if (pct > 0) {
        g.appendChild(
          svgEl("rect", {
            class: "lc-domain-progress-fill",
            x: -halfW + 10,
            y: halfH - 6,
            width: Math.max(4, barW * pct),
            height: 3,
            rx: 1.5,
          })
        );
      }

      if (isIndivDomain) {
        g.appendChild(buildIndividualTrackGlyph(halfW - 4, -halfH + 4));
      }

      // Medallion interactions
      const key = `domain:${d.id}`;
      g.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "mouse") {
          hoveredKey = key;
          updateIllumination();
          scheduleShowTooltip(() => showDomainTooltip(dLayout, bgRect, key));
        }
      });
      g.addEventListener("pointerleave", (e) => {
        if (e.pointerType === "mouse") {
          if (hoverShowTimer) {
            clearTimeout(hoverShowTimer);
            hoverShowTimer = null;
          }
          if (hoveredKey === key) {
            hoveredKey = null;
            updateIllumination();
            scheduleHideTooltip();
          }
        }
      });
      g.addEventListener("click", (e) => {
        e.stopPropagation();
        if (Date.now() < suppressClickUntil) return;
        focusDomain(d.id);
        cb.onSelectDomain?.(d.id);
      });
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          focusDomain(d.id);
          cb.onSelectDomain?.(d.id);
        }
      });

      domainsLayer.appendChild(g);
      renderedDomains.set(d.id, { layout: dLayout, el: g, isPortal: false });
    }

    // 3b. Collapsed Domain Portals (Hinted Horizon in Frontier mode)
    for (const domainId of visibility.portalDomains) {
      const dLayout = layout.domainLayouts.get(domainId);
      if (!dLayout) continue;
      const d = dLayout.domain;
      const isBlooming = bloomDomainIds.has(d.id);
      const isIndivPortal = isIndividualTrack(d);
      const hasSuspended = (visibility.suspendedCountByDomain.get(d.id) || 0) > 0;
      const teaser = formatPortalTeaser(d, getRingPillName(currentState, 1));
      const shortName = truncateText(d.short_name || d.name || d.id, 17);

      const g = svgEl("g", {
        class: [
          "lc-domain-medallion",
          "lc-domain-portal",
          isBlooming ? "lc-domain--bloom" : "",
          isIndivPortal ? "lc-domain-portal--individual" : "",
          hasSuspended ? "lc-domain-portal--suspended" : "",
        ]
          .filter(Boolean)
          .join(" "),
        transform: `translate(${dLayout.x.toFixed(1)} ${dLayout.y.toFixed(1)})`,
        tabindex: "0",
        role: "button",
        "aria-label": `${d.name} portal, locked. Unlock via: ${teaser}${isIndivPortal ? ", individual private track" : ""}`,
      });

      const halfW = PORTAL_W / 2;
      const halfH = PORTAL_H / 2;

      // Generous >= 68px touch hit area
      g.appendChild(
        svgEl("rect", {
          class: "lc-portal-hit",
          x: -halfW - 8,
          y: -Math.max(halfH + 8, 34),
          width: PORTAL_W + 16,
          height: Math.max(PORTAL_H + 16, 68),
          rx: 28,
        })
      );

      if (isBlooming) {
        g.appendChild(
          svgEl("rect", {
            class: "lc-domain-bloom-ring",
            x: -halfW - 6,
            y: -halfH - 6,
            width: PORTAL_W + 12,
            height: PORTAL_H + 12,
            rx: 32,
          })
        );
      }

      // Portal shell pill
      const portalBg = svgEl("rect", {
        class: "lc-portal-bg",
        x: -halfW,
        y: -halfH,
        width: PORTAL_W,
        height: PORTAL_H,
        rx: 27,
      });
      g.appendChild(portalBg);

      // Left circular emblem crest with accent dashed ring
      const crestCx = -halfW + 27;
      g.appendChild(
        svgEl("circle", {
          class: "lc-portal-crest-halo",
          cx: crestCx,
          cy: 0,
          r: 20,
        })
      );
      g.appendChild(
        svgEl("circle", {
          class: "lc-portal-crest",
          cx: crestCx,
          cy: 0,
          r: 16,
        })
      );

      appendBadgeGlyphToGroup(g, getDomainIconPaths(d.icon, d.id, d.badge_icon), {
        cx: crestCx,
        cy: 0,
        scale: 0.79,
        strokeWidth: 2,
        className: "lc-portal-icon",
      });

      // Short name + 1-line unlock teaser
      const textX = -halfW + 54;
      g.appendChild(
        svgEl("text", { class: "lc-portal-title", x: textX, y: -4 }, shortName)
      );
      g.appendChild(
        svgEl("text", { class: "lc-portal-teaser", x: textX, y: 12 }, teaser)
      );

      if (isIndivPortal) {
        g.appendChild(buildIndividualTrackGlyph(halfW - 10, -halfH + 6));
      }

      const key = `domain:${d.id}`;
      g.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "mouse") {
          hoveredKey = key;
          updateIllumination();
          scheduleShowTooltip(() => showDomainTooltip(dLayout, portalBg, key));
        }
      });
      g.addEventListener("pointerleave", (e) => {
        if (e.pointerType === "mouse") {
          if (hoverShowTimer) {
            clearTimeout(hoverShowTimer);
            hoverShowTimer = null;
          }
          if (hoveredKey === key) {
            hoveredKey = null;
            updateIllumination();
            scheduleHideTooltip();
          }
        }
      });
      g.addEventListener("click", (e) => {
        e.stopPropagation();
        if (Date.now() < suppressClickUntil) return;
        hideTooltip();
        focusDomain(d.id);
        cb.onSelectDomain?.(d.id);
      });
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          hideTooltip();
          focusDomain(d.id);
          cb.onSelectDomain?.(d.id);
        }
      });

      domainsLayer.appendChild(g);
      renderedDomains.set(d.id, { layout: dLayout, el: g, isPortal: true });
    }

    // 4. Visible Skill Nodes
    const circ = 2 * Math.PI * NODE_R;
    for (const skillId of visibility.visibleSkills) {
      const sLayout = layout.skillLayouts.get(skillId);
      if (!sLayout) continue;
      const s = sLayout.skill;
      const lvl = s.effective_level;
      const ach = s.achieved_level;
      const isFrontierNext = visibility.frontierNextSkills.has(s.id);
      const isBlooming = bloomSkillIds.has(s.id);

      let stateClass = "lc-node--locked";
      if (s.status === "locked_suspended") {
        stateClass = "lc-node--suspended";
      } else if (s.status === "unlocked" || s.status === "mastered") {
        if (lvl >= 4.0) stateClass = "lc-node--mastered";
        else if (lvl >= 3.0) stateClass = "lc-node--proficient";
        else if (lvl >= 2.0) stateClass = "lc-node--foundational";
        else if (lvl > 0) stateClass = "lc-node--progress";
        else stateClass = "lc-node--available";
      }

      const reqPending = s.approval && s.approval.pending_request ? s.approval.pending_request : null;
      const reqTarget = reqPending ? clamp(Number(reqPending.target_level || 0), 0, 4.0) : 0;
      const quizProp = clamp(Number(s.pending_proposed_level || 0), 0, 2.0);
      const maxPending = Math.max(reqTarget, quizProp);
      const pendingProposed =
        s.status !== "locked_suspended" && maxPending > lvl ? maxPending : 0;

      const isDayOneWelcome =
        isDayOne &&
        sLayout.ring === 1 &&
        stateClass === "lc-node--available" &&
        pendingProposed <= 0;
      const isStarterRoot =
        isDayOneWelcome &&
        (Number(s.order) === 1 || (layout.intraParents.get(s.id) || []).length === 0);

      const isIndivSkill = isIndividualTrack(s);
      const classes = [
        "lc-node",
        stateClass,
        isFrontierNext ? "lc-node--frontier-next" : "",
        isDayOneWelcome ? "lc-node--day1-welcome" : "",
        isStarterRoot ? "lc-node--starter-root" : "",
        isBlooming ? "lc-node--bloom" : "",
        s.is_active ? "lc-node--active" : "",
        pendingProposed > 0 ? "lc-node--proposed" : "",
        s.pending_peer_endorsement ? "lc-node--pending-peer" : "",
        isIndivSkill ? "lc-node--individual" : "",
      ]
        .filter(Boolean)
        .join(" ");

      const g = svgEl("g", {
        class: classes,
        transform: `translate(${sLayout.x.toFixed(1)} ${sLayout.y.toFixed(1)})`,
        tabindex: "0",
        role: "button",
        "aria-label": buildSkillAriaLabel(s, isFrontierNext),
      });

      // Invisible >= 68px diameter touch target (stays stationary on hover to prevent jitter)
      g.appendChild(svgEl("circle", { class: "lc-node-hit", r: HIT_R }));

      // Visual node emblem group (smooth radial pop on hover/select)
      const visualG = svgEl("g", { class: "lc-node-visual" });
      visualG.appendChild(svgEl("circle", { class: "lc-node-hover-halo", r: NODE_R + 7 }));

      // Day 1 gentle welcoming halo for unlocked Ring 1 root skills
      if (isDayOneWelcome) {
        visualG.appendChild(svgEl("circle", { class: "lc-node-welcome-halo", r: NODE_R + 5 }));
      }

      // Session unlock bloom ring
      if (isBlooming) {
        visualG.appendChild(svgEl("circle", { class: "lc-node-bloom-ring", r: NODE_R + 9 }));
      }

      // Active / Working On beacon
      if (s.is_active) {
        visualG.appendChild(svgEl("circle", { class: "lc-node-active-ring", r: NODE_R + 5.5 }));
      }

      // Proficient / Mastered outer rings
      if (stateClass === "lc-node--proficient") {
        visualG.appendChild(svgEl("circle", { class: "lc-node-outer-ring", r: NODE_R + 3.5 }));
      } else if (stateClass === "lc-node--mastered") {
        visualG.appendChild(svgEl("circle", { class: "lc-node-master-ring", r: NODE_R + 4.5 }));
      }

      // Main disc (anchor element for the slide-out drawer)
      const discEl = svgEl("circle", { class: "lc-node-disc", r: NODE_R });
      visualG.appendChild(discEl);

      // National Park stamp inner ring for earned badges (3.0+ solid, 4.0 gold)
      if (stateClass === "lc-node--proficient" || stateClass === "lc-node--mastered") {
        visualG.appendChild(svgEl("circle", { class: "lc-node-stamp-ring", r: NODE_R - 3.6 }));
      }
      if (stateClass === "lc-node--mastered") {
        visualG.appendChild(
          svgEl("path", {
            class: "lc-node-gold-sheen",
            d: "M -13.5 -11.5 A 18.4 18.4 0 0 1 10.5 -15.2",
          })
        );
      }

      // Radial progress arc for early In Progress (0.5 - 1.5)
      if (stateClass === "lc-node--progress") {
        const ratio = clamp(lvl / 4.0, 0.05, 1);
        visualG.appendChild(
          svgEl("circle", {
            class: "lc-node-progress-arc",
            r: NODE_R,
            transform: "rotate(-90)",
            "stroke-dasharray": `${(circ * ratio).toFixed(2)} ${circ.toFixed(2)}`,
          })
        );
      }

      // Dotted amber rim arc for proposed Level Check or pending Sign-off Request awaiting confirmation
      if (pendingProposed > lvl) {
        const startRatio = lvl > 0 ? clamp(lvl / 4.0 + 0.025, 0, 0.98) : 0;
        const maxRatio = pendingProposed > 2.0 ? 0.9999 : 0.5;
        const endRatio = clamp(pendingProposed / 4.0, startRatio, maxRatio);
        const arcD = buildRimArcPath(NODE_R, startRatio, endRatio);
        if (arcD) {
          visualG.appendChild(svgEl("path", { class: "lc-node-proposed-arc", d: arcD }));
        }
      }

      // Inner emblem, badge SVG, or numeric level
      const isBadgeNode =
        stateClass === "lc-node--foundational" ||
        stateClass === "lc-node--proficient" ||
        stateClass === "lc-node--mastered";

      if (stateClass === "lc-node--locked") {
        if (isFrontierNext) {
          // Muted next-step hollow diamond silhouette instead of heavy padlock
          visualG.appendChild(
            svgEl("path", {
              class: "lc-node-glyph lc-node-glyph--next",
              d: "M 0 -5.5 L 4.5 0 L 0 5.5 L -4.5 0 Z",
            })
          );
        } else {
          visualG.appendChild(
            svgEl("path", {
              class: "lc-node-glyph",
              d: "M -4 -1 V -4 A 4 4 0 0 1 4 -4 V -1 M -6 -1 H 6 V 7 H -6 Z",
            })
          );
        }
      } else if (stateClass === "lc-node--available") {
        visualG.appendChild(
          svgEl("path", {
            class: "lc-node-glyph",
            d: "M 0 -6 L 4.5 0 L 0 6 L -4.5 0 Z",
          })
        );
      } else if (stateClass === "lc-node--suspended") {
        visualG.appendChild(svgEl("text", { class: "lc-node-level-text", x: 0, y: 0 }, formatLevel(ach)));
        // Pause emblem at bottom-right
        visualG.appendChild(svgEl("circle", { class: "lc-node-pause-badge", cx: 16, cy: 15, r: 7 }));
        visualG.appendChild(
          svgEl("path", {
            d: "M 14.2 12 V 18 M 17.8 12 V 18",
            stroke: "var(--bg-canvas)",
            "stroke-width": 1.8,
            "stroke-linecap": "round",
          })
        );
      } else if (isBadgeNode) {
        const badgePaths = getSkillBadgePaths(s.id, s.badge_icon, sLayout.domain?.icon);
        appendBadgeGlyphToGroup(visualG, badgePaths, {
          cx: 0,
          cy: 0,
          scale: stateClass === "lc-node--foundational" ? 0.94 : 0.98,
          strokeWidth: stateClass === "lc-node--foundational" ? 1.8 : 1.95,
          className: `lc-node-badge-glyph lc-node-badge-glyph--${
            stateClass === "lc-node--mastered"
              ? "gold"
              : stateClass === "lc-node--proficient"
                ? "solid"
                : "preview"
          }`,
        });
      } else {
        visualG.appendChild(svgEl("text", { class: "lc-node-level-text", x: 0, y: 0 }, formatLevel(lvl)));
      }

      // Active pin dot at top-right
      if (s.is_active) {
        visualG.appendChild(svgEl("circle", { class: "lc-node-active-pin", cx: 17, cy: -16, r: 5 }));
      }

      // Pending Peer 1/2 half-filled pip at top-left
      if (s.pending_peer_endorsement) {
        visualG.appendChild(svgEl("circle", { class: "lc-node-peer-pip-bg", cx: -17, cy: -16, r: 6 }));
        visualG.appendChild(
          svgEl("path", {
            class: "lc-node-peer-pip-half",
            d: "M -17 -22 A 6 6 0 0 1 -17 -10 Z",
          })
        );
      }

      // Bespoke private individual-track padlock badge at bottom-left rim
      if (isIndivSkill) {
        visualG.appendChild(buildIndividualTrackGlyph(-16, 15));
      }
      g.appendChild(visualG);

      // Skill Label
      const lines = wrapLabelLines(s.name, 15);
      const labelEl = svgEl("text", { class: "lc-node-label", x: 0, y: NODE_R + 15 });
      lines.forEach((line, idx) => {
        labelEl.appendChild(
          svgEl("tspan", { x: 0, dy: idx === 0 ? 0 : 13 }, line)
        );
      });
      g.appendChild(labelEl);

      // Node Interactions
      const key = `skill:${s.id}`;
      g.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "mouse") {
          hoveredKey = key;
          updateIllumination();
          scheduleShowTooltip(() => showSkillTooltip(sLayout, discEl, isFrontierNext, key));
        }
      });
      g.addEventListener("pointerleave", (e) => {
        if (e.pointerType === "mouse") {
          if (hoverShowTimer) {
            clearTimeout(hoverShowTimer);
            hoverShowTimer = null;
          }
          if (hoveredKey === key) {
            hoveredKey = null;
            updateIllumination();
            scheduleHideTooltip();
          }
        }
      });
      g.addEventListener("click", (e) => {
        e.stopPropagation();
        if (Date.now() < suppressClickUntil) return;
        selectedSkillId = s.id;
        updateIllumination();
        cb.onSelectSkill?.(s.id);
      });
      g.addEventListener("focus", () => {
        hoveredKey = key;
        updateIllumination();
        if (typeof animateTo === "function") {
          const rect = svg.getBoundingClientRect();
          if (rect.width > 0 && rect.height > 0) {
            const sx = cam.tx + sLayout.x * cam.scale;
            const sy = cam.ty + sLayout.y * cam.scale;
            const margin = 80;
            if (sx < margin || sx > rect.width - margin || sy < margin || sy > rect.height - margin) {
              animateTo(
                rect.width / 2 - sLayout.x * cam.scale,
                rect.height / 2 - sLayout.y * cam.scale,
                cam.scale,
                200
              );
            }
          }
        }
        showSkillTooltip(sLayout, discEl, isFrontierNext, key);
      });
      g.addEventListener("blur", () => {
        if (hoveredKey === key) {
          hoveredKey = null;
          updateIllumination();
          scheduleHideTooltip();
        }
      });
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectedSkillId = s.id;
          updateIllumination();
          cb.onSelectSkill?.(s.id);
        }
      });

      nodesLayer.appendChild(g);
      renderedNodes.set(s.id, { layout: sLayout, el: g, discEl, isFrontierNext });
    }

    updateIllumination();
  }

  function buildSkillAriaLabel(s, isFrontierNext = false) {
    const privSuffix = isIndividualTrack(s) ? ", Individual track — private to this member" : "";
    if (s.status === "locked_suspended") {
      return `${s.name}: Paused at ${formatLevel(s.achieved_level)}, re-verify prerequisite${privSuffix}`;
    }
    if (s.status === "locked") {
      return `${isFrontierNext ? `${s.name}: Next unlock ahead` : `${s.name}: Locked`}${privSuffix}`;
    }
    const isWork = s.skill_type === "work_activity";
    let levelDesc = `${formatLevel(s.effective_level)}`;
    if (s.effective_level >= 4.0) {
      levelDesc = s.peer_mentorable === false ? "Advanced 4.0" : "Advanced 4.0, Peer Mentor";
    } else if (s.effective_level >= 3.0) {
      levelDesc = `${isWork ? "Entrusted" : "Proficient"} ${formatLevel(s.effective_level)}`;
    } else if (isWork && s.effective_level === 2.5) {
      levelDesc = `With review ${formatLevel(s.effective_level)}`;
    }
    const reqPending = s.approval && s.approval.pending_request ? s.approval.pending_request : null;
    const reqTarget = reqPending ? Number(reqPending.target_level || 0) : 0;
    const propDesc =
      reqPending && reqTarget > Number(s.effective_level || 0)
        ? `, proposed ${formatLevel(reqTarget)} awaiting ${reqPending.approver_name || "reviewer"}`
        : Number(s.pending_proposed_level) > Number(s.effective_level || 0)
          ? `, proposed ${formatLevel(s.pending_proposed_level)} awaiting manager confirmation`
          : "";
    return `${s.name}: ${levelDesc}${propDesc}${s.is_active ? ", Focused" : ""}${privSuffix}`;
  }

  function updateIllumination() {
    if (!layout || !visibility) return;

    const focusKey = hoveredKey || (selectedSkillId ? `skill:${selectedSkillId}` : null);
    let upSet = null;
    let downSet = null;

    if (focusKey) {
      upSet = collectReachable(focusKey, visibility.upstreamMap);
      downSet = collectReachable(focusKey, visibility.downstreamMap);
    }

    const domainMatchesFilter = (dLayout) => {
      if (!dLayout) return true;
      if (focusedDomainId) return dLayout.domain.id === focusedDomainId;
      if (ringFilter !== "all") return dLayout.ring === ringFilter;
      return true;
    };

    // Update Nodes
    for (const [skillId, item] of renderedNodes.entries()) {
      const key = `skill:${skillId}`;
      const isSelected = skillId === selectedSkillId;
      const inFocusWeb = focusKey ? key === focusKey || upSet.has(key) || downSet.has(key) : false;
      const passesFilter = domainMatchesFilter(layout.domainLayouts.get(item.layout.domain.id));

      item.el.classList.toggle("lc-node--selected", isSelected);
      item.el.classList.toggle("lc-node--highlighted", Boolean(focusKey && inFocusWeb && !isSelected));
      item.el.classList.toggle("lc-node--dimmed", Boolean((focusKey && !inFocusWeb) || (!focusKey && !passesFilter)));
    }

    // Update Domain Medallions & Portals
    for (const [domainId, item] of renderedDomains.entries()) {
      const key = `domain:${domainId}`;
      const isFocused = domainId === focusedDomainId;
      const inFocusWeb = focusKey ? key === focusKey || upSet.has(key) || downSet.has(key) : false;
      const passesFilter = domainMatchesFilter(item.layout);

      item.el.classList.toggle("lc-domain-medallion--focused", isFocused);
      item.el.classList.toggle("lc-domain-medallion--dimmed", Boolean((focusKey && !inFocusWeb) || (!focusKey && !passesFilter)));
    }

    // Update Edges
    for (const item of renderedEdges) {
      const { fromKey, toKey, satisfied } = item.edge;
      let isUp = false;
      let isDown = false;

      if (focusKey) {
        const toInUp = toKey === focusKey || upSet.has(toKey);
        const fromInUp = fromKey === focusKey || upSet.has(fromKey);
        isUp = toInUp && fromInUp;

        const fromInDown = fromKey === focusKey || downSet.has(fromKey);
        const toInDown = toKey === focusKey || downSet.has(toKey);
        isDown = fromInDown && toInDown && !isUp;
      }

      item.el.classList.toggle("lc-edge--upstream", isUp && satisfied);
      item.el.classList.toggle("lc-edge--upstream-unmet", isUp && !satisfied);
      item.el.classList.toggle("lc-edge--downstream", isDown);
      item.el.classList.toggle("lc-edge--dimmed", Boolean(focusKey && !isUp && !isDown));
    }
  }

  function scheduleShowTooltip(showFn) {
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }
    if (hoverShowTimer) {
      clearTimeout(hoverShowTimer);
      hoverShowTimer = null;
    }
    const delayMs = tooltipEl.classList.contains("is-visible") ? 45 : 80;
    hoverShowTimer = setTimeout(() => {
      hoverShowTimer = null;
      if (!destroyed) showFn();
    }, delayMs);
  }

  function scheduleHideTooltip() {
    if (hoverShowTimer) {
      clearTimeout(hoverShowTimer);
      hoverShowTimer = null;
    }
    if (hoverHideTimer) clearTimeout(hoverHideTimer);
    hoverHideTimer = setTimeout(() => {
      hideTooltip();
    }, 180);
  }

  function hideTooltip() {
    if (hoverShowTimer) {
      clearTimeout(hoverShowTimer);
      hoverShowTimer = null;
    }
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }
    activeTooltipKey = null;
    tooltipEl.classList.remove("is-visible");
  }

  function revealTooltipAnchored(anchorEl, tooltipKey, { gap = 10 } = {}) {
    if (!anchorEl) return;
    const isSwitchingTarget = activeTooltipKey !== tooltipKey;
    if (isSwitchingTarget) {
      tooltipEl.classList.remove("is-visible");
    }
    activeTooltipKey = tooltipKey;

    const rootRect = root.getBoundingClientRect();
    const anchorRect = anchorEl.getBoundingClientRect();
    const anchorCenterX = anchorRect.left - rootRect.left + anchorRect.width / 2;
    const anchorTop = anchorRect.top - rootRect.top;
    const anchorBottom = anchorRect.bottom - rootRect.top;

    const tipW = tooltipEl.offsetWidth || 284;
    const tipH = tooltipEl.offsetHeight || 160;

    // Prefer sliding cleanly below the anchor (never covers medallion or quiz button);
    // flip above only when near the bottom edge and there is better room above.
    const fitsBelow = anchorBottom + gap + tipH <= rootRect.height - 12;
    const roomAbove = anchorTop - gap - 60;
    const roomBelow = rootRect.height - anchorBottom - gap - 12;
    const placement = fitsBelow || roomBelow >= roomAbove ? "below" : "above";

    const rawTop = placement === "below" ? anchorBottom + gap : anchorTop - tipH - gap;
    const top = clamp(rawTop, 60, Math.max(60, rootRect.height - tipH - 12));
    const left = clamp(anchorCenterX - tipW / 2, 12, Math.max(12, rootRect.width - tipW - 12));
    const caretX = clamp(anchorCenterX - left, 18, Math.max(18, tipW - 18));

    tooltipEl.style.left = `${Math.round(left)}px`;
    tooltipEl.style.top = `${Math.round(top)}px`;
    tooltipEl.style.setProperty("--caret-x", `${Math.round(caretX)}px`);
    tooltipEl.classList.toggle("lc-tree-tooltip--below", placement === "below");
    tooltipEl.classList.toggle("lc-tree-tooltip--above", placement === "above");

    // Flush starting transform so slide-out drawer unfolds crisply from the anchor
    void tooltipEl.offsetWidth;
    tooltipEl.classList.add("is-visible");
  }

  function showRingSummaryTooltip(ringNum, anchorEl) {
    if (!layout) return;
    const info = getRingMetricsSummary(ringNum);
    if (!info || info.total <= 0) return;
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }

    tooltipEl.innerHTML = "";
    const isBreadth = ringNum === 1 && info.isBreadth === true;
    tooltipEl.appendChild(
      el(
        "div",
        { class: "lc-tree-tooltip-domain" },
        isBreadth ? "Ring 1 breadth milestone" : `Ring ${ringNum} progress`
      )
    );
    const activeRings = layout?.activeRings || [];
    const outerRingName =
      activeRings.length <= 3 && activeRings.includes(3)
        ? getRingPillName(currentState, 3)
        : "Outer Ring";
    tooltipEl.appendChild(
      el(
        "div",
        { class: "lc-tree-tooltip-title" },
        isBreadth && info.isReady
          ? `${info.name} Ready (${info.at2}/${info.total})`
          : `${info.title} (${info.at2}/${info.total})`
      )
    );
    tooltipEl.appendChild(
      el(
        "div",
        {
          class: `lc-tree-tooltip-status${info.isReady ? " lc-tree-tooltip-status--mastered" : ""}`,
        },
        isBreadth
          ? info.isProven
            ? `Proven ${info.name} · ${info.at3}/${info.total} at 3.0+`
            : info.isReady
              ? `${outerRingName} & capstone gates ready`
              : "2+ skills at 2.0 in each Ring 1 domain"
          : `${info.totalProficient || 0}/${info.totalSkills || 0} proficient · ${info.at2} of ${info.total} domains with 2+ skills at 2.0`
      )
    );
    if (isBreadth) {
      tooltipEl.appendChild(
        el(
          "p",
          { class: "lc-tree-tooltip-summary" },
          `Reach 2.0 in at least 2 skills in each Ring 1 domain to unlock Ring 2 capstones and ${outerRingName} domains.`
        )
      );
    }

    if (info.domains.length > 0) {
      const list = el("ul", { class: "lc-tree-tooltip-breadth-list" });
      for (const entry of info.domains) {
        const d = entry.domain;
        const name = d.short_name || d.name || d.id;
        const row = el("li", { class: entry.met ? "is-met" : "" });
        const valText = isBreadth
          ? `${Math.min(entry.countAt2, 2)}/2`
          : `${entry.proficient || 0}/${entry.total || 0} proficient`;
        row.append(
          el("span", {}, `${entry.met ? "✓" : d.unlocked ? "○" : "🔒"} ${name}`),
          el("span", { class: "lc-tree-tooltip-breadth-val" }, valText)
        );
        list.appendChild(row);
      }
      tooltipEl.appendChild(list);
    }

    const hintRow = el("div", { class: "lc-tree-tooltip-actions", style: "margin-top: 8px;" });
    if (ringFilter === ringNum && !focusedDomainId) {
      const showAllBtn = el(
        "button",
        { type: "button", class: "lc-tree-tooltip-btn" },
        "Show all rings"
      );
      showAllBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        hideTooltip();
        resetView();
      });
      hintRow.appendChild(showAllBtn);
    }
    hintRow.appendChild(
      el(
        "span",
        { class: "lc-tree-tooltip-hint" },
        ringFilter === ringNum && !focusedDomainId
          ? "Click outside to close"
          : `Click to focus ${info.name}`
      )
    );
    tooltipEl.appendChild(hintRow);

    revealTooltipAnchored(anchorEl, `ring-pill:${ringNum}`, { gap: 10 });
  }

  function showSkillTooltip(sLayout, anchorEl, isFrontierNext = false, tooltipKey = "") {
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }
    const s = sLayout.skill;
    const d = sLayout.domain;
    const isWork = s.skill_type === "work_activity";
    tooltipEl.innerHTML = "";

    const domainHeader = el("div", { class: "lc-tree-tooltip-domain-row" });
    domainHeader.appendChild(el("div", { class: "lc-tree-tooltip-domain" }, d.name));
    if (isIndividualTrack(s)) {
      domainHeader.appendChild(buildTooltipPrivateChip());
    }
    tooltipEl.appendChild(domainHeader);
    tooltipEl.appendChild(el("div", { class: "lc-tree-tooltip-title" }, s.name));

    let statusText = isFrontierNext ? "Next up · Locked" : "Locked";
    let statusClass = "lc-tree-tooltip-status";
    if (s.status === "locked_suspended") {
      statusText = `Paused at ${formatLevel(s.achieved_level)} \u2014 re-verify prerequisite`;
      statusClass += " lc-tree-tooltip-status--suspended";
    } else if (s.status === "unlocked" || s.status === "mastered") {
      if (s.effective_level >= 4.0) {
        statusText =
          s.peer_mentorable === false ? "Advanced \u00b7 4.0" : "Advanced \u00b7 4.0 (Peer Mentor)";
        statusClass += " lc-tree-tooltip-status--mastered";
      } else if (s.effective_level >= 3.0) {
        statusText = `${isWork ? "Entrusted" : "Proficient"} · ${formatLevel(s.effective_level)}`;
        statusClass += " lc-tree-tooltip-status--mastered";
      } else if (isWork && s.effective_level === 2.5) {
        statusText = "With review · 2.5";
      } else if (s.effective_level >= 2.0) {
        statusText = `Foundations · ${formatLevel(s.effective_level)}`;
      } else if (s.effective_level > 0) {
        statusText = `In progress · ${formatLevel(s.effective_level)}`;
      } else {
        statusText = "Available · 0.0";
      }
    }
    tooltipEl.appendChild(el("div", { class: statusClass }, statusText));

    if (
      isWork &&
      s.status !== "locked_suspended" &&
      s.effective_level >= 2.0 &&
      s.effective_level < 3.0 &&
      Array.isArray(s.work_context) &&
      s.work_context.length > 0
    ) {
      tooltipEl.appendChild(
        el("div", { class: "lc-tree-tooltip-work-cue" }, "Cleared for supervised work")
      );
    }

    if (s.summary) {
      tooltipEl.appendChild(el("p", { class: "lc-tree-tooltip-summary" }, s.summary));
    }

    if (Array.isArray(s.unmet_requirements) && s.unmet_requirements.length > 0) {
      const reqList = el("ul", { class: "lc-tree-tooltip-reqs" });
      for (const req of s.unmet_requirements.slice(0, 3)) {
        reqList.appendChild(el("li", {}, req));
      }
      tooltipEl.appendChild(reqList);
    }

    const reqPending = s.approval && s.approval.pending_request ? s.approval.pending_request : null;
    const reqTarget = reqPending ? Number(reqPending.target_level || 0) : 0;
    if (
      s.status !== "locked_suspended" &&
      reqPending &&
      reqTarget > Number(s.effective_level || 0)
    ) {
      tooltipEl.appendChild(
        el(
          "div",
          { class: "lc-tree-tooltip-proposed" },
          `Proposed ${formatLevel(reqTarget)} · awaiting ${reqPending.approver_name || "reviewer"}`
        )
      );
    } else if (
      s.status !== "locked_suspended" &&
      Number(s.pending_proposed_level) > Number(s.effective_level || 0)
    ) {
      tooltipEl.appendChild(
        el(
          "div",
          { class: "lc-tree-tooltip-proposed" },
          `Proposed ${formatLevel(s.pending_proposed_level)} · awaiting manager confirmation`
        )
      );
    }

    if (s.pending_peer_endorsement) {
      const p = s.pending_peer_endorsement;
      tooltipEl.appendChild(
        el(
          "div",
          { class: "lc-tree-tooltip-peer" },
          `${p.count}/${p.required} Peer Mentor sign-offs toward ${formatLevel(p.target_level)}`
        )
      );
    }

    const actions = el("div", { class: "lc-tree-tooltip-actions" });
    if (s.status !== "locked" && cb.onToggleActive) {
      const pinBtn = el(
        "button",
        {
          type: "button",
          class: `lc-tree-tooltip-btn${s.is_active ? " is-active" : ""}`,
        },
        s.is_active ? "★ Focused" : "☆ Focus"
      );
      pinBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        cb.onToggleActive(s.id);
      });
      actions.appendChild(pinBtn);
    }
    actions.appendChild(el("span", { class: "lc-tree-tooltip-hint" }, "Click for scale & sign-off"));
    tooltipEl.appendChild(actions);

    revealTooltipAnchored(anchorEl, tooltipKey || `skill:${s.id}`, { gap: 11 });
  }

  function showDomainTooltip(dLayout, anchorEl, tooltipKey = "") {
    if (hoverHideTimer) {
      clearTimeout(hoverHideTimer);
      hoverHideTimer = null;
    }
    const d = dLayout.domain;
    const isPortal = viewMode === "frontier" && !d.unlocked;
    tooltipEl.innerHTML = "";
    const domRow = el("div", { class: "lc-tree-tooltip-domain-row" });
    domRow.appendChild(
      el("div", { class: "lc-tree-tooltip-domain" }, isPortal ? `Ring ${d.ring} · Locked domain` : `Ring ${d.ring} domain`)
    );
    if (isIndividualTrack(d)) {
      domRow.appendChild(buildTooltipPrivateChip());
    }
    tooltipEl.appendChild(domRow);
    tooltipEl.appendChild(el("div", { class: "lc-tree-tooltip-title" }, d.name));

    const stats = d.stats || {};
    const statusText = d.unlocked
      ? d.badge_earned
        ? `Domain complete · ${stats.proficient || 0}/${stats.total || 0} proficient${stats.mastered ? ` · ${stats.mastered} advanced` : ""}`
        : `${stats.proficient || 0}/${stats.total || 0} proficient · ${stats.mastered || 0} advanced`
      : `Locked · ${stats.total || 0} skills inside`;
    tooltipEl.appendChild(
      el(
        "div",
        {
          class: `lc-tree-tooltip-status${d.badge_earned ? " lc-tree-tooltip-status--mastered" : ""}`,
        },
        statusText
      )
    );

    if (d.description) {
      tooltipEl.appendChild(el("p", { class: "lc-tree-tooltip-summary" }, d.description));
    }
    if (!d.unlocked && Array.isArray(d.unmet_requirements) && d.unmet_requirements.length > 0) {
      const reqList = el("ul", { class: "lc-tree-tooltip-reqs" });
      for (const req of d.unmet_requirements.slice(0, 3)) {
        reqList.appendChild(el("li", {}, req));
      }
      tooltipEl.appendChild(reqList);
    }

    const actions = el("div", { class: "lc-tree-tooltip-actions" });
    if (d.unlocked && d.has_quiz && cb.onTakeQuiz) {
      const isPending = Boolean(d.pending_quiz_submission_id);
      const quizBtn = el(
        "button",
        {
          type: "button",
          class: `lc-tree-tooltip-btn${isPending ? "" : " is-active"}`,
        },
        isPending ? "Knowledge check pending" : "Knowledge check"
      );
      quizBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        hideTooltip();
        cb.onTakeQuiz(d.id);
      });
      actions.appendChild(quizBtn);
    }
    actions.appendChild(
      el(
        "span",
        { class: "lc-tree-tooltip-hint" },
        isPortal ? "Complete prerequisites to unlock" : "Click to focus domain"
      )
    );
    tooltipEl.appendChild(actions);

    revealTooltipAnchored(anchorEl, tooltipKey || `domain:${d.id}`, { gap: 9 });
  }

  // =========================================================================
  // Event Listeners (Pan, Pinch-Zoom, Wheel, Toolbar, Resize)
  // =========================================================================

  function onPointerDown(e) {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    if (e.target.closest(".lc-tree-hud-top, .lc-tree-hud-zoom, .lc-tree-tooltip, .lc-tree-legend")) {
      return;
    }
    legendEl.classList.remove("is-visible");
    btnLegend.classList.remove("is-active");
    btnLegend.setAttribute("aria-expanded", "false");
    closeSearch();
    hideTooltip();

    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (activePointers.size === 1) {
      dragState = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        startTx: cam.tx,
        startTy: cam.ty,
        moved: false,
      };
      pinchState = null;
    } else if (activePointers.size === 2) {
      const pts = Array.from(activePointers.values());
      const dx = pts[1].x - pts[0].x;
      const dy = pts[1].y - pts[0].y;
      pinchState = {
        startDist: Math.hypot(dx, dy) || 1,
        startScale: cam.scale,
        lastMidX: (pts[0].x + pts[1].x) / 2,
        lastMidY: (pts[0].y + pts[1].y) / 2,
      };
      dragState = null;
      suppressClickUntil = Date.now() + 260;
    }
  }

  function onPointerMove(e) {
    if (e.pointerType === "mouse" && e.buttons === 0 && activePointers.has(e.pointerId)) {
      onPointerUp(e);
      return;
    }
    if (!activePointers.has(e.pointerId)) return;
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (pinchState && activePointers.size >= 2) {
      cancelAnim();
      const pts = Array.from(activePointers.values());
      const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1;
      const midX = (pts[0].x + pts[1].x) / 2;
      const midY = (pts[0].y + pts[1].y) / 2;
      const rect = svg.getBoundingClientRect();
      const localMidX = midX - rect.left;
      const localMidY = midY - rect.top;

      // Apply pan from midpoint shift
      cam.tx += midX - pinchState.lastMidX;
      cam.ty += midY - pinchState.lastMidY;
      pinchState.lastMidX = midX;
      pinchState.lastMidY = midY;

      // Apply zoom around midpoint
      const targetScale = clamp(pinchState.startScale * (dist / pinchState.startDist), MIN_ZOOM, MAX_ZOOM);
      const ratio = targetScale / cam.scale;
      cam.tx = localMidX - (localMidX - cam.tx) * ratio;
      cam.ty = localMidY - (localMidY - cam.ty) * ratio;
      cam.scale = targetScale;

      applyWorldTransform();
      suppressClickUntil = Date.now() + 260;
      return;
    }

    if (dragState && dragState.pointerId === e.pointerId) {
      const dx = e.clientX - dragState.startX;
      const dy = e.clientY - dragState.startY;
      if (!dragState.moved && Math.hypot(dx, dy) >= DRAG_THRESHOLD_PX) {
        dragState.moved = true;
        svg.classList.add("is-panning");
        cancelAnim();
      }
      if (dragState.moved) {
        cam.tx = dragState.startTx + dx;
        cam.ty = dragState.startTy + dy;
        applyWorldTransform();
        suppressClickUntil = Date.now() + 220;
      }
    }
  }

  function onPointerUp(e) {
    activePointers.delete(e.pointerId);
    if (dragState && dragState.pointerId === e.pointerId) {
      svg.classList.remove("is-panning");
      dragState = null;
    }
    if (activePointers.size < 2) {
      pinchState = null;
    }
  }

  function onWindowBlur() {
    activePointers.clear();
    dragState = null;
    pinchState = null;
    svg.classList.remove("is-panning");
  }

  function onWheel(e) {
    e.preventDefault();
    hideTooltip();
    const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
    const zoomSpeed = e.ctrlKey ? 0.012 : 0.0022;
    const factor = Math.exp(-dy * zoomSpeed);
    zoomAroundPoint(factor, e.clientX, e.clientY, false);
  }

  function onSvgClick(e) {
    if (Date.now() < suppressClickUntil) return;
    if (e.target === svg) {
      if (selectedSkillId) {
        selectedSkillId = null;
        updateIllumination();
      }
      hideTooltip();
    }
  }

  function onSvgDblClick(e) {
    if (e.target === svg) {
      resetView();
    }
  }

  function onKeyDown(e) {
    if (destroyed || !root.isConnected || root.offsetParent === null) return;
    // Do not intercept shortcuts while a modal dialog or Settings flyout is open above the map
    if (document.querySelector(".modal-backdrop:not([hidden]), .metro-flyout.open")) return;
    if (e.key === "/" && !searchOpen) {
      const active = document.activeElement;
      const tag = active ? active.tagName : "";
      if (tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT" && !(active && active.isContentEditable)) {
        e.preventDefault();
        openSearch();
        return;
      }
    }
    if (e.key === "Escape") {
      if (searchOpen) {
        closeSearch();
        return;
      }
      legendEl.classList.remove("is-visible");
      btnLegend.classList.remove("is-active");
      btnLegend.setAttribute("aria-expanded", "false");
      hideTooltip();
      if (selectedSkillId || focusedDomainId) {
        selectedSkillId = null;
        focusedDomainId = null;
        updateHudSelection();
        updateIllumination();
      }
    }
  }

  function onDocumentPointerDown(e) {
    if (searchOpen && !searchWrap.contains(e.target)) {
      closeSearch();
    }
  }

  function onSearchToggleClick(e) {
    e.stopPropagation();
    if (searchOpen) {
      searchInput.focus();
    } else {
      openSearch();
    }
  }

  function onSearchClearClick(e) {
    e.stopPropagation();
    if (searchInput.value) {
      searchInput.value = "";
      renderSearchResults();
      searchInput.focus();
    } else {
      closeSearch();
    }
  }

  function onSearchInput() {
    renderSearchResults();
  }

  function onSearchKeyDown(e) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      if (searchInput.value) {
        searchInput.value = "";
        renderSearchResults();
      } else {
        closeSearch();
      }
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (currentSearchItems.length > 0) {
        searchHighlightedIdx = (searchHighlightedIdx + 1) % currentSearchItems.length;
        updateSearchHighlight();
      }
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      if (currentSearchItems.length > 0) {
        searchHighlightedIdx =
          searchHighlightedIdx <= 0 ? currentSearchItems.length - 1 : searchHighlightedIdx - 1;
        updateSearchHighlight();
      }
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (currentSearchItems.length > 0) {
        const targetIdx = searchHighlightedIdx >= 0 ? searchHighlightedIdx : 0;
        activateSearchItem(currentSearchItems[targetIdx]);
      }
    }
  }

  function onZoomInClick() {
    const rect = svg.getBoundingClientRect();
    zoomAroundPoint(1.28, rect.left + rect.width / 2, rect.top + rect.height / 2, true);
  }

  function onZoomOutClick() {
    const rect = svg.getBoundingClientRect();
    zoomAroundPoint(1 / 1.28, rect.left + rect.width / 2, rect.top + rect.height / 2, true);
  }

  function onFitClick() {
    resetView();
  }

  function onFullMapClick() {
    setViewMode(viewMode === "full" ? "frontier" : "full", { refit: true });
  }

  function onLegendClick() {
    const open = legendEl.classList.toggle("is-visible");
    btnLegend.classList.toggle("is-active", open);
    btnLegend.setAttribute("aria-expanded", open ? "true" : "false");
  }

  svg.addEventListener("pointerdown", onPointerDown);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  window.addEventListener("pointercancel", onPointerUp);
  window.addEventListener("blur", onWindowBlur);
  document.addEventListener("pointerdown", onDocumentPointerDown);
  svg.addEventListener("wheel", onWheel, { passive: false });
  svg.addEventListener("click", onSvgClick);
  svg.addEventListener("dblclick", onSvgDblClick);
  window.addEventListener("keydown", onKeyDown);

  btnSearchToggle.addEventListener("click", onSearchToggleClick);
  btnSearchClear.addEventListener("click", onSearchClearClick);
  searchInput.addEventListener("input", onSearchInput);
  searchInput.addEventListener("keydown", onSearchKeyDown);

  btnZoomIn.addEventListener("click", onZoomInClick);
  btnZoomOut.addEventListener("click", onZoomOutClick);
  btnFit.addEventListener("click", onFitClick);
  btnFullMap.addEventListener("click", onFullMapClick);
  btnLegend.addEventListener("click", onLegendClick);

  let resizeObserver = null;
  let lastViewportSize = { w: containerEl.clientWidth, h: containerEl.clientHeight };

  function handleResize() {
    if (destroyed || !layout) return;
    const w = root.clientWidth || containerEl.clientWidth;
    const h = root.clientHeight || containerEl.clientHeight;
    if (w <= 0 || h <= 0) return;

    if (!hasFittedOnce || (lastViewportSize.w === 0 && w > 0)) {
      const bounds =
        focusedDomainId && layout.domainLayouts.has(focusedDomainId)
          ? getDomainFocusBounds(focusedDomainId)
          : ringFilter !== "all"
            ? viewMode === "frontier"
              ? computeFrontierBounds(ringFilter)
              : layout.ringBounds[ringFilter]
            : getInitialFocusBounds();
      fitBounds(bounds || layout.worldBounds, false, 44);
    } else if (lastViewportSize.w !== w || lastViewportSize.h !== h) {
      // Keep center steady on viewport resize
      cam.tx += (w - lastViewportSize.w) / 2;
      cam.ty += (h - lastViewportSize.h) / 2;
      applyWorldTransform();
    }
    lastViewportSize = { w, h };
  }

  if (typeof ResizeObserver === "function") {
    resizeObserver = new ResizeObserver(handleResize);
    resizeObserver.observe(root);
    resizeObserver.observe(containerEl);
  }
  window.addEventListener("resize", handleResize);

  // =========================================================================
  // Session Unlock Bloom Tracking
  // =========================================================================

  function trackSessionBlooms(nextLayout, nextVisibility, learnerId) {
    const nextUnlockedDomains = new Set();
    const nextUnlockedSkills = new Set();
    for (const d of nextLayout.domainsById.values()) {
      if (d.unlocked) nextUnlockedDomains.add(d.id);
    }
    for (const s of nextLayout.skillsById.values()) {
      if (s.status === "unlocked" || s.status === "mastered") {
        nextUnlockedSkills.add(s.id);
      }
    }
    const nextPortals = new Set(nextVisibility.portalDomains);

    let learnerSwitched = false;
    if (lastLearnerId !== null && learnerId !== lastLearnerId) {
      // Switched active profile — reset bloom state and allow fresh auto-fit
      learnerSwitched = true;
      bloomDomainIds = new Set();
      bloomSkillIds = new Set();
      if (bloomClearTimer) {
        clearTimeout(bloomClearTimer);
        bloomClearTimer = null;
      }
    } else if (lastLearnerId !== null && learnerId === lastLearnerId) {
      const newlyBloomedDomains = new Set();
      const newlyBloomedSkills = new Set();

      for (const dId of nextUnlockedDomains) {
        if (!prevUnlockedDomainIds.has(dId)) newlyBloomedDomains.add(dId);
      }
      for (const dId of nextPortals) {
        if (!prevVisiblePortalIds.has(dId) && !prevUnlockedDomainIds.has(dId)) {
          newlyBloomedDomains.add(dId);
        }
      }
      for (const sId of nextUnlockedSkills) {
        if (!prevUnlockedSkillIds.has(sId)) newlyBloomedSkills.add(sId);
      }

      if (newlyBloomedDomains.size > 0 || newlyBloomedSkills.size > 0) {
        for (const id of newlyBloomedDomains) bloomDomainIds.add(id);
        for (const id of newlyBloomedSkills) bloomSkillIds.add(id);
        if (bloomClearTimer) clearTimeout(bloomClearTimer);
        bloomClearTimer = setTimeout(() => {
          bloomClearTimer = null;
          bloomDomainIds.clear();
          bloomSkillIds.clear();
          if (!destroyed) {
            for (const item of renderedDomains.values()) {
              item.el.classList.remove("lc-domain--bloom");
              item.el.querySelectorAll(".lc-domain-bloom-ring").forEach((n) => n.remove());
            }
            for (const item of renderedNodes.values()) {
              item.el.classList.remove("lc-node--bloom");
              item.el.querySelectorAll(".lc-node-bloom-ring").forEach((n) => n.remove());
            }
          }
        }, BLOOM_DURATION_MS);
      }
    }

    lastLearnerId = learnerId;
    prevUnlockedDomainIds = nextUnlockedDomains;
    prevUnlockedSkillIds = nextUnlockedSkills;
    prevVisiblePortalIds = nextPortals;
    return learnerSwitched;
  }

  // =========================================================================
  // Public Controller API
  // =========================================================================

  function update(state, opts = {}) {
    if (destroyed) return;
    clearCelebration();
    currentState = state || {};

    if (opts && (opts.viewMode === "frontier" || opts.viewMode === "full")) {
      viewMode = opts.viewMode;
      saveViewMode(viewMode);
    }

    layout = computeConstellationLayout(currentState);
    visibility = computeVisibilityProjection(layout, currentState, viewMode);

    const learnerId = currentState?.learner?.id ?? "__default__";
    const learnerSwitched = trackSessionBlooms(layout, visibility, learnerId);

    if (opts && opts.selectedSkillId !== undefined) {
      selectedSkillId = opts.selectedSkillId;
    }
    if (opts && opts.ringFilter !== undefined) {
      ringFilter = opts.ringFilter;
    }
    if (opts && opts.focusDomainId !== undefined) {
      focusedDomainId = opts.focusDomainId;
    }

    if (viewMode === "frontier" && ringFilter !== "all" && !visibility.hasVisibleRing[ringFilter]) {
      ringFilter = "all";
    }

    renderRingPills();
    renderTreeSvg();
    if (searchOpen) renderSearchResults();

    const shouldFit = !hasFittedOnce || learnerSwitched || (opts && opts.resetView);
    if (shouldFit) {
      if (focusedDomainId && layout.domainLayouts.has(focusedDomainId)) {
        fitBounds(getDomainFocusBounds(focusedDomainId), false, 56);
      } else if (ringFilter !== "all") {
        const rb =
          viewMode === "frontier"
            ? computeFrontierBounds(ringFilter)
            : layout.ringBounds[ringFilter];
        fitBounds(rb || getInitialFocusBounds(), false, 48);
      } else {
        fitBounds(getInitialFocusBounds(), false, 44);
      }
    } else if (opts && opts.focusDomainId && layout.domainLayouts.has(opts.focusDomainId)) {
      fitBounds(getDomainFocusBounds(opts.focusDomainId), true, 56);
    }
  }

  function clearCelebration() {
    for (const t of celebrationTimers) clearTimeout(t);
    celebrationTimers = [];
    celebrationLayer.innerHTML = "";
    unlockCueEl.hidden = true;
    unlockCueEl.classList.remove("is-visible");
    unlockCueEl.innerHTML = "";
    for (const item of renderedNodes.values()) {
      item.el.classList.remove(
        "lc-node--shine-solid",
        "lc-node--shine-gold",
        "lc-node--shine-preview",
        "lc-node--unlock-shine"
      );
    }
    for (const item of renderedDomains.values()) {
      item.el.classList.remove("lc-domain--shine-badge", "lc-domain--portal-shine");
    }
  }

  /**
   * Plays tactile Map "Shine" animations:
   *  - Badge stamp-in (3.0 solid) / metallic gold sheen (4.0) / dotted sketch-in (2.0 preview)
   *  - Domain Badge compass-rose ripple on completed domains
   *  - Directional prerequisite edge light-trace into newly unlocked follow-up skills & Domain Portals
   */
  function triggerCelebration(payload) {
    if (destroyed || !payload || !layout) return;
    clearCelebration();

    const reduced = prefersReducedMotion();
    const newBadgeKeys = Array.isArray(payload.new_badge_keys) ? payload.new_badge_keys : [];
    const newPreviewIds = Array.isArray(payload.new_preview_skill_ids)
      ? payload.new_preview_skill_ids
      : [];
    const newlyUnlockedSkills = Array.isArray(payload.newly_unlocked_skill_ids)
      ? payload.newly_unlocked_skill_ids
      : [];
    const newlyUnlockedDomains = Array.isArray(payload.newly_unlocked_domain_ids)
      ? payload.newly_unlocked_domain_ids
      : [];
    const sourceSkillIds = new Set(
      Array.isArray(payload.source_skill_ids) ? payload.source_skill_ids : []
    );

    const framePoints = [];
    const addPoint = (x, y, pad = 64) => {
      if (Number.isFinite(x) && Number.isFinite(y)) {
        framePoints.push({ x, y, pad });
      }
    };

    // 1. Newly earned Skill & Domain Badges
    for (const key of newBadgeKeys) {
      const parts = String(key || "").split(":");
      if (parts.length < 3) continue;
      const [kind, id, tier] = parts;
      if (kind === "skill") {
        sourceSkillIds.add(id);
        const item = renderedNodes.get(id);
        if (!item) continue;
        const { x, y } = item.layout;
        addPoint(x, y, 76);
        const cls = tier === "gold" ? "lc-node--shine-gold" : "lc-node--shine-solid";
        item.el.classList.add(cls);
        if (!reduced) {
          celebrationLayer.appendChild(
            svgEl("circle", {
              class:
                tier === "gold"
                  ? "lc-shine-ripple lc-shine-ripple--gold"
                  : "lc-shine-ripple lc-shine-ripple--solid",
              cx: x.toFixed(1),
              cy: y.toFixed(1),
              r: NODE_R + 2,
            })
          );
          if (tier === "gold") {
            celebrationLayer.appendChild(
              svgEl("circle", {
                class: "lc-shine-ripple lc-shine-ripple--gold-outer",
                cx: x.toFixed(1),
                cy: y.toFixed(1),
                r: NODE_R + 6,
              })
            );
          }
        }
      } else if (kind === "domain") {
        const dItem = renderedDomains.get(id);
        if (!dItem) continue;
        const { x, y } = dItem.layout;
        addPoint(x, y, 120);
        dItem.el.classList.add("lc-domain--shine-badge");
        if (!reduced) {
          const crestX = x - MEDALLION_W / 2 + 23;
          const crestY = y - 1;
          celebrationLayer.appendChild(
            svgEl("circle", {
              class: "lc-shine-ripple lc-shine-ripple--domain",
              cx: crestX.toFixed(1),
              cy: crestY.toFixed(1),
              r: 17,
            })
          );
        }
      }
    }

    // 2. Newly formed 2.0 Foundational Dotted Previews
    for (const sid of newPreviewIds) {
      sourceSkillIds.add(sid);
      const item = renderedNodes.get(sid);
      if (!item) continue;
      const { x, y } = item.layout;
      addPoint(x, y, 72);
      item.el.classList.add("lc-node--shine-preview");
      if (!reduced) {
        celebrationLayer.appendChild(
          svgEl("circle", {
            class: "lc-shine-ripple lc-shine-ripple--preview",
            cx: x.toFixed(1),
            cy: y.toFixed(1),
            r: NODE_R + 2,
          })
        );
      }
    }

    // 3. Directional Prerequisite Edge Trace -> Newly Unlocked Follow-Up Skills & Domain Portals
    const unlockTargetKeys = new Set([
      ...newlyUnlockedSkills.map((id) => `skill:${id}`),
      ...newlyUnlockedDomains.map((id) => `domain:${id}`),
    ]);

    if (unlockTargetKeys.size > 0) {
      const sourceKeys = new Set(Array.from(sourceSkillIds).map((id) => `skill:${id}`));
      const primaryEdges = [];
      const fallbackEdges = [];
      for (const re of renderedEdges) {
        if (!unlockTargetKeys.has(re.edge.toKey)) continue;
        if (sourceKeys.size > 0 && sourceKeys.has(re.edge.fromKey)) {
          primaryEdges.push(re);
        } else if (re.edge.satisfied) {
          fallbackEdges.push(re);
        }
      }
      const traceEdges = primaryEdges.length > 0 ? primaryEdges : fallbackEdges;

      for (const re of traceEdges) {
        const dStr = re.el.getAttribute("d");
        if (!dStr) continue;
        const traceEl = svgEl("path", {
          class: `lc-edge-unlock-trace${reduced ? " lc-edge-unlock-trace--static" : ""}`,
          d: dStr,
        });
        celebrationLayer.appendChild(traceEl);
        if (!reduced && typeof traceEl.getTotalLength === "function") {
          try {
            const len = Math.max(20, traceEl.getTotalLength());
            traceEl.style.strokeDasharray = `${len.toFixed(1)}`;
            traceEl.style.strokeDashoffset = `${len.toFixed(1)}`;
            void traceEl.getBoundingClientRect();
            traceEl.classList.add("is-tracing");
            traceEl.style.strokeDashoffset = "0";
          } catch {
            // ignore SVG geometry measurement errors in detached DOM
          }
        }
      }

      const highlightTargets = () => {
        if (destroyed) return;
        for (const sid of newlyUnlockedSkills) {
          const item = renderedNodes.get(sid);
          if (!item) continue;
          item.el.classList.add("lc-node--unlock-shine");
          if (!reduced) {
            celebrationLayer.appendChild(
              svgEl("circle", {
                class: "lc-shine-ripple lc-shine-ripple--unlock",
                cx: item.layout.x.toFixed(1),
                cy: item.layout.y.toFixed(1),
                r: NODE_R + 3,
              })
            );
          }
        }
        for (const did of newlyUnlockedDomains) {
          const dItem = renderedDomains.get(did);
          if (!dItem) continue;
          dItem.el.classList.add("lc-domain--portal-shine");
          if (!reduced) {
            celebrationLayer.appendChild(
              svgEl("circle", {
                class: "lc-shine-ripple lc-shine-ripple--domain",
                cx: dItem.layout.x.toFixed(1),
                cy: dItem.layout.y.toFixed(1),
                r: 30,
              })
            );
          }
        }
      };

      for (const sid of newlyUnlockedSkills) {
        const item = renderedNodes.get(sid);
        if (item) addPoint(item.layout.x, item.layout.y, 76);
      }
      for (const did of newlyUnlockedDomains) {
        const dItem = renderedDomains.get(did);
        if (dItem) addPoint(dItem.layout.x, dItem.layout.y, 120);
      }

      if (reduced) {
        highlightTargets();
      } else {
        celebrationTimers.push(setTimeout(highlightTargets, 360));
      }

      // Quiet actionable floating cue pill ("Unlocked next: ...")
      const firstSkillId = newlyUnlockedSkills.find((sid) => layout.skillsById.has(sid));
      const firstDomainId = newlyUnlockedDomains.find((did) => layout.domainsById.has(did));
      const totalUnlocked = newlyUnlockedSkills.length + newlyUnlockedDomains.length;
      if (firstSkillId || firstDomainId) {
        unlockCueEl.innerHTML = "";
        const label = firstDomainId
          ? `Domain unlocked: ${layout.domainsById.get(firstDomainId).name}${
              totalUnlocked > 1 ? ` +${totalUnlocked - 1} more` : ""
            }`
          : `Unlocked: ${layout.skillsById.get(firstSkillId).name}${
              totalUnlocked > 1 ? ` +${totalUnlocked - 1} more` : ""
            }`;
        const cueBtn = el(
          "button",
          {
            type: "button",
            class: "lc-tree-unlock-cue-btn",
          },
          label
        );
        cueBtn.addEventListener("click", () => {
          clearCelebration();
          if (firstDomainId) {
            focusDomain(firstDomainId);
            cb.onSelectDomain?.(firstDomainId);
          } else if (firstSkillId) {
            focusSkill(firstSkillId);
            cb.onSelectSkill?.(firstSkillId);
          }
        });
        unlockCueEl.appendChild(cueBtn);
        unlockCueEl.hidden = false;
        requestAnimationFrame(() => {
          if (!destroyed) unlockCueEl.classList.add("is-visible");
        });
      }
    }

    // Gently frame the celebration area if any highlighted node is outside the current viewport
    if (framePoints.length > 0) {
      const rect = svg.getBoundingClientRect();
      const vw = rect.width || 900;
      const vh = rect.height || 620;
      let anyOffscreen = false;
      let minX = Infinity;
      let maxX = -Infinity;
      let minY = Infinity;
      let maxY = -Infinity;
      for (const p of framePoints) {
        const sx = p.x * cam.scale + cam.tx;
        const sy = p.y * cam.scale + cam.ty;
        if (sx < 56 || sx > vw - 56 || sy < 72 || sy > vh - 72) {
          anyOffscreen = true;
        }
        minX = Math.min(minX, p.x - p.pad);
        maxX = Math.max(maxX, p.x + p.pad);
        minY = Math.min(minY, p.y - p.pad);
        maxY = Math.max(maxY, p.y + p.pad);
      }
      if (anyOffscreen && maxX - minX < 1800 && maxY - minY < 1400) {
        fitBounds({ minX, maxX, minY, maxY }, !reduced, 64);
      }
    }

    // Auto-settle calmly after 2 s
    celebrationTimers.push(
      setTimeout(() => {
        if (!destroyed) clearCelebration();
      }, 2000)
    );
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    clearCelebration();
    cancelAnim();
    if (hoverShowTimer) clearTimeout(hoverShowTimer);
    if (hoverHideTimer) clearTimeout(hoverHideTimer);
    if (focusRevealTimer) clearTimeout(focusRevealTimer);
    if (bloomClearTimer) clearTimeout(bloomClearTimer);
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    svg.removeEventListener("pointerdown", onPointerDown);
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("pointerup", onPointerUp);
    window.removeEventListener("pointercancel", onPointerUp);
    window.removeEventListener("blur", onWindowBlur);
    document.removeEventListener("pointerdown", onDocumentPointerDown);
    svg.removeEventListener("wheel", onWheel);
    svg.removeEventListener("click", onSvgClick);
    svg.removeEventListener("dblclick", onSvgDblClick);
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("resize", handleResize);
    btnSearchToggle.removeEventListener("click", onSearchToggleClick);
    btnSearchClear.removeEventListener("click", onSearchClearClick);
    searchInput.removeEventListener("input", onSearchInput);
    searchInput.removeEventListener("keydown", onSearchKeyDown);
    btnZoomIn.removeEventListener("click", onZoomInClick);
    btnZoomOut.removeEventListener("click", onZoomOutClick);
    btnFit.removeEventListener("click", onFitClick);
    btnFullMap.removeEventListener("click", onFullMapClick);
    btnLegend.removeEventListener("click", onLegendClick);
    activePointers.clear();
    containerEl.innerHTML = "";
  }

  return {
    update,
    focusDomain,
    focusSkill,
    triggerCelebration,
    resetView,
    destroy,
  };
}
