/**
 * WorkCurriculum — Client State Store, Capabilities, Lookups & Orchestrator Hook Registry
 */

import {
  CANONICAL_THEME_ID,
  DEFAULT_ACCENT_HEX,
  applyThemeAndAccent,
} from "../theme-engine.js?v=46";

export const appState = {
  user: null,
  needsSetup: false,
  oidcEnabled: false,
  oidcProviders: [],
  localAuthMode: "enabled", // "enabled" | "admins-only" | "disabled"
  mfaSetupRecommended: false,
  view: "loading", // loading | setup | login | home | tree | admin
  adminTab: "overview",
  teamRootId: null,
  inspectingLearnerId: null,
  learnerState: null,
  adminUsers: [],
  activeTreeId: null,
  treeController: null,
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
  refreshCurrentUser: async () => {},
  renderTreeView: () => {},
  renderHeader: () => {},
  showSection: () => {},
  maybePlayMapCelebration: () => false,
  destroyTreeIfMounted: () => {},
  refreshGuideHub: async () => {},
  logout: async () => {},
  logoutAllDevices: async () => {},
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

export function userDisplayName(u) {
  if (!u) return "";
  return u.display_name || u.name || "";
}

export function isSuperAdmin(u = appState.user) {
  return Boolean(u && u.is_super_admin);
}

export function canAuthorCurricula(u = appState.user) {
  return Boolean(u && (u.is_super_admin || u.can_author_curricula));
}

export function getTeamPendingCount(u = appState.user) {
  if (!u) return 0;
  return Number(u.incoming_request_count || 0) + Number(u.pending_placements_count || 0);
}

export function canSeeMyTeamTab(u = appState.user) {
  if (!u) return false;
  return Boolean(u.has_reports || u.is_super_admin || getTeamPendingCount(u) > 0);
}

export function canSeeTeamNav(u = appState.user) {
  if (!u) return false;
  return Boolean(
    u.has_reports ||
      u.is_super_admin ||
      u.can_author_curricula ||
      getTeamPendingCount(u) > 0
  );
}

export function isViewingOwnLearnerState() {
  if (appState.learnerState && appState.learnerState.viewer) {
    return Boolean(appState.learnerState.viewer.is_self);
  }
  return Boolean(
    appState.user &&
      appState.learnerState &&
      appState.learnerState.learner &&
      Number(appState.user.id) === Number(appState.learnerState.learner.id)
  );
}

export function isViewingOtherLearner() {
  if (appState.learnerState && appState.learnerState.viewer) {
    return !appState.learnerState.viewer.is_self;
  }
  return Boolean(
    appState.user &&
      appState.inspectingLearnerId !== null &&
      appState.inspectingLearnerId !== undefined &&
      Number(appState.inspectingLearnerId) !== Number(appState.user.id)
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
    accentColor:
      user.accentColor ||
      user.accent_color ||
      appState.themeSettings.accentColor ||
      DEFAULT_ACCENT_HEX,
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
  appState.mfaSetupRecommended = false;
  appState.learnerState = null;
  appState.inspectingLearnerId = null;
  appState.teamRootId = null;
  appState.adminUsers = [];
  appState.activeTreeId = null;
  appState.adminTab = "overview";
  appState.curriculumData = null;
  appState.syncSources = [];
}
