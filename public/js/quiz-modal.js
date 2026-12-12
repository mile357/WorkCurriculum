/**
 * WorkCurriculum — Domain Knowledge Check & Results Modal
 */

import { apiFetch } from "./api.js?v=42";
import { getGuideProfiles } from "./auth-views.js?v=42";
import {
  QUIZ_LEVELS,
  clampQuizLevel,
  formatLevel,
  getQuestionOptionKey,
  scoreSkillCheck,
  shuffleQuestionOptions,
} from "./constants.js?v=42";
import { renderHomeView } from "./home-view.js?v=42";
import { openSkillModal } from "./modals.js?v=42";
import {
  appHooks,
  appState,
  getDomainById,
  getSkillById,
  isViewingOwnLearnerState,
} from "./state.js?v=42";
import {
  clear,
  closeModal,
  createPinPad,
  el,
  openModal,
  showToast,
} from "./ui-kit.js?v=42";

export function getShineTierLabel(level) {
  const lvl = clampQuizLevel(level);
  if (lvl >= 2.0) return "Foundations (2.0)";
  if (lvl >= 1.5) return "Strong start (1.5)";
  if (lvl >= 1.0) return "Developing (1.0)";
  if (lvl >= 0.5) return "Getting started (0.5)";
  return "Not started (0.0)";
}

export function evaluateSkillUnlockRule(rule, getProjectedLevel, opts = {}) {
  if (!rule || typeof rule !== "object") return true;
  if (Array.isArray(rule.all_of)) {
    return rule.all_of.every((child) => evaluateSkillUnlockRule(child, getProjectedLevel, opts));
  }
  if (Array.isArray(rule.any_of)) {
    if (rule.any_of.length === 0) return true;
    return rule.any_of.some((child) => evaluateSkillUnlockRule(child, getProjectedLevel, opts));
  }
  if (rule.type === "skill_min" && rule.skill_id) {
    const reqLvl = Number(rule.min_level) || 0;
    return Number(getProjectedLevel(rule.skill_id) || 0) >= reqLvl;
  }
  if (rule.type === "domain_unlocked" && rule.domain_id) {
    const dom = getDomainById(rule.domain_id);
    return !dom || Boolean(dom.unlocked);
  }
  if (rule.type === "domain_count" && rule.domain_id) {
    const reqLvl = Number(rule.min_level) || 0;
    const reqCount = Number(rule.count) || 1;
    const skills = (appState.learnerState && appState.learnerState.skills) || [];
    const met = skills.filter(
      (s) => s.domain_id === rule.domain_id && Number(getProjectedLevel(s.id) || 0) >= reqLvl
    ).length;
    return met >= reqCount;
  }
  if (rule.type === "ring_breadth") {
    const st = appState.learnerState;
    const rbByTree = st && st.ring_breadth_by_tree;
    let rb = null;
    if (opts && opts.treeId && rbByTree && rbByTree[opts.treeId]) {
      rb = rbByTree[opts.treeId];
    } else if (rule.pack_id && st && Array.isArray(st.trees) && rbByTree) {
      const owner = st.trees.find((t) => Array.isArray(t.pack_ids) && t.pack_ids.includes(rule.pack_id));
      if (owner && rbByTree[owner.id]) rb = rbByTree[owner.id];
    }
    if (!rb) rb = st && st.ring_breadth;
    const ringKey = String(rule.ring || 1);
    const info = rb && (rb[ringKey] || rb[Number(ringKey)]);
    if (!info) return true;
    return Number(rule.min_level) >= 3.0 ? Boolean(info.proven_roots_3) : Boolean(info.roots_ready_2);
  }
  return true;
}

export function extractSkillMinRefs(rule, out = [], seen = new Set()) {
  if (!rule || typeof rule !== "object") return out;
  if (Array.isArray(rule.all_of)) {
    rule.all_of.forEach((c) => extractSkillMinRefs(c, out, seen));
  }
  if (Array.isArray(rule.any_of)) {
    rule.any_of.forEach((c) => extractSkillMinRefs(c, out, seen));
  }
  if (rule.type === "skill_min" && rule.skill_id && !seen.has(rule.skill_id)) {
    seen.add(rule.skill_id);
    out.push({ skill_id: rule.skill_id, min_level: Number(rule.min_level) || 0 });
  }
  return out;
}

export function sortSkillIdsTopologically(skillIds, orderIndexMap) {
  const idSet = new Set(skillIds);
  const inDegree = new Map();
  const dependents = new Map();
  for (const sid of idSet) {
    inDegree.set(sid, 0);
    dependents.set(sid, []);
  }
  for (const sid of idSet) {
    const sk = getSkillById(sid);
    const refs = extractSkillMinRefs(sk && sk.unlock_rules);
    for (const ref of refs) {
      if (ref.skill_id !== sid && idSet.has(ref.skill_id)) {
        inDegree.set(sid, (inDegree.get(sid) || 0) + 1);
        dependents.get(ref.skill_id).push(sid);
      }
    }
  }
  const byOrder = (a, b) => (orderIndexMap.get(a) ?? 9999) - (orderIndexMap.get(b) ?? 9999);
  const ready = Array.from(idSet).filter((sid) => (inDegree.get(sid) || 0) === 0).sort(byOrder);
  const sorted = [];
  while (ready.length > 0) {
    const curr = ready.shift();
    sorted.push(curr);
    for (const dep of dependents.get(curr) || []) {
      const nextDeg = (inDegree.get(dep) || 1) - 1;
      inDegree.set(dep, nextDeg);
      if (nextDeg === 0) {
        ready.push(dep);
        ready.sort(byOrder);
      }
    }
  }
  if (sorted.length < idSet.size) {
    for (const sid of Array.from(idSet).sort(byOrder)) {
      if (!sorted.includes(sid)) sorted.push(sid);
    }
  }
  return sorted;
}

export async function openQuizModal(domainId, { focusSkillId = null } = {}) {
  const eyebrowEl = document.getElementById("quizModalEyebrow");
  const titleEl = document.getElementById("quizModalTitle");
  const body = document.getElementById("quizModalBody");
  const domain = getDomainById(domainId);
  const ownerTreeObj = ((appState.learnerState && appState.learnerState.trees) || []).find(
    (t) => Array.isArray(t.domain_ids) && t.domain_ids.includes(domainId)
  );
  const ownerTreeOpts = ownerTreeObj ? { treeId: ownerTreeObj.id } : {};
  const focusSkill = focusSkillId ? getSkillById(focusSkillId) : null;

  if (eyebrowEl) {
    eyebrowEl.textContent = focusSkillId
      ? "Knowledge check · up to 2.0"
      : "Knowledge check · find your starting point (up to 2.0)";
  }
  titleEl.textContent = focusSkill
    ? `${focusSkill.name} \u2014 Knowledge check`
    : domain
      ? `${domain.name} \u2014 Knowledge check`
      : "Knowledge check";

  let activeQuizPinPad = null;
  function deactivateQuizPinPad() {
    if (activeQuizPinPad) {
      activeQuizPinPad.deactivate();
      activeQuizPinPad = null;
    }
  }

  clear(body);
  body.appendChild(el("p", { class: "muted-copy", text: "Loading check questions…" }));
  openModal("quizModalBackdrop", deactivateQuizPinPad);

  const learnerQuery =
    appState.user && appState.user.role === "admin" && appState.inspectingLearnerId
      ? `?learner_id=${encodeURIComponent(appState.inspectingLearnerId)}`
      : "";

  let quiz;
  try {
    quiz = await apiFetch(`/api/domains/${encodeURIComponent(domainId)}/quiz${learnerQuery}`);
  } catch (err) {
    clear(body);
    body.appendChild(el("p", { class: "form-error", text: err.message }));
    return;
  }

  const quizBackdrop = document.getElementById("quizModalBackdrop");
  if (!quizBackdrop || quizBackdrop.hidden) {
    return;
  }

  const latestSub =
    quiz.latest_submission && Array.isArray(quiz.latest_submission.proposals)
      ? quiz.latest_submission
      : null;

  async function refreshAfterQuizAction(toastMsg, { confirmed = false, sourceSkillIds = null } = {}) {
    deactivateQuizPinPad();
    closeModal("quizModalBackdrop");
    await appHooks.refreshLearnerState();
    if (appState.view === "home") renderHomeView();
    if (appState.view === "tree" && appState.treeController) {
      if (confirmed && isViewingOwnLearnerState() && !document.getElementById("skillModalBackdrop").hidden) {
        closeModal("skillModalBackdrop");
      }
      appHooks.renderTreeView(confirmed && isViewingOwnLearnerState() ? { sourceSkillIds } : {});
    }
    if (focusSkillId && !document.getElementById("skillModalBackdrop").hidden) {
      openSkillModal(focusSkillId);
    }
    showToast(toastMsg);
  }

  async function submitQuizProposals(proposals, { approverId = null, approverPin = null, confirmImmediately = false } = {}) {
    const cleanProposals = proposals
      .filter((p) => p && p.skill_id && clampQuizLevel(p.proposed_level) > 0)
      .map((p) => {
        const item = {
          skill_id: p.skill_id,
          proposed_level: clampQuizLevel(p.proposed_level),
        };
        if (p.score) item.score = String(p.score);
        if (p.safety_review_required === true) item.safety_review_required = true;
        return item;
      });

    if (cleanProposals.length === 0) {
      throw new Error("No skill levels above 0.0 to submit yet.");
    }

    const payload = { proposals: cleanProposals };
    if (appState.user && appState.user.role === "admin" && appState.inspectingLearnerId) {
      payload.learner_id = Number(appState.inspectingLearnerId);
    }
    if (confirmImmediately) {
      payload.confirm_immediately = true;
    } else if (approverId != null && approverPin) {
      payload.approver_id = approverId;
      payload.approver_pin = approverPin;
    }

    const res = await apiFetch(`/api/domains/${encodeURIComponent(domainId)}/quiz/submit`, {
      method: "POST",
      body: payload,
    });

    if (res && res.confirmed) {
      const count = res.endorsed_count || cleanProposals.length;
      await refreshAfterQuizAction(
        `Confirmed. ${count} skill${count === 1 ? "" : "s"} updated.`,
        { confirmed: true, sourceSkillIds: cleanProposals.map((p) => p.skill_id) }
      );
    } else {
      await refreshAfterQuizAction(
        latestSub && latestSub.status === "pending"
          ? "Knowledge check updated and sent for manager confirmation."
          : "Knowledge check sent to your manager for confirmation."
      );
    }
  }

  function buildInlineConfirmPanel(proposals) {
    const container = el("div", { class: "field-group" });
    const isLoggedInAdmin = Boolean(appState.user && appState.user.role === "admin");

    if (isLoggedInAdmin) {
      const confirmBtn = el("button", {
        type: "button",
        class: "metro-btn accent",
        text: `Confirm Now as ${appState.user.name} (1-Click)`,
        onClick: async () => {
          if (confirmBtn.disabled) return;
          confirmBtn.disabled = true;
          try {
            await submitQuizProposals(proposals, { confirmImmediately: true });
          } catch (err) {
            confirmBtn.disabled = false;
            showToast(err.message, "error");
          }
        },
      });
      container.appendChild(confirmBtn);
      return container;
    }

    let expanded = false;
    let selectedGuideId = null;
    let guides = [];
    const panelSlot = el("div", {});

    async function renderPinPanel() {
      deactivateQuizPinPad();
      clear(panelSlot);
      if (!expanded) return;

      if (guides.length === 0) {
        panelSlot.appendChild(el("p", { class: "muted-copy", text: "Loading managers…" }));
        guides = await getGuideProfiles();
        const backdrop = document.getElementById("quizModalBackdrop");
        if (!expanded || !backdrop || backdrop.hidden) return;
        clear(panelSlot);
      }

      if (guides.length === 0) {
        panelSlot.appendChild(
          el("p", {
            class: "form-error",
            text: "No managers found. Use Submit for manager review instead.",
          })
        );
        return;
      }

      if (!guides.some((g) => Number(g.id) === Number(selectedGuideId))) {
        selectedGuideId = guides[0].id;
      }

      const guideButtons = el(
        "div",
        { class: "chip-list" },
        guides.map((g) =>
          el("button", {
            type: "button",
            class: `metro-btn sm${Number(g.id) === Number(selectedGuideId) ? " active" : " subtle"}`,
            text: `${g.name} (Manager)`,
            onClick: () => {
              selectedGuideId = g.id;
              renderPinPanel();
            },
          })
        )
      );

      const chosen = guides.find((g) => Number(g.id) === Number(selectedGuideId)) || guides[0];
      activeQuizPinPad = createPinPad({
        submitLabel: "Confirm",
        autoSubmit: true,
        onSubmit: async (pin) => {
          await submitQuizProposals(proposals, {
            approverId: chosen.id,
            approverPin: pin,
          });
        },
        onCancel: () => {
          expanded = false;
          toggleBtn.textContent = "Confirm now with manager PIN";
          renderPinPanel();
        },
      });

      panelSlot.appendChild(
        el("div", { class: "quiz-inline-confirm-box" }, [
          el("div", {}, [
            el("span", { class: "section-label", text: "Confirm now" }),
            el("p", {
              class: "muted-copy",
              text: "Pick a manager and have them enter their 4-digit PIN to confirm now.",
            }),
          ]),
          guideButtons,
          el("span", {
            class: "field-label",
            text: `${chosen.name}'s 4-digit PIN`,
          }),
          activeQuizPinPad.el,
        ])
      );
      activeQuizPinPad.activate();
    }

    const toggleBtn = el("button", {
      type: "button",
      class: "metro-btn accent",
      text: "Confirm now with manager PIN",
      onClick: () => {
        expanded = !expanded;
        toggleBtn.textContent = expanded ? "Hide PIN pad" : "Confirm now with manager PIN";
        renderPinPanel();
      },
    });

    container.appendChild(toggleBtn);
    container.appendChild(panelSlot);
    return container;
  }

  // ---- Branch 1: Knowledge check v2 (`schema_version === 2` / `skill_checks`) ----
  const isV2 = quiz.schema_version === 2 || Array.isArray(quiz.skill_checks);

  if (isV2) {
    const rawChecks = (Array.isArray(quiz.skill_checks) ? quiz.skill_checks : []).filter(
      (sc) => sc && sc.skill_id && Array.isArray(sc.questions) && sc.questions.length > 0
    );

    if (rawChecks.length === 0) {
      clear(body);
      body.appendChild(el("p", { class: "muted-copy", text: "No check questions available for this domain yet." }));
      return;
    }

    const checkById = new Map(rawChecks.map((sc) => [sc.skill_id, sc]));
    const checkOrderMap = new Map(rawChecks.map((sc, idx) => [sc.skill_id, idx]));
    const topoAllIds = sortSkillIdsTopologically(
      rawChecks.map((sc) => sc.skill_id),
      checkOrderMap
    );
    const allChecks = topoAllIds.map((sid) => checkById.get(sid)).filter(Boolean);

    const isSingleSkillMode = Boolean(focusSkillId);
    let selectedSkillIds = new Set();

    if (isSingleSkillMode) {
      const match = checkById.get(focusSkillId);
      if (!match) {
        clear(body);
        body.appendChild(
          el("p", { class: "muted-copy", text: "No knowledge check questions found for this skill yet." })
        );
        return;
      }
      selectedSkillIds.add(match.skill_id);
    }

    let step = isSingleSkillMode ? "questions" : "prescreen"; // "prescreen" | "questions" | "results"
    let currentQIdx = 0;
    const answersByQId = new Map();
    const shuffledOptionsByQId = new Map();
    const finalizedSkillIds = new Set();
    let skipBannerMessage = null;

    function getConfirmedLevel(sid) {
      const sk = getSkillById(sid);
      return sk ? Number(sk.effective_level || 0) : 0;
    }

    function makePrescreenProjector(selSet, excludeSkillId = null) {
      return (sid) => {
        const eff = getConfirmedLevel(sid);
        if (sid !== excludeSkillId && selSet.has(sid)) {
          return Math.max(eff, 2.0);
        }
        return eff;
      };
    }

    function isReachableInPrescreen(sid, selSet = selectedSkillIds) {
      const sk = getSkillById(sid);
      if (!sk || !sk.unlock_rules) return true;
      return evaluateSkillUnlockRule(sk.unlock_rules, makePrescreenProjector(selSet, sid), ownerTreeOpts);
    }

    function pruneUnreachableSelections() {
      let changed = true;
      while (changed) {
        changed = false;
        for (const sid of Array.from(selectedSkillIds)) {
          if (!isReachableInPrescreen(sid, selectedSkillIds)) {
            selectedSkillIds.delete(sid);
            changed = true;
          }
        }
      }
    }

    function countAdditionalUnlocks(sid) {
      if (selectedSkillIds.has(sid) || getConfirmedLevel(sid) >= 2.0) return 0;
      const before = new Set(
        allChecks.filter((sc) => isReachableInPrescreen(sc.skill_id, selectedSkillIds)).map((sc) => sc.skill_id)
      );
      const nextSel = new Set(selectedSkillIds);
      nextSel.add(sid);
      let added = 0;
      for (const sc of allChecks) {
        if (!before.has(sc.skill_id) && isReachableInPrescreen(sc.skill_id, nextSel)) {
          added += 1;
        }
      }
      return added;
    }

    function getOrderedSelectedChecks() {
      const orderedIds = sortSkillIdsTopologically(Array.from(selectedSkillIds), checkOrderMap);
      return orderedIds.map((sid) => checkById.get(sid)).filter(Boolean);
    }

    function computeLiveQueue() {
      const ordered = getOrderedSelectedChecks();
      const eligibleChecks = [];
      const eligibleIds = new Set();
      const skippedChecks = [];

      const liveLevel = (sid) => {
        const eff = getConfirmedLevel(sid);
        if (finalizedSkillIds.has(sid) && checkById.has(sid)) {
          const sc = checkById.get(sid);
          const scored = scoreSkillCheck(sc.questions, answersByQId);
          return Math.max(eff, scored.proposed_level);
        }
        if (eligibleIds.has(sid)) {
          return Math.max(eff, 2.0);
        }
        return eff;
      };

      for (const sc of ordered) {
        const sid = sc.skill_id;
        const sk = getSkillById(sid);
        const isEligible =
          isSingleSkillMode ||
          !sk ||
          !sk.unlock_rules ||
          evaluateSkillUnlockRule(
            sk.unlock_rules,
            (other) => (other === sid ? getConfirmedLevel(sid) : liveLevel(other)),
            ownerTreeOpts
          );

        if (isEligible) {
          eligibleChecks.push(sc);
          eligibleIds.add(sid);
        } else {
          const refs = extractSkillMinRefs(sk && sk.unlock_rules);
          const unmetNames = refs
            .filter((r) => liveLevel(r.skill_id) < r.min_level)
            .map((r) => {
              const pSk = getSkillById(r.skill_id);
              return (pSk && pSk.name) || r.skill_id;
            });
          skippedChecks.push({ skillCheck: sc, skill: sk, unmetNames });
        }
      }

      return { ordered, eligibleChecks, skippedChecks };
    }

    function prepareAttempt() {
      answersByQId.clear();
      shuffledOptionsByQId.clear();
      finalizedSkillIds.clear();
      skipBannerMessage = null;
      currentQIdx = 0;
      for (const sc of getOrderedSelectedChecks()) {
        for (const q of sc.questions) {
          shuffledOptionsByQId.set(q.id, shuffleQuestionOptions(q.options));
        }
      }
    }

    if (isSingleSkillMode) {
      prepareAttempt();
    }

    function renderV2() {
      deactivateQuizPinPad();
      clear(body);

      // Step 1: Progressive Prerequisite-Gated Pre-Screen Tree
      if (step === "prescreen") {
        pruneUnreachableSelections();

        if (latestSub && latestSub.status === "pending") {
          body.appendChild(
            el("div", { class: "banner-info" }, [
              el("strong", { text: "Awaiting manager confirmation" }),
              el("span", {
                text: " \u2014 A previous knowledge check is waiting for manager confirmation. Completing a new one replaces it.",
              }),
            ])
          );
        }

        const reachableChecks = allChecks.filter((sc) => isReachableInPrescreen(sc.skill_id));
        const reachableIds = new Set(reachableChecks.map((sc) => sc.skill_id));
        const projector = makePrescreenProjector(selectedSkillIds);

        body.appendChild(
          el("p", {
            class: "muted-copy",
            text:
              reachableChecks.length < allChecks.length
                ? "Start with the foundation skills you already know. Checking a skill reveals the connected skills that build on it."
                : "Select any skills you already know a bit about. Everything else starts at 0.0.",
          })
        );

        const activeOrdered = getOrderedSelectedChecks();
        const selectedQuestionTotal = activeOrdered.reduce(
          (sum, sc) => sum + sc.questions.length,
          0
        );

        body.appendChild(
          el("div", { class: "quiz-prescreen-toolbar" }, [
            el("span", {
              class: "muted-copy tabular",
              text:
                selectedSkillIds.size > 0
                  ? `${selectedSkillIds.size} skill${selectedSkillIds.size === 1 ? "" : "s"} selected · ${selectedQuestionTotal} questions`
                  : "No skills selected yet",
            }),
            selectedSkillIds.size > 0
              ? el("div", { class: "chip-list" }, [
                  el("button", {
                    type: "button",
                    class: "quiz-link-btn",
                    text: "Clear",
                    onClick: () => {
                      selectedSkillIds.clear();
                      renderV2();
                    },
                  }),
                ])
              : null,
          ])
        );

        // Build parent -> children map among reachable checks so visual connectors reflect prerequisites
        const childrenByParent = new Map();
        const roots = [];
        const viaLabelBySkill = new Map();

        for (const sc of reachableChecks) {
          const sid = sc.skill_id;
          const sk = getSkillById(sid);
          const refs = extractSkillMinRefs(sk && sk.unlock_rules);
          const qualifyingParents = refs
            .filter(
              (r) =>
                r.skill_id !== sid &&
                reachableIds.has(r.skill_id) &&
                projector(r.skill_id) >= r.min_level
            )
            .map((r) => r.skill_id);

          if (qualifyingParents.length === 0) {
            roots.push(sc);
          } else {
            const isAllOfMulti =
              sk &&
              sk.unlock_rules &&
              Array.isArray(sk.unlock_rules.all_of) &&
              qualifyingParents.length > 1;
            let primaryParentId;
            if (isAllOfMulti) {
              // Place beneath the last prerequisite in topological order
              primaryParentId = qualifyingParents.reduce((best, pid) =>
                (checkOrderMap.get(pid) ?? 0) > (checkOrderMap.get(best) ?? 0) ? pid : best
              );
              const pNames = qualifyingParents.map((pid) => {
                const pSk = getSkillById(pid);
                return (pSk && pSk.name) || pid;
              });
              viaLabelBySkill.set(sid, `Requires ${pNames.join(" + ")}`);
            } else {
              // Prefer an explicitly selected parent, else the first already-earned parent
              primaryParentId =
                qualifyingParents.find((pid) => selectedSkillIds.has(pid)) || qualifyingParents[0];
              if (qualifyingParents.length > 1) {
                const pSk = getSkillById(primaryParentId);
                viaLabelBySkill.set(sid, `Via ${(pSk && pSk.name) || primaryParentId}`);
              }
            }
            if (!childrenByParent.has(primaryParentId)) {
              childrenByParent.set(primaryParentId, []);
            }
            childrenByParent.get(primaryParentId).push(sc);
          }
        }

        function renderPrescreenBranch(sc) {
          const sid = sc.skill_id;
          const sk = getSkillById(sid);
          const lvl = getConfirmedLevel(sid);
          const alreadyReady = lvl >= 2.0;
          const isSelected = selectedSkillIds.has(sid);
          const extraUnlocks = countAdditionalUnlocks(sid);
          const viaLabel = viaLabelBySkill.get(sid);
          const childChecks = childrenByParent.get(sid) || [];

          const badges = [
            el("span", { class: "badge tabular", text: `${sc.questions.length} Qs` }),
            alreadyReady
              ? el("span", { class: "badge success tabular", text: `Already ${formatLevel(lvl)}` })
              : el("span", { class: "badge tabular", text: `Current ${formatLevel(lvl)}` }),
          ];
          if (extraUnlocks > 0) {
            badges.push(
              el("span", {
                class: "badge accent",
                text: `Unlocks ${extraUnlocks} more →`,
              })
            );
          } else if (viaLabel) {
            badges.push(el("span", { class: "badge", text: viaLabel }));
          }

          const cardBtn = el(
            "button",
            {
              type: "button",
              class: `quiz-prescreen-card${isSelected ? " selected" : ""}${alreadyReady ? " already-ready" : ""}`,
              "aria-pressed": String(isSelected),
              onClick: () => {
                if (selectedSkillIds.has(sid)) {
                  selectedSkillIds.delete(sid);
                  pruneUnreachableSelections();
                } else {
                  selectedSkillIds.add(sid);
                }
                renderV2();
              },
            },
            [
              el("div", { class: "quiz-prescreen-card-top" }, [
                el("strong", { text: (sk && sk.name) || sid }),
                el("span", {
                  class: "quiz-prescreen-check",
                  "aria-hidden": "true",
                  text: isSelected ? "✓" : "",
                }),
              ]),
              el("div", { class: "chip-list" }, badges),
            ]
          );

          const itemWrap = el("div", { class: "quiz-branch-item" }, [cardBtn]);
          if (childChecks.length > 0) {
            const branchList = el(
              "div",
              { class: "quiz-branch-children" },
              childChecks.map((childSc) => renderPrescreenBranch(childSc))
            );
            itemWrap.appendChild(branchList);
          }
          return itemWrap;
        }

        const treeWrap = el(
          "div",
          { class: "quiz-prescreen-tree" },
          roots.map((rootSc) =>
            el("div", { class: "quiz-branch-group" }, [renderPrescreenBranch(rootSc)])
          )
        );
        body.appendChild(treeWrap);

        body.appendChild(
          el("div", { class: "admin-toolbar" }, [
            el("span", {
              class: "muted-copy",
              text:
                selectedSkillIds.size === 0
                  ? "Select at least one skill to check, or close to start at 0.0."
                  : "Short, zero-pressure check — prerequisites are checked first.",
            }),
            el("button", {
              type: "button",
              class: "metro-btn accent",
              disabled: selectedSkillIds.size === 0,
              text: `Start knowledge check (${selectedQuestionTotal} Qs) \u2192`,
              onClick: () => {
                prepareAttempt();
                step = "questions";
                renderV2();
              },
            }),
          ])
        );
        return;
      }

      // Step 2: Objective Questions (Topological order + Live Adaptive Skip)
      const { ordered: orderedAllSelected, eligibleChecks, skippedChecks } = computeLiveQueue();
      const flatQuestions = [];
      eligibleChecks.forEach((sc) => {
        const sk = getSkillById(sc.skill_id);
        sc.questions.forEach((q, idx) => {
          flatQuestions.push({
            skillCheck: sc,
            skill: sk,
            question: q,
            skillQIndex: idx,
            skillQTotal: sc.questions.length,
          });
        });
      });

      if (step === "questions") {
        if (flatQuestions.length === 0) {
          step = "prescreen";
          renderV2();
          return;
        }
        if (currentQIdx >= flatQuestions.length) currentQIdx = flatQuestions.length - 1;
        if (currentQIdx < 0) currentQIdx = 0;

        const entry = flatQuestions[currentQIdx];
        const q = entry.question;
        const pct = Math.round(((currentQIdx + 1) / flatQuestions.length) * 100);

        if (skipBannerMessage) {
          body.appendChild(
            el("div", { class: "callout-banner info" }, [
              el("strong", { text: "Skipping follow-up skills for now" }),
              el("span", { class: "muted-copy", text: skipBannerMessage }),
            ])
          );
        }

        body.appendChild(
          el("div", { class: "field-group" }, [
            el("div", { class: "quiz-progress-head" }, [
              el("span", {
                class: "eyebrow tabular",
                text: `Question ${currentQIdx + 1} of ${flatQuestions.length}`,
              }),
              el("div", { class: "chip-list" }, [
                el("span", {
                  class: "badge accent",
                  text: (entry.skill && entry.skill.name) || entry.skillCheck.skill_id,
                }),
                q.critical_safety === true
                  ? el("span", { class: "badge warning", text: "Critical" })
                  : null,
              ]),
            ]),
            el("div", { class: "quiz-progress-track", role: "progressbar", "aria-valuenow": String(pct), "aria-valuemin": "0", "aria-valuemax": "100" }, [
              el("div", { class: "quiz-progress-fill", style: { width: `${pct}%` } }),
            ]),
          ])
        );

        const opts = shuffledOptionsByQId.get(q.id) || shuffleQuestionOptions(q.options);
        if (!shuffledOptionsByQId.has(q.id)) shuffledOptionsByQId.set(q.id, opts);

        const chosenId = answersByQId.get(q.id);
        const optsWrap = el("div", { class: "quiz-options-list" });
        opts.forEach((opt, optIdx) => {
          const optKey = opt && opt._optKey != null ? String(opt._optKey) : getQuestionOptionKey(opt, optIdx);
          const isSelected = chosenId != null && String(chosenId) === optKey;
          const isUnsure = opt && opt.is_unsure === true;
          optsWrap.appendChild(
            el(
              "button",
              {
                type: "button",
                class: `quiz-option-btn${isSelected ? " selected" : ""}${isUnsure ? " unsure" : ""}`,
                "aria-pressed": String(isSelected),
                onClick: () => {
                  answersByQId.set(q.id, optKey);
                  renderV2();
                },
              },
              [el("span", { text: opt.label })]
            )
          );
        });

        body.appendChild(
          el("div", { class: "quiz-question-card" }, [
            el("strong", { text: q.prompt }),
            optsWrap,
          ])
        );

        const isLast = currentQIdx === flatQuestions.length - 1;
        const hasAnswer = answersByQId.has(q.id);

        const leftNav = el("div", { class: "chip-list" });
        if (currentQIdx > 0) {
          leftNav.appendChild(
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "← Previous",
              onClick: () => {
                skipBannerMessage = null;
                const prevEntry = flatQuestions[currentQIdx - 1];
                const prevSkillIdx = orderedAllSelected.findIndex(
                  (sc) => sc.skill_id === prevEntry.skillCheck.skill_id
                );
                if (prevSkillIdx >= 0) {
                  for (let i = prevSkillIdx; i < orderedAllSelected.length; i += 1) {
                    finalizedSkillIds.delete(orderedAllSelected[i].skill_id);
                  }
                }
                currentQIdx -= 1;
                renderV2();
              },
            })
          );
        } else if (!isSingleSkillMode) {
          leftNav.appendChild(
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "← Change Skills",
              onClick: () => {
                skipBannerMessage = null;
                finalizedSkillIds.clear();
                step = "prescreen";
                renderV2();
              },
            })
          );
        }

        body.appendChild(
          el("div", { class: "admin-toolbar" }, [
            leftNav,
            el("button", {
              type: "button",
              class: "metro-btn accent",
              disabled: !hasAnswer,
              text: isLast ? "See My Results →" : "Next Question →",
              onClick: () => {
                skipBannerMessage = null;
                const isLastInSkill = entry.skillQIndex === entry.skillQTotal - 1;
                if (isLastInSkill) {
                  const prevSkippedIds = new Set(skippedChecks.map((s) => s.skillCheck.skill_id));
                  finalizedSkillIds.add(entry.skillCheck.skill_id);
                  const updated = computeLiveQueue();
                  const newlySkipped = updated.skippedChecks.filter(
                    (s) => !prevSkippedIds.has(s.skillCheck.skill_id)
                  );
                  if (newlySkipped.length > 0) {
                    const parentName =
                      (entry.skill && entry.skill.name) || entry.skillCheck.skill_id;
                    const scored = scoreSkillCheck(entry.skillCheck.questions, answersByQId);
                    skipBannerMessage = `${parentName} is at ${formatLevel(scored.proposed_level)}. Reach 2.0 there first and ${newlySkipped.length} connected skill${newlySkipped.length === 1 ? "" : "s"} will open.`;
                  }
                  const updatedTotalQs = updated.eligibleChecks.reduce(
                    (sum, sc) => sum + sc.questions.length,
                    0
                  );
                  if (currentQIdx + 1 >= updatedTotalQs) {
                    step = "results";
                  } else {
                    currentQIdx += 1;
                  }
                } else if (isLast) {
                  step = "results";
                } else {
                  currentQIdx += 1;
                }
                renderV2();
              },
            }),
          ])
        );
        return;
      }

      // Step 3: Results + Explanations + Inline manager PIN confirm
      const results = eligibleChecks.map((sc) => {
        const sk = getSkillById(sc.skill_id);
        return {
          skillCheck: sc,
          skill: sk,
          ...scoreSkillCheck(sc.questions, answersByQId),
        };
      });

      const readyCount = results.filter((r) => r.proposed_level >= 2.0).length;
      const anyCredit = results.some((r) => r.proposed_level > 0);

      let heroHeadline = "Results";
      let heroSub =
        "Review the explanations below and the resources for each skill. You can retake the check anytime.";
      if (readyCount > 0) {
        heroHeadline =
          results.length === 1
            ? "Foundations (2.0) demonstrated"
            : `Foundations (2.0) demonstrated on ${readyCount} of ${results.length} skills`;
        heroSub =
          "Ask your manager to confirm now with their PIN, or send it to their review queue.";
      } else if (anyCredit) {
        heroHeadline = "A solid start";
        heroSub =
          "Review the tips below, then confirm with your manager or retake the check to reach 2.0.";
      }

      body.appendChild(
        el("div", { class: "quiz-shine-hero" }, [
          el("strong", { text: heroHeadline }),
          el("span", { class: "muted-copy", text: heroSub }),
        ])
      );

      results.forEach((r) => {
        const skillName = (r.skill && r.skill.name) || r.skillCheck.skill_id;
        const tierLabel = getShineTierLabel(r.proposed_level);
        const headlineText = `${r.score} \u2014 ${tierLabel}`;

        const explanationItems = r.items.map((item, idx) => {
          const statusBadge = item.isCorrect
            ? el("span", { class: "badge success", text: "\u2713 Correct" })
            : item.isUnsure
              ? el("span", { class: "badge info", text: "Unsure" })
              : el("span", { class: "badge warning", text: "Review" });

          const children = [
            el("div", { class: "chip-list" }, [
              statusBadge,
              el("span", { class: "eyebrow", text: `Q${idx + 1}` }),
              item.criticalSafetyMissed
                ? el("span", { class: "badge warning", text: "Critical" })
                : null,
            ]),
            el("strong", { text: item.question.prompt }),
          ];

          if (!item.isCorrect && item.correctOpt) {
            children.push(
              el("div", {
                class: "muted-copy",
                text: `Key answer: ${item.correctOpt.label}`,
              })
            );
          }

          if (item.question.explanation) {
            children.push(el("p", { class: "muted-copy", text: item.question.explanation }));
          }

          return el(
            "div",
            { class: `quiz-explanation-item ${item.isCorrect ? "correct" : "missed"}` },
            children
          );
        });

        const detailsEl = el(
          "details",
          {
            class: "quiz-explanations-details",
            open: r.correct < r.total,
          },
          [
            el("summary", {
              text: `Explanations (${r.correct}/${r.total} correct)`,
            }),
            el("div", { class: "quiz-explanation-list" }, explanationItems),
          ]
        );

        const cardChildren = [
          el("div", { class: "quiz-shine-head" }, [
            el("div", {}, [
              el("strong", { text: skillName }),
              el("div", { class: "muted-copy tabular", text: headlineText }),
            ]),
            el("div", { class: "chip-list" }, [
              el("span", {
                class: `badge${r.proposed_level >= 2.0 ? " accent" : ""} tabular`,
                text: `Level ${formatLevel(r.proposed_level)}`,
              }),
            ]),
          ]),
        ];

        if (r.safety_review_required) {
          cardChildren.push(
            el("div", { class: "callout-banner warning" }, [
              el("strong", { text: "Review recommended" }),
              el("span", {
                class: "muted-copy",
                text: "A critical-risk question was missed or marked unsure, so this skill is capped at 1.0 until you talk it through with your manager.",
              }),
            ])
          );
        }

        cardChildren.push(detailsEl);
        body.appendChild(
          el(
            "div",
            { class: `quiz-shine-card${r.proposed_level >= 2.0 ? " ready-2" : ""}` },
            cardChildren
          )
        );
      });

      if (skippedChecks.length > 0) {
        body.appendChild(
          el("div", { class: "quiz-skipped-card" }, [
            el("strong", {
              text: `Paused for Now (${skippedChecks.length} follow-up skill${skippedChecks.length === 1 ? "" : "s"})`,
            }),
            el("p", {
              class: "muted-copy",
              text: "Reach Level 2.0 on the prerequisite foundation first — these skills will unlock right away and you can check them anytime.",
            }),
            el(
              "ul",
              { class: "quiz-skipped-list" },
              skippedChecks.map((item) => {
                const name = (item.skill && item.skill.name) || item.skillCheck.skill_id;
                const reqText =
                  item.unmetNames.length > 0 ? ` (needs ${item.unmetNames.join(" + ")} 2.0)` : "";
                return el("li", { text: `${name}${reqText}` });
              })
            ),
          ])
        );
      }

      const submittableProposals = results
        .filter((r) => r.proposed_level > 0)
        .map((r) => ({
          skill_id: r.skillCheck.skill_id,
          proposed_level: r.proposed_level,
          score: r.score,
          safety_review_required: r.safety_review_required,
        }));

      const retryRow = el("div", { class: "card-actions-row" }, [
        el("button", {
          type: "button",
          class: "metro-btn subtle",
          text: "Try Again Anytime",
          onClick: () => {
            prepareAttempt();
            step = "questions";
            renderV2();
          },
        }),
        !isSingleSkillMode
          ? el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "Change Skills",
              onClick: () => {
                finalizedSkillIds.clear();
                skipBannerMessage = null;
                step = "prescreen";
                renderV2();
              },
            })
          : null,
        submittableProposals.length > 0
          ? el("button", {
              type: "button",
              class: "metro-btn",
              text: "Submit for manager review",
              onClick: async (evt) => {
                const btn = evt.currentTarget;
                if (btn.disabled) return;
                btn.disabled = true;
                try {
                  await submitQuizProposals(submittableProposals);
                } catch (err) {
                  btn.disabled = false;
                  showToast(err.message, "error");
                }
              },
            })
          : null,
      ]);

      body.appendChild(retryRow);

      if (submittableProposals.length > 0) {
        body.appendChild(buildInlineConfirmPanel(submittableProposals));
      }
    }

    renderV2();
    return;
  }

  // ---- Branch 2: Legacy v1 Fallback (`quiz.questions`, strictly clamped <= 2.0) ----
  const rawQuestions = Array.isArray(quiz.questions) ? quiz.questions : [];
  const filteredRaw = focusSkillId
    ? rawQuestions.filter((q) => q && q.skill_id === focusSkillId)
    : rawQuestions.filter((q) => q && q.skill_id);

  if (filteredRaw.length === 0) {
    clear(body);
    body.appendChild(el("p", { class: "muted-copy", text: "No check questions available for this domain yet." }));
    return;
  }

  const qBySkillId = new Map(filteredRaw.map((q) => [q.skill_id, q]));
  const qOrderMap = new Map(filteredRaw.map((q, idx) => [q.skill_id, idx]));
  const questions = sortSkillIdsTopologically(
    filteredRaw.map((q) => q.skill_id),
    qOrderMap
  )
    .map((sid) => qBySkillId.get(sid))
    .filter(Boolean);

  const answers = new Map(); // skill_id -> proposed_level (number <= 2.0 or null for skip)
  const selectedOptIdxBySkill = new Map(); // skill_id -> option index (prevents duplicate highlight when 3.0 clamps to 2.0)
  let step = "questions"; // "questions" | "review"

  function getV1ProjectedLevel(sid, excludeSid = null) {
    const sk = getSkillById(sid);
    const eff = sk ? Number(sk.effective_level || 0) : 0;
    if (sid !== excludeSid && answers.has(sid)) {
      const ans = answers.get(sid);
      if (ans !== null && ans !== undefined) {
        return Math.max(eff, clampQuizLevel(ans));
      }
    }
    return eff;
  }

  function isV1QuestionReachable(q) {
    if (focusSkillId) return true;
    const sk = getSkillById(q.skill_id);
    if (!sk || !sk.unlock_rules) return true;
    return evaluateSkillUnlockRule(
      sk.unlock_rules,
      (other) => getV1ProjectedLevel(other, q.skill_id),
      ownerTreeOpts
    );
  }

  function pruneUnreachableV1Answers() {
    if (focusSkillId) return;
    let changed = true;
    while (changed) {
      changed = false;
      for (const q of questions) {
        if (!isV1QuestionReachable(q)) {
          if (answers.has(q.skill_id) || selectedOptIdxBySkill.has(q.skill_id)) {
            answers.delete(q.skill_id);
            selectedOptIdxBySkill.delete(q.skill_id);
            changed = true;
          }
        }
      }
    }
  }

  if (latestSub && !focusSkillId) {
    for (const p of latestSub.proposals) {
      if (p && p.skill_id) {
        answers.set(p.skill_id, clampQuizLevel(p.proposed_level));
      }
    }
    pruneUnreachableV1Answers();
    step = "review";
  }

  function renderLegacyV1() {
    deactivateQuizPinPad();
    clear(body);
    pruneUnreachableV1Answers();

    const visibleQuestions = questions.filter((q) => isV1QuestionReachable(q));

    if (step === "questions") {
      body.appendChild(
        el("p", {
          class: "muted-copy",
          text:
            visibleQuestions.length < questions.length
              ? "Start with the foundation skills — reaching 2.0 on a foundation unlocks connected follow-up skills below."
              : "See which 2.0 foundations you already know. Knowledge checks cap at 2.0; 3.0 and above are demonstrated in real work.",
        })
      );

      visibleQuestions.forEach((q, idx) => {
        const sk = getSkillById(q.skill_id);
        const refs = extractSkillMinRefs(sk && sk.unlock_rules).filter((r) => qBySkillId.has(r.skill_id));
        const viaNote =
          refs.length > 0
            ? `Connected to ${refs
                .map((r) => {
                  const pSk = getSkillById(r.skill_id);
                  return (pSk && pSk.name) || r.skill_id;
                })
                .join(" + ")}`
            : null;
        const qCard = el("div", { class: "quiz-question-card" }, [
          el("div", { class: "chip-list" }, [
            el("span", { class: "eyebrow", text: `Question ${idx + 1} of ${visibleQuestions.length}` }),
            viaNote ? el("span", { class: "badge accent", text: viaNote }) : null,
          ]),
          el("strong", { text: q.prompt }),
        ]);
        const optsWrap = el("div", { class: "quiz-options-list" });
        const selectedIdx = selectedOptIdxBySkill.get(q.skill_id);
        (q.options || []).forEach((opt, optIdx) => {
          const clamped = clampQuizLevel(opt.estimated_level);
          const isSelected = selectedIdx === optIdx;
          const btn = el(
            "button",
            {
              type: "button",
              class: `quiz-option-btn${isSelected ? " selected" : ""}`,
              onClick: () => {
                selectedOptIdxBySkill.set(q.skill_id, optIdx);
                answers.set(q.skill_id, clamped);
                pruneUnreachableV1Answers();
                renderLegacyV1();
              },
            },
            [
              el("span", { text: opt.label }),
              el("span", { class: "badge tabular", text: formatLevel(clamped) }),
            ]
          );
          optsWrap.appendChild(btn);
        });
        qCard.appendChild(optsWrap);
        body.appendChild(qCard);
      });

      const answeredCount = visibleQuestions.filter((q) => answers.has(q.skill_id)).length;
      body.appendChild(
        el("div", { class: "admin-toolbar" }, [
          el("span", {
            class: "muted-copy tabular",
            text: `${answeredCount} of ${visibleQuestions.length} answered`,
          }),
          el("button", {
            type: "button",
            class: "metro-btn accent",
            text: "Review Starting Levels →",
            onClick: () => {
              step = "review";
              renderLegacyV1();
            },
          }),
        ])
      );
      return;
    }

    if (latestSub && latestSub.status === "pending") {
      body.appendChild(
        el("div", { class: "banner-info" }, [
          el("strong", { text: "Awaiting manager review" }),
          el("span", {
            text: " \u2014 Your latest knowledge check is loaded below (capped at 2.0). Adjust any level to update it, or retake it anytime.",
          }),
        ])
      );
    } else if (latestSub && latestSub.status === "reviewed") {
      body.appendChild(
        el("div", { class: "banner-info" }, [
          el("strong", { text: "Previous knowledge check loaded" }),
          el("span", {
            text: " — Your last check was confirmed. Adjust any levels up to 2.0 or start fresh anytime.",
          }),
        ])
      );
    } else {
      body.appendChild(
        el("p", {
          class: "muted-copy",
          text: "Review your starting levels (max 2.0) before sending to a manager or confirming with a manager PIN.",
        })
      );
    }

    visibleQuestions.forEach((q) => {
      const skill = getSkillById(q.skill_id);
      const val = answers.has(q.skill_id) ? answers.get(q.skill_id) : 0.0;
      const controls = el("div", { class: "chip-list" });

      QUIZ_LEVELS.forEach((lvl) => {
        controls.appendChild(
          el("button", {
            type: "button",
            class: `metro-btn sm${val === lvl ? " active" : " subtle"}`,
            text: formatLevel(lvl),
            onClick: () => {
              answers.set(q.skill_id, lvl);
              pruneUnreachableV1Answers();
              renderLegacyV1();
            },
          })
        );
      });
      controls.appendChild(
        el("button", {
          type: "button",
          class: `metro-btn sm${val === null ? " active" : " subtle"}`,
          text: "Skip",
          onClick: () => {
            answers.set(q.skill_id, null);
            pruneUnreachableV1Answers();
            renderLegacyV1();
          },
        })
      );

      body.appendChild(
        el("div", { class: "quiz-question-card" }, [
          el("strong", { text: (skill && skill.name) || q.skill_id }),
          controls,
        ])
      );
    });

    const proposals = [];
    for (const q of visibleQuestions) {
      const chosen = answers.has(q.skill_id) ? answers.get(q.skill_id) : 0.0;
      if (chosen !== null && clampQuizLevel(chosen) > 0) {
        proposals.push({
          skill_id: q.skill_id,
          proposed_level: clampQuizLevel(chosen),
        });
      }
    }

    const leftActions = el("div", { class: "chip-list" }, [
      el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "← Edit Questions",
        onClick: () => {
          step = "questions";
          renderLegacyV1();
        },
      }),
      el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Try Again Anytime",
        onClick: () => {
          answers.clear();
          selectedOptIdxBySkill.clear();
          step = "questions";
          renderLegacyV1();
        },
      }),
    ]);

    body.appendChild(
      el("div", { class: "admin-toolbar" }, [
        leftActions,
        el("button", {
          type: "button",
          class: "metro-btn",
          disabled: proposals.length === 0,
          text: latestSub && latestSub.status === "pending" ? "Update for manager review" : "Submit for manager review",
          onClick: async (evt) => {
            const btn = evt.currentTarget;
            if (btn.disabled) return;
            btn.disabled = true;
            try {
              await submitQuizProposals(proposals);
            } catch (err) {
              btn.disabled = false;
              showToast(err.message, "error");
            }
          },
        }),
      ])
    );

    if (proposals.length > 0) {
      body.appendChild(buildInlineConfirmPanel(proposals));
    }
  }

  renderLegacyV1();
}

