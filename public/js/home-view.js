/**
 * WorkCurriculum — Home Dashboard (Progress band, Focus slots & calm recognition)
 */

import { createBadgeSvg, formatBadgeTitle } from "../badges.js?v=46";
import { apiFetch } from "./api.js?v=46";
import {
  formatLevel,
  formatModalityLabel,
  isIndividualTrack,
  isSafeHttpsUrl,
} from "./constants.js?v=46";
import { openDomainModal, openSignoffModal, openSkillModal } from "./modals.js?v=46";
import { extractSkillMinRefs, openQuizModal } from "./quiz-modal.js?v=46";
import {
  appHooks,
  appState,
  badgeKeyFor,
  getDomainById,
  getSkillById,
  isViewingOtherLearner,
  isViewingOwnLearnerState,
  prefersReducedMotion,
  registerSessionResetHook,
  userDisplayName,
} from "./state.js?v=46";
import {
  buildPrivateTrackChip,
  buildViewingBanner,
  clear,
  el,
  iconActionButton,
  openDialogModal,
  showToast,
} from "./ui-kit.js?v=46";

export async function acknowledgeCelebrations(scope, sourceSkillIds = null) {
  if (!isViewingOwnLearnerState()) return;
  const body = { scope };
  if (Array.isArray(sourceSkillIds) && sourceSkillIds.length > 0) {
    body.source_skill_ids = sourceSkillIds;
  }
  try {
    const res = await apiFetch("/api/me/celebrations/ack", {
      method: "POST",
      body,
    });
    if (res && res.celebrations && appState.learnerState) {
      appState.learnerState.celebrations = res.celebrations;
    }
  } catch {
    // Non-fatal if offline or transient
  }
}

export function showShineToast(badgeObj, headline, subline = "") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const tier = badgeObj?.kind === "domain" ? "domain" : badgeObj?.tier || "solid";
  const banner = el(
    "div",
    {
      class: `toast-banner toast-banner--shine toast-banner--shine-${tier}`,
      role: "status",
    },
    [
      badgeObj
        ? el("span", { class: "toast-shine-badge" }, [
            createBadgeSvg(badgeObj, { size: badgeObj.kind === "domain" ? 40 : 36 }),
          ])
        : null,
      el("div", { class: "toast-shine-copy" }, [
        el("strong", { text: headline }),
        subline ? el("span", { class: "muted-copy", text: subline }) : null,
      ]),
    ]
  );
  container.appendChild(banner);
  setTimeout(() => {
    banner.classList.add("is-fading");
    setTimeout(() => banner.remove(), 260);
  }, 4400);
}

let homeCelebrationTimers = [];

export function clearHomeCelebrationTimers() {
  for (const t of homeCelebrationTimers) clearTimeout(t);
  homeCelebrationTimers = [];
}

/**
 * Calm Home recognition: newly earned badges stamp in on the rail (≤ 2 s total)
 * and at most one quiet shine toast names the real capability event.
 */
export function playHomeCelebration(shine, refs) {
  if (!shine) return;
  clearHomeCelebrationTimers();

  const reduced = prefersReducedMotion();
  const newBadgeKeys = Array.isArray(shine.new_badge_keys) ? shine.new_badge_keys : [];
  const newDomainIds = Array.isArray(shine.new_domain_badge_ids) ? shine.new_domain_badge_ids : [];
  const firstMentorSkill = shine.first_mentor_skill_name || null;

  const badgeBtnByKey = (refs && refs.badgeBtnByKey) || new Map();
  const matched = [];
  for (const key of newBadgeKeys) {
    const btn = badgeBtnByKey.get(key);
    if (btn) matched.push({ key, btn });
  }

  if (matched.length > 0 && refs.badgeScrollTrack) {
    try {
      refs.badgeScrollTrack.scrollTo({ left: 0, behavior: reduced ? "auto" : "smooth" });
    } catch {
      refs.badgeScrollTrack.scrollLeft = 0;
    }
    matched.forEach(({ key, btn }, idx) => {
      const cls = key.startsWith("domain:")
        ? "home-badge-btn--shine-domain"
        : key.endsWith(":gold")
          ? "home-badge-btn--shine-gold"
          : "home-badge-btn--shine-solid";
      const delay = reduced ? 0 : 100 + Math.min(idx * 100, 300);
      homeCelebrationTimers.push(setTimeout(() => btn.classList.add(cls), delay));
    });
    homeCelebrationTimers.push(
      setTimeout(() => {
        for (const { btn } of matched) {
          btn.classList.remove(
            "home-badge-btn--shine-solid",
            "home-badge-btn--shine-gold",
            "home-badge-btn--shine-domain"
          );
        }
      }, 1800)
    );
  }

  // One quiet toast, most meaningful event first
  const state = appState.learnerState;
  const badges = (state && Array.isArray(state.badges) && state.badges) || [];
  const badgeByKey = new Map(badges.map((b) => [badgeKeyFor(b), b]));
  if (firstMentorSkill) {
    const goldKey = newBadgeKeys.find((k) => k.endsWith(":gold"));
    showShineToast(
      goldKey ? badgeByKey.get(goldKey) || null : null,
      "Peer Mentor",
      `You can now sign off peers up to 3.0 in ${firstMentorSkill}.`
    );
  } else if (newDomainIds.length > 0) {
    const names = newDomainIds
      .map((did) => getDomainById(did)?.name || did)
      .slice(0, 2)
      .join(", ");
    const domKey = newBadgeKeys.find((k) => k.startsWith("domain:"));
    showShineToast(domKey ? badgeByKey.get(domKey) || null : null, `Domain complete: ${names}`);
  } else if (matched.length > 0) {
    const first = badgeByKey.get(matched[0].key) || null;
    const matchedSkill = first && first.id ? getSkillById(first.id) : null;
    const isMatchedWork = matchedSkill && matchedSkill.skill_type === "work_activity";
    const tierWord = matched[0].key.endsWith(":gold")
      ? "Advanced (4.0)"
      : matched[0].key.endsWith(":preview")
        ? "Foundations (2.0)"
        : isMatchedWork
          ? "Entrusted (3.0)"
          : "Proficient (3.0)";
    const skillName = (first && first.name) || "";
    showShineToast(
      first,
      matched.length > 1 ? `${matched.length} skills recognized` : tierWord,
      matched.length > 1 ? "" : skillName
    );
  }
}

const MAX_FOCUS_DOMAINS = 2;
const MAX_FOCUS_SKILLS_PER_DOMAIN = 2;

async function commitToggleActiveSkill(skillId) {
  return apiFetch("/api/active-skills/toggle", {
    method: "POST",
    body: { skill_id: skillId },
  });
}

async function refreshAfterFocusChange(toastMsg, refreshSkillId = null) {
  await appHooks.refreshLearnerState();
  if (appState.view === "home") {
    renderHomeView();
  } else if (appState.view === "tree" && appState.treeController) {
    appHooks.renderTreeView();
  }
  const skillBackdrop = document.getElementById("skillModalBackdrop");
  if (refreshSkillId && skillBackdrop && !skillBackdrop.hidden) {
    openSkillModal(refreshSkillId);
  }
  if (toastMsg) showToast(toastMsg);
}

export async function toggleActiveSkill(skillId) {
  if (isViewingOtherLearner()) {
    const who = userDisplayName(appState.learnerState?.learner) || "This person";
    showToast(`${who} chooses their own focus. They can set it from their own account.`, "error");
    return;
  }

  const state = appState.learnerState;
  const targetSkill = getSkillById(skillId);
  if (!state || !targetSkill) return;

  // Unpinning always happens immediately with zero friction
  if (targetSkill.is_active) {
    try {
      await commitToggleActiveSkill(skillId);
      await refreshAfterFocusChange("Removed from focus.", skillId);
    } catch (err) {
      showToast(err.message, "error");
    }
    return;
  }

  // Enforce WIP = max 2 domains, max 2 skills per domain via a 1-click swap
  const allSkills = state.skills || [];
  const activeIds = new Set(state.active_skill_ids || []);
  const pinnedByDomain = new Map();
  for (const s of allSkills) {
    if (!activeIds.has(s.id)) continue;
    if (!pinnedByDomain.has(s.domain_id)) pinnedByDomain.set(s.domain_id, []);
    pinnedByDomain.get(s.domain_id).push(s);
  }

  const targetDomId = targetSkill.domain_id;
  const targetDom = getDomainById(targetDomId);
  const targetDomName = (targetDom && targetDom.name) || targetDomId;
  const currentInDomain = pinnedByDomain.get(targetDomId) || [];

  // Case 1: Already 2 skills focused in this domain -> 1-tap skill swap
  if (currentInDomain.length >= MAX_FOCUS_SKILLS_PER_DOMAIN) {
    openDialogModal({
      eyebrow: `Focus · ${targetDomName}`,
      title: `Swap a skill in ${targetDomName}?`,
      renderBody: (body, close) => {
        body.appendChild(
          el("p", {
            class: "muted-copy",
            text: `Focusing on ${MAX_FOCUS_SKILLS_PER_DOMAIN} skills at a time in ${targetDomName} makes it easier to finish them. Pick one to swap out for “${targetSkill.name}”:`,
          })
        );
        const list = el("div", { class: "slot-body" });
        let swapping = false;
        const swapBtns = [];
        currentInDomain.forEach((existing) => {
          const btn = el(
            "button",
            {
              type: "button",
              class: "metro-btn",
              style: { justifyContent: "space-between", width: "100%" },
              onClick: async () => {
                if (swapping) return;
                swapping = true;
                swapBtns.forEach((b) => {
                  b.disabled = true;
                });
                try {
                  await commitToggleActiveSkill(existing.id);
                  await commitToggleActiveSkill(skillId);
                  close();
                  await refreshAfterFocusChange(`Swapped in “${targetSkill.name}”.`, skillId);
                } catch (err) {
                  swapping = false;
                  swapBtns.forEach((b) => {
                    b.disabled = false;
                  });
                  showToast(err.message, "error");
                }
              },
            },
            [
              el("span", { text: `Swap out: ${existing.name}` }),
              el("span", { class: "badge tabular", text: formatLevel(existing.effective_level) }),
            ]
          );
          swapBtns.push(btn);
          list.appendChild(btn);
        });
        body.appendChild(list);
        body.appendChild(
          el("div", { class: "card-actions-row" }, [
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "Keep current focus",
              onClick: () => close(),
            }),
          ])
        );
      },
    });
    return;
  }

  // Case 2: New domain while 2 domains are already active -> 1-tap domain swap
  if (!pinnedByDomain.has(targetDomId) && pinnedByDomain.size >= MAX_FOCUS_DOMAINS) {
    openDialogModal({
      eyebrow: `Focus · ${MAX_FOCUS_DOMAINS} active domains`,
      title: `Focus on ${targetDomName} instead?`,
      renderBody: (body, close) => {
        body.appendChild(
          el("p", {
            class: "muted-copy",
            text: `Focus is limited to ${MAX_FOCUS_DOMAINS} domains at a time. Choose a domain to pause while you focus on “${targetSkill.name}”:`,
          })
        );
        const list = el("div", { class: "slot-body" });
        let swapping = false;
        const swapBtns = [];
        for (const [domId, domSkills] of pinnedByDomain.entries()) {
          const dom = getDomainById(domId);
          const domLabel = (dom && dom.name) || domId;
          const skillNames = domSkills.map((s) => s.name).join(", ");
          const btn = el(
            "button",
            {
              type: "button",
              class: "metro-btn",
              style: { justifyContent: "space-between", width: "100%", textAlign: "left" },
              onClick: async () => {
                if (swapping) return;
                swapping = true;
                swapBtns.forEach((b) => {
                  b.disabled = true;
                });
                try {
                  for (const oldSkill of domSkills) {
                    await commitToggleActiveSkill(oldSkill.id);
                  }
                  await commitToggleActiveSkill(skillId);
                  close();
                  await refreshAfterFocusChange(`Switched focus to ${targetDomName}.`, skillId);
                } catch (err) {
                  swapping = false;
                  swapBtns.forEach((b) => {
                    b.disabled = false;
                  });
                  showToast(err.message, "error");
                }
              },
            },
            [
              el("span", { text: `Pause ${domLabel}` }),
              el("span", { class: "muted-copy", text: skillNames }),
            ]
          );
          swapBtns.push(btn);
          list.appendChild(btn);
        }
        body.appendChild(list);
        body.appendChild(
          el("div", { class: "card-actions-row" }, [
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "Keep current focus",
              onClick: () => close(),
            }),
          ])
        );
      },
    });
    return;
  }

  // Within WIP limits -> pin directly
  try {
    await commitToggleActiveSkill(skillId);
    await refreshAfterFocusChange("Added to focus.", skillId);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function getVisibleDomainIdSet(state) {
  const trees = Array.isArray(state && state.trees) ? state.trees : [];
  if (trees.length === 0) return null;
  let visibleTrees = trees.filter((t) => t.visible !== false);
  if (visibleTrees.length === 0) visibleTrees = [trees[0]];
  const set = new Set();
  for (const t of visibleTrees) {
    for (const did of t.domain_ids || []) set.add(did);
  }
  return set;
}

export function selectHomeFocusGroups(state) {
  const skills = state.skills || [];
  const activeIds = state.active_skill_ids || [];
  const visibleDomainIds = getVisibleDomainIdSet(state);
  const skillById = new Map(skills.map((s) => [s.id, s]));

  // 1. Pinned skills always take precedence (preserving pin order, capped at 2 domains x 2 skills)
  const groupsMap = new Map(); // domain_id -> [{ skill, source: "pinned" | "recent" }]
  const domainOrder = [];

  for (const sid of activeIds) {
    const sk = skillById.get(sid);
    if (!sk) continue;
    if (visibleDomainIds && !visibleDomainIds.has(sk.domain_id)) continue;
    const domId = sk.domain_id;
    if (!groupsMap.has(domId)) {
      if (domainOrder.length >= MAX_FOCUS_DOMAINS) continue;
      groupsMap.set(domId, []);
      domainOrder.push(domId);
    }
    const bucket = groupsMap.get(domId);
    if (bucket.length < MAX_FOCUS_SKILLS_PER_DOMAIN) {
      bucket.push({ skill: sk, source: "pinned" });
    }
  }

  // 2. Fallback: fill remaining slots with most recently progressed in-progress skills (< 4.0)
  const usedIds = new Set();
  for (const bucket of groupsMap.values()) {
    bucket.forEach((item) => usedIds.add(item.skill.id));
  }

  const recentCandidates = skills
    .filter((s) => {
      if (usedIds.has(s.id)) return false;
      if (visibleDomainIds && !visibleDomainIds.has(s.domain_id)) return false;
      if (s.status !== "unlocked" && s.status !== "mastered") return false;
      const eff = Number(s.effective_level || 0);
      const prop = Number(s.pending_proposed_level || 0);
      const inProgress = (eff > 0 && eff < 4.0) || prop > eff;
      return inProgress && Boolean(s.last_activity_at);
    })
    .sort((a, b) => String(b.last_activity_at || "").localeCompare(String(a.last_activity_at || "")));

  // First top up already-selected focus domains (up to 2 skills each)
  for (const sk of recentCandidates) {
    const bucket = groupsMap.get(sk.domain_id);
    if (bucket && bucket.length < MAX_FOCUS_SKILLS_PER_DOMAIN) {
      bucket.push({ skill: sk, source: "recent" });
      usedIds.add(sk.id);
    }
  }

  // Then fill any remaining domain slots (up to 2 domains total)
  for (const sk of recentCandidates) {
    if (usedIds.has(sk.id)) continue;
    const domId = sk.domain_id;
    if (!groupsMap.has(domId)) {
      if (domainOrder.length >= MAX_FOCUS_DOMAINS) continue;
      groupsMap.set(domId, []);
      domainOrder.push(domId);
    }
    const bucket = groupsMap.get(domId);
    if (bucket.length < MAX_FOCUS_SKILLS_PER_DOMAIN) {
      bucket.push({ skill: sk, source: "recent" });
      usedIds.add(sk.id);
    }
  }

  return domainOrder
    .map((domId) => ({
      domain: getDomainById(domId),
      domainId: domId,
      items: groupsMap.get(domId) || [],
    }))
    .filter((g) => g.items.length > 0);
}

export function getNextTargetInfo(skill) {
  const lvl = Number(skill.effective_level || 0);
  const scale = skill.scale || {};
  const isWork = skill.skill_type === "work_activity";
  const tierCriteria = (key) => {
    const t = scale[key];
    return t && Array.isArray(t.criteria) ? t.criteria.filter(Boolean) : [];
  };

  if (lvl >= 4.0) {
    return {
      isMastered: true,
      targetKey: "4.0",
      heading: "Advanced (4.0)",
      sub:
        skill.peer_mentorable === false
          ? "Advanced transfer, system improvement, or mentoring."
          : "You can sign off peers up to 3.0 in this skill.",
      criteria: [],
    };
  }
  if (lvl >= 3.0) {
    return {
      isMastered: false,
      targetKey: "4.0",
      heading: `${isWork ? "Entrusted" : "Proficient"} (${formatLevel(lvl)}) \u00b7 Next: Advanced (4.0)`,
      sub: "Transfer, synthesis, or mentoring",
      criteria: tierCriteria("4.0"),
    };
  }
  if (lvl >= 2.0) {
    const currentLabel = isWork && lvl === 2.5 ? "With review" : "Foundations";
    return {
      isMastered: false,
      targetKey: "3.0",
      heading: `${currentLabel} (${formatLevel(lvl)}) \u00b7 Next: ${isWork ? "Entrusted" : "Proficient"} (3.0)`,
      sub: isWork ? "Do the real work end-to-end" : "Do it independently",
      criteria: tierCriteria("3.0"),
    };
  }
  return {
    isMastered: false,
    targetKey: "2.0",
    heading:
      lvl > 0
        ? `In progress (${formatLevel(lvl)}) \u00b7 Next: Foundations (2.0)`
        : "Next: Foundations (2.0)",
    sub: "Core knowledge and basics",
    criteria: tierCriteria("2.0"),
  };
}

function activeTreeFor(state) {
  const trees = Array.isArray(state && state.trees) ? state.trees : [];
  const visible = trees.filter((t) => t.visible !== false);
  const pool = visible.length > 0 ? visible : trees;
  return pool.find((t) => t.id === appState.activeTreeId) || pool[0] || null;
}

export function computeProgressFallback(state, tree) {
  const skills = Array.isArray(state.skills) ? state.skills : [];
  const domains = Array.isArray(state.domains) ? state.domains : [];
  const domainIds = tree && Array.isArray(tree.domain_ids) ? new Set(tree.domain_ids) : null;
  const treeSkills = domainIds ? skills.filter((s) => domainIds.has(s.domain_id)) : skills;
  const treeDomains = domainIds ? domains.filter((d) => domainIds.has(d.id)) : domains;
  const levelOf = (s) => Number(s.effective_level || 0);
  const domainsComplete = treeDomains.filter((d) => {
    const inDomain = treeSkills.filter((s) => s.domain_id === d.id);
    return inDomain.length > 0 && inDomain.every((s) => levelOf(s) >= 3.0);
  }).length;
  return {
    foundations_count: treeSkills.filter((s) => levelOf(s) >= 2.0).length,
    proficient_count: treeSkills.filter((s) => levelOf(s) >= 3.0).length,
    advanced_count: treeSkills.filter((s) => levelOf(s) >= 4.0).length,
    domains_complete_count: domainsComplete,
    domains_total: treeDomains.length,
    skills_total: treeSkills.length,
  };
}

function progressLine(state, tree) {
  const treeId = tree ? tree.id : appState.activeTreeId;
  const summary = state.progress_summary?.by_tree?.[treeId] || computeProgressFallback(state, tree);
  const complete = Number(summary.domains_complete_count || 0);
  const parts = [
    `${Number(summary.proficient_count || 0)} proficient`,
    `${Number(summary.advanced_count || 0)} advanced`,
    `${complete} ${complete === 1 ? "domain" : "domains"} complete`,
  ];
  return el("p", { class: "progress-band-summary tabular" }, [
    el("strong", { text: (tree && tree.name) || "Skill progress" }),
    el("span", { text: ` \u00b7 ${parts.join(" \u00b7 ")}` }),
  ]);
}

// One quiet line per visible tree (active tree first); counts are never summed across trees.
function buildProgressBand(state, badgeRail) {
  const trees = Array.isArray(state.trees) ? state.trees : [];
  const visible = trees.filter((t) => t.visible !== false);
  const pool = visible.length > 0 ? visible : trees;
  const active = activeTreeFor(state);
  const ordered = active ? [active, ...pool.filter((t) => t.id !== active.id)] : pool;
  const lines = ordered.length > 0 ? ordered.map((t) => progressLine(state, t)) : [progressLine(state, null)];
  return el("div", { class: "metro-slot progress-band" }, [
    el("div", { class: "progress-band-line" }, [el("span", { class: "eyebrow", text: "Progress" }), ...lines]),
    badgeRail,
  ]);
}

export function renderHomeView() {
  clearHomeCelebrationTimers();
  const container = document.getElementById("homeView");
  clear(container);
  const state = appState.learnerState;
  if (!state) return;

  const skills = state.skills || [];

  const viewingOther = isViewingOtherLearner();
  if (viewingOther) {
    container.appendChild(
      el("div", { class: "inspect-banner inspect-banner--inline" }, [
        buildViewingBanner({
          name: userDisplayName(state.learner) || "team member",
          onBack: () => appHooks.navigateTo("admin"),
        }),
      ])
    );
  }

  const earnedBadges = Array.isArray(state.badges) ? state.badges : [];
  let badgeRail = null;
  let badgeScrollTrack = null;
  const badgeBtnByKey = new Map();
  if (earnedBadges.length > 0) {
    badgeScrollTrack = el("div", {
      class: "home-badge-scroll",
      role: "list",
      "aria-label": `${earnedBadges.length} earned badge${earnedBadges.length === 1 ? "" : "s"}, most recent first`,
    });
    for (const b of earnedBadges) {
      const label = formatBadgeTitle(b);
      const btn = el("button", {
        type: "button",
        class: `home-badge-btn home-badge-btn--${b.kind === "domain" ? "domain" : "skill"}`,
        role: "listitem",
        title: label,
        "aria-label": label,
        onClick: () => {
          if (b.kind === "domain") {
            openDomainModal(b.id);
          } else {
            openSkillModal(b.id);
          }
        },
      });
      btn.appendChild(createBadgeSvg(b, { size: b.kind === "domain" ? 44 : 40 }));
      badgeBtnByKey.set(badgeKeyFor(b), btn);
      badgeScrollTrack.appendChild(btn);
    }
    badgeRail = el("div", { class: "home-badge-rail" }, [badgeScrollTrack]);
  }

  // 1. Quiet per-tree Progress band (self-Home only; never summed across trees)
  if (isViewingOwnLearnerState()) {
    container.appendChild(buildProgressBand(state, badgeRail));
  } else if (badgeRail) {
    container.appendChild(el("div", { class: "metro-slot progress-band" }, [badgeRail]));
  }

  // First-visit calm recognition (own Home only)
  const pendingHome =
    isViewingOwnLearnerState() && state.celebrations?.pending_home?.has_any
      ? state.celebrations.pending_home
      : null;
  if (pendingHome) {
    const shineCopy = { ...pendingHome };
    state.celebrations.pending_home.has_any = false;
    acknowledgeCelebrations("home");
    requestAnimationFrame(() => {
      playHomeCelebration(shineCopy, { badgeScrollTrack, badgeBtnByKey });
    });
  }

  // 2. Current Focus (Strict WIP: max 2 domains, max 2 skills per domain, expanded next steps)
  const focusGroups = selectHomeFocusGroups(state);

  if (focusGroups.length === 0) {
    container.appendChild(
      el("div", { class: "metro-slot home-empty-focus" }, [
        el("span", { class: "eyebrow", text: "Ready to begin" }),
        el("h2", { text: "Choose what you want to work on next" }),
        el("p", {
          class: "muted-copy",
          text: "Explore the Skill Tree to pick up to 2 domains and 2 skills per domain. Once you start, your next steps and matching resources appear here.",
        }),
        el("button", {
          type: "button",
          class: "metro-btn accent",
          text: "Explore skill tree",
          onClick: () => appHooks.openTreeView(appState.inspectingLearnerId),
        }),
      ])
    );
    return;
  }

  const totalFocusSkills = focusGroups.reduce((sum, g) => sum + g.items.length, 0);
  container.appendChild(
    el("div", { class: "section-header" }, [
      el("div", {}, [
        el("span", { class: "eyebrow", text: "Current Focus" }),
        el("h2", {
          class: "section-title",
          text: `Up Next (${totalFocusSkills} skill${totalFocusSkills === 1 ? "" : "s"} across ${focusGroups.length} domain${focusGroups.length === 1 ? "" : "s"})`,
        }),
      ]),
    ])
  );

  // Precompute downstream dependents within each domain for relationship cues
  const downstreamBySkill = new Map();
  for (const s of skills) {
    for (const ref of extractSkillMinRefs(s.unlock_rules)) {
      if (!downstreamBySkill.has(ref.skill_id)) downstreamBySkill.set(ref.skill_id, []);
      downstreamBySkill.get(ref.skill_id).push(s);
    }
  }

  const canPinSelf = isViewingOwnLearnerState();

  function buildFocusSkillCard(entry, { nestedUnderParentId = null } = {}) {
    const { skill, source } = entry;
    const nextInfo = getNextTargetInfo(skill);

    const pillClass =
      skill.status === "locked_suspended"
        ? "level-pill suspended"
        : skill.effective_level >= 4.0
          ? "level-pill mastered"
          : skill.effective_level >= 3.0
            ? "level-pill proficient"
            : "level-pill";

    const statusBadges = el("div", { class: "chip-list" });
    statusBadges.appendChild(
      el("span", {
        class: source === "pinned" ? "badge accent" : "badge",
        text: source === "pinned" ? "★ Focused" : "Recent progress",
      })
    );
    if (isIndividualTrack(skill)) {
      statusBadges.appendChild(buildPrivateTrackChip());
    }
    const isWorkActivity = skill.skill_type === "work_activity";
    const effLvl = Number(skill.effective_level || 0);
    const hasWorkContexts = Array.isArray(skill.work_context) && skill.work_context.length > 0;
    if (skill.status !== "locked_suspended" && isWorkActivity && effLvl === 2.5) {
      statusBadges.appendChild(el("span", { class: "badge info", text: "With review" }));
    }
    if (
      skill.status !== "locked_suspended" &&
      isWorkActivity &&
      effLvl >= 2.0 &&
      hasWorkContexts
    ) {
      statusBadges.appendChild(
        el("span", {
          class: effLvl >= 3.0 ? "badge success" : "badge accent",
          text: effLvl >= 3.0 ? "Entrusted" : "Cleared for supervised work",
        })
      );
    }
    if (skill.status === "locked_suspended") {
      statusBadges.appendChild(
        el("span", { class: "badge warning", text: `Paused at ${formatLevel(skill.achieved_level)}` })
      );
    }
    const pendingReq = skill.approval && skill.approval.pending_request ? skill.approval.pending_request : null;
    if (
      (skill.status === "unlocked" || skill.status === "mastered") &&
      pendingReq &&
      Number(pendingReq.target_level) > Number(skill.effective_level || 0)
    ) {
      statusBadges.appendChild(
        el("span", {
          class: "badge warning",
          text: `Proposed ${formatLevel(pendingReq.target_level)} · awaiting ${pendingReq.approver_name || "reviewer"}`,
        })
      );
    } else if (
      (skill.status === "unlocked" || skill.status === "mastered") &&
      Number(skill.pending_proposed_level) > Number(skill.effective_level || 0)
    ) {
      statusBadges.appendChild(
        el("span", {
          class: "badge warning",
          text: `Proposed ${formatLevel(skill.pending_proposed_level)}`,
        })
      );
    }
    if (skill.pending_peer_endorsement) {
      const p = skill.pending_peer_endorsement;
      statusBadges.appendChild(
        el("span", {
          class: "badge info",
          text: `${p.count}/${p.required} Peer → ${formatLevel(p.target_level)}`,
        })
      );
    }

    // Subtle prerequisite / unlock relationship cue
    const prereqRefs = extractSkillMinRefs(skill.unlock_rules).filter(
      (r) => r.skill_id !== nestedUnderParentId
    );
    const downSkills = (downstreamBySkill.get(skill.id) || []).filter(
      (ds) => ds.domain_id === skill.domain_id
    );
    const relParts = [];
    if (prereqRefs.length > 0) {
      const names = prereqRefs.slice(0, 2).map((r) => {
        const pSk = getSkillById(r.skill_id);
        return (pSk && pSk.name) || r.skill_id;
      });
      relParts.push(`Builds on ${names.join(" & ")}`);
    }
    if (downSkills.length > 0) {
      const names = downSkills.slice(0, 2).map((ds) => ds.name);
      const more = downSkills.length > 2 ? ` +${downSkills.length - 2}` : "";
      relParts.push(`Unlocks ${names.join(", ")}${more}`);
    }

    // Auto-expanded Next Target box + inline resources
    const nextBoxChildren = [
      el("div", { class: "focus-next-head" }, [
        el("span", { class: "focus-next-title", text: nextInfo.heading }),
        el("span", { class: "muted-copy", text: nextInfo.sub }),
      ]),
    ];

    if (nextInfo.criteria.length > 0) {
      nextBoxChildren.push(
        el(
          "ul",
          { class: "focus-next-bullets" },
          nextInfo.criteria.map((line) => el("li", { text: line }))
        )
      );
    }

    if (
      skill.status !== "locked_suspended" &&
      isWorkActivity &&
      effLvl >= 2.0 &&
      hasWorkContexts &&
      !nextInfo.isMastered
    ) {
      const ctxPreview = skill.work_context.slice(0, 2);
      const moreCtx = skill.work_context.length > 2 ? ` (+${skill.work_context.length - 2} more)` : "";
      nextBoxChildren.push(
        el("div", { class: "focus-work-context-cue", style: { marginTop: "6px", fontSize: "12.5px" } }, [
          el("strong", { text: "Applied work contexts: " }),
          el("span", { class: "muted-copy", text: `${ctxPreview.join(" · ")}${moreCtx}` }),
        ])
      );
    }

    // Matching Learn & Practice resources inline 
    const allRes = Array.isArray(skill.resources) ? skill.resources.filter((r) => r && r.title) : [];
    const targetedRes = allRes.filter(
      (r) => Array.isArray(r.covers_levels) && r.covers_levels.includes(nextInfo.targetKey)
    );
    const showRes = (targetedRes.length > 0 ? targetedRes : allRes).slice(0, 4);
    if (showRes.length > 0 && !nextInfo.isMastered) {
      const resRow = el("div", { class: "focus-resources-row" });
      showRes.forEach((res) => {
        const typeLabel = formatModalityLabel(String(res.type || "").toLowerCase());
        const label = typeLabel ? `${typeLabel}: ${res.title}` : res.title;
        if (isSafeHttpsUrl(res.url)) {
          resRow.appendChild(
            el("a", {
              class: "focus-resource-link",
              href: res.url.trim(),
              target: "_blank",
              rel: "noopener noreferrer",
              text: `${label} ↗`,
            })
          );
        } else {
          const hint = [res.author_or_source, res.notes].filter(Boolean).join(" — ");
          resRow.appendChild(
            el("span", {
              class: "badge",
              title: hint || label,
              text: res.author_or_source ? `${label} (${res.author_or_source})` : label,
            })
          );
        }
      });
      nextBoxChildren.push(resRow);
    }

    const canKnowledgeCheck =
      Boolean(skill.has_quiz_check) &&
      skill.status === "unlocked" &&
      Number(skill.effective_level || 0) < 2.0;

    const signoffDisabled = skill.status === "locked" || skill.status === "locked_suspended";
    const viewer = appState.learnerState?.viewer || {};
    const canShowSignoff = Boolean(viewer.is_self || (skill.approval && skill.approval.viewer_can_approve));

    const actions = el("div", { class: "card-actions-row" }, [
      !nextInfo.isMastered && canShowSignoff
        ? el("button", {
            type: "button",
            class: "metro-btn accent sm",
            text: "Sign off\u2026",
            disabled: signoffDisabled,
            title:
              skill.status === "locked_suspended"
                ? "Re-verify missing prerequisite before signing off"
                : undefined,
            onClick: () => openSignoffModal(skill.id),
          })
        : nextInfo.isMastered
          ? el("button", {
              type: "button",
              class: "metro-btn accent sm",
              text: "Find next skill in tree",
              onClick: async () => {
                await appHooks.openTreeView(appState.inspectingLearnerId);
                if (appState.treeController) appState.treeController.focusDomain(skill.domain_id);
              },
            })
          : null,
      canKnowledgeCheck
        ? iconActionButton({
            svgIcon: "quiz",
            label: "Knowledge check (up to 2.0)",
            onClick: () => openQuizModal(skill.domain_id, { focusSkillId: skill.id }),
          })
        : null,
      iconActionButton({
        svgIcon: "scale",
        label: "Full scale",
        onClick: () => openSkillModal(skill.id),
      }),
      canPinSelf
        ? iconActionButton({
            glyph: source === "pinned" ? "\u2605" : "\u2606",
            label: source === "pinned" ? "Remove focus" : "Focus on this skill",
            active: source === "pinned",
            onClick: () => toggleActiveSkill(skill.id),
          })
        : null,
    ]);

    return el("article", { class: "focus-skill-card" }, [
      el("div", { class: "skill-card-top" }, [
        el("div", {}, [
          statusBadges,
          el("h3", { class: "skill-card-title", text: skill.name }),
          relParts.length > 0
            ? el("div", { class: "focus-relation-line", text: relParts.join(" · ") })
            : null,
        ]),
        el("div", {
          class: pillClass,
          title: "Current proficiency",
          text: formatLevel(skill.effective_level),
        }),
      ]),
      el(
        "div",
        { class: `focus-next-box${nextInfo.isMastered ? " is-mastered" : ""}` },
        nextBoxChildren
      ),
      actions,
    ]);
  }

  const domainsGrid = el("div", { class: "focus-domains-grid" });

  focusGroups.forEach((group) => {
    const d = group.domain;
    const stats = (d && d.stats) || { total: 0, proficient: 0 };
    const domHeader = el("div", { class: "focus-domain-header" }, [
      el(
        "button",
        {
          type: "button",
          class: "focus-domain-title-btn",
          title: `Show ${(d && d.name) || group.domainId} in the skill tree`,
          onClick: async () => {
            await appHooks.openTreeView(appState.inspectingLearnerId);
            if (appState.treeController) appState.treeController.focusDomain(group.domainId);
          },
        },
        [
          el("span", { text: (d && d.name) || group.domainId }),
          el("span", { class: "focus-domain-arrow", "aria-hidden": "true", text: "→" }),
        ]
      ),
      el("div", { class: "chip-list" }, [
        d && isIndividualTrack(d) ? buildPrivateTrackChip() : null,
        d ? el("span", { class: "badge", text: `Ring ${d.ring}` }) : null,
        el("span", {
          class: "badge tabular",
          text: `${stats.proficient || 0}/${stats.total || 0}`,
        }),
      ]),
    ]);

    // Mirror prerequisite parent -> child visual connector if one focus skill depends on the other
    const skillList = el("div", { class: "focus-skill-list" });
    if (group.items.length === 2) {
      const [first, second] = group.items;
      const firstRefs = extractSkillMinRefs(first.skill.unlock_rules).map((r) => r.skill_id);
      const secondRefs = extractSkillMinRefs(second.skill.unlock_rules).map((r) => r.skill_id);
      if (secondRefs.includes(first.skill.id)) {
        skillList.appendChild(buildFocusSkillCard(first));
        skillList.appendChild(
          el("div", { class: "focus-branch-children" }, [
            buildFocusSkillCard(second, { nestedUnderParentId: first.skill.id }),
          ])
        );
      } else if (firstRefs.includes(second.skill.id)) {
        skillList.appendChild(buildFocusSkillCard(second));
        skillList.appendChild(
          el("div", { class: "focus-branch-children" }, [
            buildFocusSkillCard(first, { nestedUnderParentId: second.skill.id }),
          ])
        );
      } else {
        skillList.appendChild(buildFocusSkillCard(first));
        skillList.appendChild(buildFocusSkillCard(second));
      }
    } else {
      group.items.forEach((item) => skillList.appendChild(buildFocusSkillCard(item)));
    }

    domainsGrid.appendChild(el("section", { class: "focus-domain-group" }, [domHeader, skillList]));
  });

  container.appendChild(domainsGrid);
}

registerSessionResetHook(clearHomeCelebrationTimers);
