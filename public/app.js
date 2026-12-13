/**
 * WorkCurriculum — Application Orchestrator & Bootstrap
 */

import {
  THEME_CACHE_KEY,
  applyThemeAndAccent,
  discoverAndLoadThemes,
} from "./theme-engine.js?v=46";
import { createSkillTree } from "./tree.js?v=46";
import { setCustomIcons } from "./badges.js?v=46";
import { renderGuideHub } from "./js/guide/guide-hub.js?v=46";
import { apiFetch, setSessionExpiredHandler } from "./js/api.js?v=46";
import { renderLoginView, renderMustChangePasswordView, renderSetupView } from "./js/auth-views.js?v=46";
import {
  acknowledgeCelebrations,
  renderHomeView,
  toggleActiveSkill,
} from "./js/home-view.js?v=46";
import { openDomainModal, openSkillModal } from "./js/modals.js?v=46";
import { openQuizModal } from "./js/quiz-modal.js?v=46";
import {
  closeSettingsFlyout,
  openSettingsFlyout,
} from "./js/settings-flyout.js?v=46";
import {
  appState,
  canAuthorCurricula,
  canSeeTeamNav,
  getTeamPendingCount,
  isSuperAdmin,
  isViewingOtherLearner,
  isViewingOwnLearnerState,
  registerAppHooks,
  registerSessionResetHook,
  resetSessionState,
  syncThemeFromUser,
  userDisplayName,
} from "./js/state.js?v=46";
import { maybeLaunchFirstTimeTour } from "./js/tour-and-help.js?v=46";
import {
  buildViewingBanner,
  clear,
  closeModal,
  el,
  modalStack,
  openDialogModal,
  showToast,
} from "./js/ui-kit.js?v=46";

// ============================================================================
// Learner State & Tree Lifecycle
// ============================================================================

async function refreshLearnerState() {
  const isOther =
    appState.user &&
    appState.inspectingLearnerId !== null &&
    appState.inspectingLearnerId !== undefined &&
    Number(appState.inspectingLearnerId) !== Number(appState.user.id);
  const query = isOther
    ? `?learner_id=${encodeURIComponent(appState.inspectingLearnerId)}`
    : "";
  const data = await apiFetch(`/api/state${query}`);
  if (data && data.custom_icons) setCustomIcons(data.custom_icons);
  appState.learnerState = data;
  return data;
}

async function refreshCurrentUser() {
  try {
    const me = await apiFetch("/api/auth/me");
    appState.user = me.user || me;
    renderHeader();
    renderMfaRecommendBanner();
    return appState.user;
  } catch {
    return appState.user;
  }
}

function destroyTreeIfMounted() {
  if (appState.treeController) {
    try {
      appState.treeController.destroy();
    } catch {
      // ignore
    }
    appState.treeController = null;
  }
  clear(document.getElementById("skillTreeMount"));
}

function maybePlayMapCelebration(sourceSkillIds = null, replayMap = null) {
  if (!appState.treeController || !appState.learnerState) return;
  const state = appState.learnerState;
  const payload =
    replayMap ||
    (isViewingOwnLearnerState() && state.celebrations?.pending_map?.has_any
      ? state.celebrations.pending_map
      : null);
  if (!payload || !payload.has_any) return;

  const mergedPayload = {
    ...payload,
    source_skill_ids:
      Array.isArray(sourceSkillIds) && sourceSkillIds.length > 0
        ? Array.from(new Set([...sourceSkillIds, ...(payload.source_skill_ids || [])]))
        : payload.source_skill_ids || [],
  };

  if (!replayMap && state.celebrations?.pending_map) {
    state.celebrations.pending_map.has_any = false;
    acknowledgeCelebrations("map", mergedPayload.source_skill_ids);
  }

  requestAnimationFrame(() => {
    if (appState.treeController && appState.view === "tree") {
      appState.treeController.triggerCelebration(mergedPayload);
    }
  });
}

function resolveTreesAndScope(state) {
  const allTrees = Array.isArray(state && state.trees) ? state.trees : [];
  if (allTrees.length === 0) {
    return { allTrees: [], visibleTrees: [], activeTree: null, scopedState: state };
  }
  let visibleTrees = allTrees.filter((t) => t.visible !== false);
  if (visibleTrees.length === 0) {
    visibleTrees = [allTrees[0]];
  }
  let activeTree = visibleTrees.find((t) => t.id === appState.activeTreeId) || visibleTrees[0];
  appState.activeTreeId = activeTree.id;

  const rbByTree = state && state.ring_breadth_by_tree;
  const scopedRingBreadth =
    rbByTree && Object.prototype.hasOwnProperty.call(rbByTree, activeTree.id)
      ? rbByTree[activeTree.id]
      : allTrees.length <= 1
        ? state.ring_breadth || null
        : null;

  if (allTrees.length === 1) {
    return {
      allTrees,
      visibleTrees,
      activeTree,
      scopedState: {
        ...state,
        ring_breadth: scopedRingBreadth,
        ring_titles: activeTree.ring_titles || {},
        ring_horizon_label: activeTree.ring_horizon_label || "",
      },
    };
  }

  const domSet = new Set(activeTree.domain_ids || []);
  const scopedDomains = (state.domains || []).filter((d) => domSet.has(d.id));
  const scopedSkills = (state.skills || []).filter((s) => domSet.has(s.domain_id));
  const scopedActiveIds = (state.active_skill_ids || []).filter((sid) =>
    scopedSkills.some((s) => s.id === sid)
  );
  return {
    allTrees,
    visibleTrees,
    activeTree,
    scopedState: {
      ...state,
      domains: scopedDomains,
      skills: scopedSkills,
      active_skill_ids: scopedActiveIds,
      ring_breadth: scopedRingBreadth,
      ring_titles: activeTree.ring_titles || {},
      ring_horizon_label: activeTree.ring_horizon_label || "",
    },
  };
}

function openManageTreesDialog() {
  const state = appState.learnerState;
  const allTreesInit = Array.isArray(state && state.trees) ? state.trees : [];
  if (allTreesInit.length < 2) return;

  const isInspectingOther = isViewingOtherLearner();
  const learnerName = userDisplayName(state && state.learner) || "this person";
  const visibleInit = allTreesInit.filter((t) => t.visible !== false);

  openDialogModal({
    eyebrow: isInspectingOther
      ? `Managing ${learnerName}'s Skill Trees`
      : visibleInit.length <= 1
        ? "Explore Skill Trees"
        : "Manage skill trees",
    title: "Skill Trees",
    renderBody: (body) => {
      let busyTreeId = null;

      const renderList = () => {
        clear(body);
        const curState = appState.learnerState;
        const curAll = Array.isArray(curState && curState.trees) ? curState.trees : [];
        let curVisible = curAll.filter((t) => t.visible !== false);
        if (curVisible.length === 0 && curAll.length > 0) curVisible = [curAll[0]];
        const visibleSet = new Set(curVisible.map((t) => t.id));

        body.appendChild(
          el("p", {
            class: "muted-copy tree-library-lead",
            text: isInspectingOther
              ? `Choose which skill trees appear for ${learnerName}. Removing a tree only hides its tab. All earned progress and badges stay saved.`
              : "Choose which skill trees appear on your Skill Tree bar and Home progress. Removing a tree only hides its tab. All earned progress and badges stay saved.",
          })
        );

        const listEl = el("div", { class: "tree-library-list", role: "list" });

        for (const tree of curAll) {
          const isVisible = visibleSet.has(tree.id);
          const isLastVisible = isVisible && curVisible.length <= 1;
          const isBusy = busyTreeId === tree.id;
          const domCount = Number(tree.domain_count ?? (tree.domain_ids || []).length);
          const skCount = Number(tree.skill_count ?? 0);
          const earnedBadges = Number(tree.earned_badge_count || 0);
          const earnedSkills = Number(tree.earned_skill_count || 0);

          let savedProgressBadge = null;
          if (!isVisible && (earnedBadges > 0 || earnedSkills > 0)) {
            const label =
              earnedBadges > 0
                ? `Saved progress · ${earnedBadges} ${earnedBadges === 1 ? "badge" : "badges"}`
                : `Saved progress · ${earnedSkills} ${earnedSkills === 1 ? "skill" : "skills"}`;
            savedProgressBadge = el("span", { class: "badge subtle", text: label });
          }

          const actionBtn = el("button", {
            type: "button",
            class: `metro-btn ${isVisible ? "subtle" : "accent"} tree-library-action`,
            text: isBusy
              ? isVisible
                ? "Removing…"
                : "Adding…"
              : isVisible
                ? "Remove"
                : "+ Add",
            disabled: Boolean(busyTreeId) || isLastVisible,
            title: isLastVisible
              ? "Keep at least 1 skill tree visible"
              : isVisible
                ? `Remove ${tree.name} from view (progress stays saved)`
                : `Add ${tree.name} to your Skill Tree`,
            onClick: async () => {
              if (busyTreeId || isLastVisible) return;
              busyTreeId = tree.id;
              renderList();
              try {
                const payload = { tree_id: tree.id, visible: !isVisible };
                if (isInspectingOther) {
                  payload.learner_id = Number(appState.inspectingLearnerId);
                }
                const res = await apiFetch("/api/me/trees", {
                  method: "PUT",
                  body: payload,
                });
                await refreshLearnerState();
                if (!isVisible) {
                  appState.activeTreeId = tree.id;
                  showToast(`Added ${tree.name}.`);
                } else {
                  if (appState.activeTreeId === tree.id) {
                    const nextVis =
                      (res && Array.isArray(res.visible_tree_ids) && res.visible_tree_ids[0]) || null;
                    appState.activeTreeId = nextVis;
                  }
                  showToast(`Removed ${tree.name}. All progress is saved.`);
                }
                if (appState.view === "tree") {
                  renderTreeView({ resetView: true });
                } else if (appState.view === "home") {
                  renderHomeView();
                }
              } catch (err) {
                showToast((err && err.message) || "Could not update skill trees.", "error");
              } finally {
                busyTreeId = null;
                renderList();
              }
            },
          });

          const card = el(
            "div",
            {
              class: `tree-library-card${isVisible ? " is-visible" : ""}`,
              role: "listitem",
            },
            [
              el("div", { class: "tree-library-info" }, [
                el("div", { class: "tree-library-title-row" }, [
                  el("strong", { class: "tree-library-name", text: tree.name || tree.id }),
                  isVisible
                    ? el("span", { class: "badge accent", text: "Visible" })
                    : savedProgressBadge,
                ]),
                tree.description
                  ? el("p", { class: "tree-library-desc muted-copy", text: tree.description })
                  : null,
                el("div", {
                  class: "tree-library-meta muted-copy tabular",
                  text: `${domCount} ${domCount === 1 ? "domain" : "domains"} · ${skCount} ${skCount === 1 ? "skill" : "skills"}${isLastVisible ? " · Keep at least 1 tree visible" : ""}`,
                }),
              ]),
              el("div", { class: "tree-library-actions" }, [actionBtn]),
            ]
          );
          listEl.appendChild(card);
        }

        body.appendChild(listEl);
      };

      renderList();
    },
  });
}

function renderTreeSwitcher(allTrees, visibleTrees, activeTree) {
  const bar = document.getElementById("treeSwitcherBar");
  if (!bar) return;
  clear(bar);

  if (!allTrees || allTrees.length === 0) {
    bar.hidden = true;
    bar.classList.remove("has-manage-btn");
    return;
  }

  bar.hidden = false;
  if (allTrees.length === 1) {
    bar.classList.remove("has-manage-btn");
    bar.appendChild(
      el("h2", { class: "tree-switcher-title", text: (activeTree && activeTree.name) || "Skill Tree" })
    );
    return;
  }

  bar.classList.add("has-manage-btn");
  const scrollWrap = el("div", { class: "tree-switcher-scroll" });

  if (!visibleTrees || visibleTrees.length <= 1) {
    scrollWrap.appendChild(
      el("h2", { class: "tree-switcher-title", text: (activeTree && activeTree.name) || "Skill Tree" })
    );
  } else {
    const pivot = el("nav", {
      class: "tree-switcher-pivot",
      role: "tablist",
      "aria-label": "Skill trees",
    });
    for (const tree of visibleTrees) {
      const isActive = activeTree && tree.id === activeTree.id;
      pivot.appendChild(
        el("button", {
          type: "button",
          role: "tab",
          "aria-selected": isActive ? "true" : "false",
          class: `tree-switcher-tab${isActive ? " active" : ""}`,
          text: tree.name || tree.id,
          onClick: () => {
            if (appState.activeTreeId === tree.id) return;
            appState.activeTreeId = tree.id;
            renderTreeView({ resetView: true });
          },
        })
      );
    }
    scrollWrap.appendChild(pivot);
  }

  const hasMultipleVisible = visibleTrees && visibleTrees.length >= 2;
  const manageBtn = el("button", {
    type: "button",
    class: "metro-btn subtle tree-manage-btn",
    text: hasMultipleVisible ? "Manage Trees" : "+ Tree",
    "aria-label": hasMultipleVisible
      ? "Manage visible skill trees"
      : "Add another installed skill tree",
    title: hasMultipleVisible
      ? "Add or remove visible skill trees"
      : "Explore and add additional installed skill trees",
    onClick: () => openManageTreesDialog(),
  });

  bar.append(
    el("div", { class: "tree-switcher-spacer", "aria-hidden": "true" }),
    scrollWrap,
    el("div", { class: "tree-switcher-end" }, [manageBtn])
  );
}

function renderTreeView(opts = {}) {
  const banner = document.getElementById("inspectBanner");
  const mount = document.getElementById("skillTreeMount");
  const state = appState.learnerState;
  clear(banner);

  const isInspectingOther = isViewingOtherLearner();

  if (isInspectingOther) {
    banner.hidden = false;
    banner.appendChild(
      buildViewingBanner({
        name: userDisplayName(state && state.learner) || "team member",
        onBack: () => navigateTo("admin"),
      })
    );
  } else {
    banner.hidden = true;
  }

  const { allTrees, visibleTrees, activeTree, scopedState } = resolveTreesAndScope(state);
  renderTreeSwitcher(allTrees, visibleTrees, activeTree);

  const hasDomains = scopedState && Array.isArray(scopedState.domains) && scopedState.domains.length > 0;
  if (state && !hasDomains) {
    destroyTreeIfMounted();
    clear(mount);
    const canAuthor = canAuthorCurricula(appState.user);
    mount.appendChild(
      el("div", { class: "metro-slot tree-empty-state" }, [
        el("h3", { class: "slot-title", text: "No active curriculum packs" }),
        el("p", {
          class: "muted-copy",
          text: canAuthor
            ? "Enable an installed pack or install one from GitHub in Team → Curriculum & Sync."
            : "No curriculum packs are enabled right now. Ask an Org Admin to enable or install a pack.",
        }),
        canAuthor
          ? el("button", {
              type: "button",
              class: "metro-btn accent",
              text: "Open Curriculum & Sync",
              onClick: () => {
                appState.adminTab = "curriculum";
                navigateTo("admin");
              },
            })
          : null,
      ])
    );
    return;
  }

  if (!appState.treeController) {
    clear(mount);
    const rawCtrl = createSkillTree(mount, {
      onSelectSkill: (skillId) => openSkillModal(skillId),
      onSelectDomain: (domainId) => openDomainModal(domainId),
      onTakeQuiz: (domainId) => openQuizModal(domainId),
      onToggleActive: (skillId) => toggleActiveSkill(skillId),
    });
    const rawFocusDomain = rawCtrl.focusDomain;
    rawCtrl.focusDomain = (domainId) => {
      const fullTrees = (appState.learnerState && appState.learnerState.trees) || [];
      const ownerTree = fullTrees.find((t) => (t.domain_ids || []).includes(domainId));
      if (ownerTree && ownerTree.visible !== false && ownerTree.id !== appState.activeTreeId) {
        appState.activeTreeId = ownerTree.id;
        renderTreeView({ resetView: false });
      }
      return rawFocusDomain(domainId);
    };
    appState.treeController = rawCtrl;
  }
  if (scopedState) {
    appState.treeController.update(scopedState);
    if (opts.resetView && typeof appState.treeController.resetView === "function") {
      appState.treeController.resetView();
    }
    maybePlayMapCelebration(opts.sourceSkillIds || null, opts.replayMap || null);
  }
}

// ============================================================================
// Navigation, Header & Calm MFA Recommendation Prompt
// ============================================================================

const HEADER_SVG_NS = "http://www.w3.org/2000/svg";

function navIcon(name) {
  const svg = document.createElementNS(HEADER_SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const add = (tag, attrs) => {
    const n = document.createElementNS(HEADER_SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.appendChild(n);
  };
  if (name === "home") {
    add("path", { d: "M3 10.5 12 3l9 7.5" });
    add("path", { d: "M5 9.5V20h14V9.5" });
    add("path", { d: "M9.5 20v-6h5v6" });
  } else if (name === "globe") {
    add("circle", { cx: "12", cy: "12", r: "9" });
    add("path", { d: "M3 12h18" });
    add("path", { d: "M12 3a14.5 14.5 0 0 0 0 18 14.5 14.5 0 0 0 0-18" });
  } else if (name === "team") {
    add("circle", { cx: "9", cy: "8", r: "3.2" });
    add("path", { d: "M3 20v-1a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v1" });
    add("path", { d: "M16 4.6a3.2 3.2 0 0 1 0 6.2" });
    add("path", { d: "M18 14.4a5 5 0 0 1 3 4.6v1" });
  }
  return svg;
}

function headerIconBtn({ icon, label, active = false, count = 0, onClick }) {
  const ariaLabel = count > 0 ? `${label} (${count} pending)` : label;
  const btn = el("button", {
    type: "button",
    class: `icon-action-btn${active ? " active" : ""}`,
    title: ariaLabel,
    "aria-label": ariaLabel,
    "aria-current": active ? "page" : null,
    onClick,
  });
  btn.appendChild(navIcon(icon));
  if (count > 0) {
    btn.appendChild(
      el("span", {
        class: "nav-count-pip tabular",
        "aria-hidden": "true",
        text: count > 99 ? "99+" : String(count),
      })
    );
  }
  return btn;
}

// While viewing a report's Home or Skill Tree, header navigation stays on that
// person until "← Team" is used. Other views never carry an inspection target.
function currentInspectTarget() {
  if (appState.view !== "home" && appState.view !== "tree") return null;
  if (appState.inspectingLearnerId === null || appState.inspectingLearnerId === undefined) return null;
  if (appState.user && Number(appState.inspectingLearnerId) === Number(appState.user.id)) return null;
  return appState.inspectingLearnerId;
}

function renderMfaRecommendBanner() {
  const banner = document.getElementById("mfaRecommendBanner");
  if (!banner) return;
  clear(banner);

  const show = Boolean(
    appState.user &&
      appState.mfaSetupRecommended &&
      !appState.user.totp_enabled &&
      appState.view !== "login" &&
      appState.view !== "setup" &&
      appState.view !== "loading"
  );
  banner.hidden = !show;
  if (!show) return;

  banner.appendChild(
    el("div", { class: "mfa-recommend-inner" }, [
      el("span", {
        class: "mfa-recommend-copy",
        text: "Protect your account by enabling two-factor authentication (TOTP).",
      }),
      el("div", { class: "mfa-recommend-actions" }, [
        el("button", {
          type: "button",
          class: "metro-btn accent sm",
          text: "Set up 2FA",
          onClick: () => openSettingsFlyout({ openTotpSetup: true }),
        }),
        el("button", {
          type: "button",
          class: "metro-btn subtle sm",
          text: "Later",
          onClick: () => {
            appState.mfaSetupRecommended = false;
            renderMfaRecommendBanner();
          },
        }),
      ]),
    ])
  );
}

function renderHeader() {
  const nav = document.getElementById("headerNav");
  const ctx = document.getElementById("headerContext");
  const logoutBtn = document.getElementById("headerLogoutBtn");
  clear(nav);

  if (!appState.user) {
    nav.hidden = true;
    ctx.hidden = true;
    if (logoutBtn) logoutBtn.hidden = true;
    renderMfaRecommendBanner();
    return;
  }

  nav.hidden = false;
  ctx.hidden = false;
  if (logoutBtn) logoutBtn.hidden = false;
  clear(ctx);
  ctx.appendChild(document.createTextNode(userDisplayName(appState.user)));
  if (isSuperAdmin(appState.user)) {
    ctx.appendChild(el("span", { class: "badge subtle header-role-chip", text: "Org Admin" }));
  }

  const inspectTarget = currentInspectTarget();

  nav.appendChild(
    headerIconBtn({
      icon: "home",
      label: "Home",
      active: appState.view === "home",
      onClick: () => navigateTo("home", { learnerId: inspectTarget }),
    })
  );
  nav.appendChild(
    headerIconBtn({
      icon: "globe",
      label: "Skill Tree",
      active: appState.view === "tree",
      onClick: () => openTreeView(inspectTarget),
    })
  );
  if (canSeeTeamNav(appState.user)) {
    nav.appendChild(
      headerIconBtn({
        icon: "team",
        label: "Team",
        active: appState.view === "admin",
        count: getTeamPendingCount(appState.user),
        onClick: () => navigateTo("admin"),
      })
    );
  }
  renderMfaRecommendBanner();
}

function showSection(viewName) {
  appState.view = viewName;
  const map = {
    loading: "loadingView",
    setup: "setupView",
    login: "loginView",
    home: "homeView",
    tree: "treeView",
    admin: "adminView",
  };
  for (const [key, id] of Object.entries(map)) {
    const node = document.getElementById(id);
    if (node) node.hidden = key !== viewName;
  }
  renderHeader();
}

let navSeq = 0;

async function navigateTo(viewName, opts = {}) {
  const reqId = ++navSeq;
  if (viewName !== "tree") {
    destroyTreeIfMounted();
  }
  if (viewName === "setup") {
    showSection("setup");
    renderSetupView();
  } else if (viewName === "login") {
    showSection("login");
    renderLoginView();
  } else if (viewName === "home") {
    if (opts && Object.prototype.hasOwnProperty.call(opts, "learnerId")) {
      const target = opts.learnerId;
      appState.inspectingLearnerId =
        target === null || target === undefined || Number(target) === Number(appState.user?.id)
          ? null
          : Number(target);
    }
    showSection("home");
    try {
      await refreshLearnerState();
      if (reqId !== navSeq) return;
      renderHomeView();
    } catch (err) {
      if (reqId !== navSeq || err.sessionExpired) return;
      showToast(err.message || "Could not load Home.", "error");
      const homeEl = document.getElementById("homeView");
      if (homeEl) {
        clear(homeEl);
        homeEl.appendChild(
          el("div", { class: "metro-slot" }, [
            el("div", { class: "slot-body" }, [
              el("p", {
                class: "form-error",
                text: err.message || "Could not load progress right now.",
              }),
              el("button", {
                type: "button",
                class: "metro-btn accent sm",
                style: { marginTop: "10px" },
                text: "Retry",
                onClick: () => navigateTo("home", opts),
              }),
            ]),
          ])
        );
      }
    }
  } else if (viewName === "admin") {
    appState.inspectingLearnerId = null;
    showSection("admin");
    await renderGuideHub();
  }
}

async function openTreeView(learnerId = null) {
  const reqId = ++navSeq;
  destroyTreeIfMounted();
  appState.inspectingLearnerId =
    learnerId === null || learnerId === undefined || Number(learnerId) === Number(appState.user?.id)
      ? null
      : Number(learnerId);
  showSection("tree");
  try {
    await refreshLearnerState();
    if (reqId !== navSeq) return;
    renderTreeView();
  } catch (err) {
    if (reqId !== navSeq || err.sessionExpired) return;
    showToast(err.message || "Could not load skill tree.", "error");
    const mount = document.getElementById("skillTreeMount");
    if (mount) {
      clear(mount);
      mount.appendChild(
        el("div", { class: "metro-slot", style: { margin: "24px auto", maxWidth: "480px" } }, [
          el("div", { class: "slot-body" }, [
            el("p", {
              class: "form-error",
              text: err.message || "Could not load the skill tree right now.",
            }),
            el("button", {
              type: "button",
              class: "metro-btn accent sm",
              style: { marginTop: "10px" },
              text: "Retry",
              onClick: () => openTreeView(learnerId),
            }),
          ]),
        ])
      );
    }
  }
}

function applyBootstrapStatus(status) {
  if (!status || typeof status !== "object") return;
  if (status.custom_icons) setCustomIcons(status.custom_icons);
  appState.needsSetup = Boolean(status.needs_setup);
  appState.oidcProviders = Array.isArray(status.oidc_providers) ? status.oidc_providers : [];
  appState.oidcEnabled = Boolean(status.oidc_enabled || appState.oidcProviders.length > 0);
  appState.localAuthMode = status.local_auth_mode || "enabled";
}

async function performLogout(allDevices = false) {
  closeSettingsFlyout({ restoreFocus: false });
  try {
    await apiFetch(allDevices ? "/api/auth/logout-all" : "/api/auth/logout", { method: "POST" });
  } catch {
    // ignore
  }
  resetSessionState();
  try {
    const bs = await apiFetch("/api/auth/bootstrap-status");
    applyBootstrapStatus(bs);
  } catch (err) {
    showToast(err.message || "Could not reach server.", "error");
  }
  if (allDevices) {
    showToast("Signed out of all devices.");
  }
  await navigateTo(appState.needsSetup ? "setup" : "login");
}

async function routeAfterAuth(authRes) {
  const user = (authRes && authRes.user) || appState.user;
  if (!user) return navigateTo("login");
  if (user.must_change_password || (authRes && authRes.must_change_password)) {
    destroyTreeIfMounted();
    showSection("login");
    renderMustChangePasswordView();
    return;
  }
  if (authRes && authRes.mfa_setup_recommended) {
    appState.mfaSetupRecommended = true;
  }

  const defaultView = authRes && authRes.default_view;
  const activeCount = Number((authRes && authRes.active_skill_count) || 0);
  if (defaultView === "team" && canSeeTeamNav(user)) {
    await navigateTo("admin");
  } else if (defaultView === "home" || activeCount > 0) {
    await navigateTo("home");
  } else {
    await openTreeView(null);
  }
  maybeLaunchFirstTimeTour(user);
}

// ============================================================================
// Wire Hooks, Session Expiry, Chrome Events & Bootstrap
// ============================================================================

registerSessionResetHook(destroyTreeIfMounted);
registerAppHooks({
  navigateTo,
  openTreeView,
  routeAfterAuth,
  refreshLearnerState,
  refreshCurrentUser,
  renderTreeView,
  renderHeader,
  showSection,
  maybePlayMapCelebration,
  destroyTreeIfMounted,
  refreshGuideHub: renderGuideHub,
  logout: () => performLogout(false),
  logoutAllDevices: () => performLogout(true),
});

setSessionExpiredHandler(async () => {
  resetSessionState();
  showToast("Session expired. Please sign in again.", "error");
  try {
    const status = await apiFetch("/api/auth/bootstrap-status");
    applyBootstrapStatus(status);
  } catch {
    // ignore transient offline error
  }
  await navigateTo(appState.needsSetup ? "setup" : "login");
});

function bindChromeEvents() {
  const headerLogoutBtn = document.getElementById("headerLogoutBtn");
  if (headerLogoutBtn) {
    headerLogoutBtn.addEventListener("click", () => {
      performLogout(false);
    });
  }
  document.getElementById("settingsToggleBtn").addEventListener("click", () => {
    const flyout = document.getElementById("settingsFlyout");
    if (flyout.classList.contains("open")) closeSettingsFlyout();
    else openSettingsFlyout();
  });
  document.getElementById("settingsCloseBtn").addEventListener("click", closeSettingsFlyout);
  document.getElementById("settingsBackdrop").addEventListener("click", closeSettingsFlyout);

  [
    ["skillModalClose", "skillModalBackdrop"],
    ["signoffModalClose", "signoffModalBackdrop"],
    ["quizModalClose", "quizModalBackdrop"],
    ["dialogModalClose", "dialogModalBackdrop"],
  ].forEach(([closeId, backdropId]) => {
    document.getElementById(closeId).addEventListener("click", () => closeModal(backdropId));
    document.getElementById(backdropId).addEventListener("click", (evt) => {
      if (evt.target.id === backdropId) closeModal(backdropId);
    });
  });

  document.addEventListener("keydown", (evt) => {
    if (evt.key === "Escape") {
      if (document.getElementById("settingsFlyout").classList.contains("open")) {
        closeSettingsFlyout();
        return;
      }
      if (modalStack.length > 0) {
        const top = modalStack[modalStack.length - 1];
        closeModal(top.backdropId);
      }
    }
  });
  let lastWakeSyncAt = 0;
  let wakeSyncInFlight = false;
  async function syncOnWake() {
    if (!appState.user || appState.user.must_change_password) return;
    if (appState.view !== "home" && appState.view !== "tree" && appState.view !== "admin") return;
    if (modalStack.length > 0) return;
    const flyout = document.getElementById("settingsFlyout");
    if (flyout && flyout.classList.contains("open")) return;
    const activeEl = document.activeElement;
    if (
      activeEl instanceof HTMLElement &&
      (activeEl.tagName === "INPUT" ||
        activeEl.tagName === "TEXTAREA" ||
        activeEl.tagName === "SELECT" ||
        activeEl.isContentEditable)
    ) {
      return;
    }
    const nowMs = Date.now();
    if (wakeSyncInFlight || nowMs - lastWakeSyncAt < 5000) return;
    lastWakeSyncAt = nowMs;
    wakeSyncInFlight = true;
    try {
      await refreshCurrentUser();
      if (appState.view === "home") {
        await refreshLearnerState();
        renderHomeView();
      } else if (appState.view === "tree") {
        await refreshLearnerState();
        renderTreeView();
      } else if (appState.view === "admin" && appState.adminTab === "overview") {
        await renderGuideHub();
      }
    } catch {
      // Transient background refresh errors are non-fatal
    } finally {
      wakeSyncInFlight = false;
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncOnWake();
  });
  window.addEventListener("pageshow", (evt) => {
    if (evt && evt.persisted) syncOnWake();
  });
  window.addEventListener("online", () => {
    syncOnWake();
  });
}

async function connectAndRoute() {
  try {
    const status = await apiFetch("/api/auth/bootstrap-status");
    applyBootstrapStatus(status);

    if (appState.needsSetup) {
      await navigateTo("setup");
      return;
    }

    try {
      const me = await apiFetch("/api/auth/me");
      appState.user = me.user || me;
      if (me.mfa_setup_recommended) {
        appState.mfaSetupRecommended = true;
      }
      syncThemeFromUser(appState.user);
      await routeAfterAuth(me);
    } catch (err) {
      if (err && (err.status === 401 || err.sessionExpired)) {
        await navigateTo("login");
        return;
      }
      throw err;
    }
  } catch (err) {
    showSection("loading");
    const loadingCard = document.querySelector("#loadingView .slot-body");
    if (loadingCard) {
      clear(loadingCard);
      loadingCard.appendChild(
        el("p", { class: "form-error", text: `Unable to reach server: ${err.message}` })
      );
      loadingCard.appendChild(
        el("button", {
          type: "button",
          class: "metro-btn accent sm",
          text: "Retry connection",
          onClick: async (evt) => {
            const btn = evt.currentTarget;
            btn.disabled = true;
            btn.textContent = "Connecting…";
            await connectAndRoute();
          },
        })
      );
    }
  }
}

async function boot() {
  bindChromeEvents();
  try {
    const rawCache = localStorage.getItem(THEME_CACHE_KEY);
    if (rawCache) {
      const cached = JSON.parse(rawCache);
      if (cached && typeof cached === "object") {
        if (cached.mode === "light" || cached.mode === "dark") {
          appState.themeSettings.theme = cached.mode;
        }
        if (cached.accent && /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(cached.accent)) {
          appState.themeSettings.accentColor = cached.accent;
        }
      }
    }
  } catch {
    // Ignore storage access errors
  }
  await discoverAndLoadThemes();
  applyThemeAndAccent(appState.themeSettings);
  await connectAndRoute();
}

boot();
