/**
 * WorkCurriculum — Client State Store, Lookups & Orchestrator Hook Registry
 */

import {
  CANONICAL_THEME_ID,
  DEFAULT_ACCENT_HEX,
  applyThemeAndAccent,
} from "../theme-engine.js?v=42";

export const appState = {
  user: null,
  profiles: [],
  needsSetup: false,
  view: "loading", // loading | setup | login | home | tree | admin
  adminTab: "overview",
  inspectingLearnerId: null,
  learnerState: null,
  adminUsers: [],
  activeTreeId: null,
  treeController: null,
  activePinHandler: null,
  themeSettings: {
    themeId: CANONICAL_THEME_ID,
    theme: "dark",
    accentColor: DEFAULT_ACCENT_HEX,
  },
  curriculumData: null,
  syncSources: [],
};

const sessionResetHooks = [];

export function registerSessionResetHook(fn) {
  if (typeof fn === "function" && !sessionResetHooks.includes(fn)) {
    sessionResetHooks.push(fn);
  }
}

export const appHooks = {
  navigateTo: async () => {},
  openTreeView: async () => {},
  routeAfterAuth: async () => {},
  refreshLearnerState: async () => {},
  renderTreeView: () => {},
  showSection: () => {},
  maybePlayMapCelebration: () => false,
  destroyTreeIfMounted: () => {},
  refreshGuideHub: async () => {},
  logout: async () => {},
};

export function registerAppHooks(hooks) {
  Object.assign(appHooks, hooks || {});
}

export function prefersReducedMotion() {
  return (
    typeof window !== "undefined" &&
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export function isViewingOwnLearnerState() {
  return Boolean(
    appState.user &&
      appState.learnerState &&
      appState.learnerState.learner &&
      Number(appState.user.id) === Number(appState.learnerState.learner.id)
  );
}

export function badgeKeyFor(b) {
  if (!b) return "";
  return `${b.kind || "skill"}:${b.id || ""}:${b.tier || "solid"}`;
}

export function syncThemeFromUser(user) {
  if (!user) return;
  appState.themeSettings = {
    themeId: CANONICAL_THEME_ID,
    theme: user.theme || user.theme_mode || appState.themeSettings.theme || "dark",
    accentColor: user.accentColor || user.accent_color || appState.themeSettings.accentColor || DEFAULT_ACCENT_HEX,
  };
  applyThemeAndAccent(appState.themeSettings);
}

export function getSkillById(skillId) {
  const skills = (appState.learnerState && appState.learnerState.skills) || [];
  return skills.find((s) => s.id === skillId) || null;
}

export function getDomainById(domainId) {
  const domains = (appState.learnerState && appState.learnerState.domains) || [];
  return domains.find((d) => d.id === domainId) || null;
}

export function getDownstreamUnlocks(skillId) {
  const skills = (appState.learnerState && appState.learnerState.skills) || [];
  const list = [];
  for (const s of skills) {
    if (s.id === skillId) continue;
    const ruleStr = JSON.stringify(s.unlock_rules || {});
    if (ruleStr.includes(`"${skillId}"`)) {
      list.push(s);
    }
  }
  return list;
}

export function resetSessionState() {
  for (const hook of sessionResetHooks) {
    try {
      hook();
    } catch {
      // ignore cleanup errors during session reset
    }
  }
  appState.user = null;
  appState.learnerState = null;
  appState.inspectingLearnerId = null;
  appState.adminUsers = [];
  appState.activeTreeId = null;
  appState.adminTab = "overview";
  appState.curriculumData = null;
  appState.syncSources = [];
}
