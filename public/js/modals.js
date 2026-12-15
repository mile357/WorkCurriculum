/**
 * WorkCurriculum — Domain, Skill Detail & Capability-Driven Sign-Off Modals
 */

import { createBadgeSvg, formatBadgeTitle } from "../badges.js?v=47";
import { printProficiencyScale } from "../print.js?v=47";
import { apiFetch, cloneSkillToIndividual } from "./api.js?v=47";
import {
  LEVELS_ALL,
  SKILL_TYPE_CHIP_LABELS,
  formatAuthorityLabel,
  formatCoversLevels,
  formatDate,
  formatExperienceLevel,
  formatLevel,
  formatModalityLabel,
  halfStepGuideFor,
  isIndividualTrack,
  isSafeHttpsUrl,
  tierFallbackLabel,
} from "./constants.js?v=47";
import { renderHomeView, showShineToast, toggleActiveSkill } from "./home-view.js?v=47";
import { openQuizModal } from "./quiz-modal.js?v=47";
import {
  appHooks,
  appState,
  getDomainById,
  getDownstreamUnlocks,
  getSkillById,
  isViewingOwnLearnerState,
  userDisplayName,
} from "./state.js?v=47";
import {
  buildCalmCheckTip,
  buildPrivateTrackChip,
  clear,
  closeModal,
  el,
  iconActionButton,
  openDialogModal,
  openModal,
  showToast,
} from "./ui-kit.js?v=47";

function approverRelationLabel(relation) {
  const rel = String(relation || "").toLowerCase();
  if (rel === "mentor" || rel === "peer") return "Peer Mentor";
  if (rel === "guide") return "Org Admin";
  return "Manager";
}

function approverMaxLevel(chip) {
  if (!chip) return 4.0;
  if (chip.max_level != null && Number.isFinite(Number(chip.max_level))) {
    return Number(chip.max_level);
  }
  const rel = String(chip.relation || "").toLowerCase();
  return rel === "mentor" || rel === "peer" ? 3.0 : 4.0;
}

export function openDomainModal(domainId) {
  const state = appState.learnerState;
  const domain = getDomainById(domainId);
  if (!state || !domain) return;

  const stats = domain.stats || { total: 0, unlocked: 0, proficient: 0, mastered: 0 };
  const domainSkills = (state.skills || [])
    .filter((s) => s.domain_id === domain.id)
    .sort((a, b) => (a.order || 0) - (b.order || 0));

  openDialogModal({
    eyebrow: `Ring ${domain.ring} · ${domain.unlocked ? "Unlocked domain" : "Locked domain"}`,
    title: domain.name,
    renderBody: (body, close) => {
      if (domain.badge_earned) {
        const domainBadgeObj = {
          id: domain.id,
          kind: "domain",
          tier: "solid",
          name: domain.name,
          domain_icon: domain.icon,
          badge_icon: domain.badge_icon,
        };
        const badgeBanner = el("div", { class: "modal-badge-banner" }, [
          createBadgeSvg(domainBadgeObj, { size: 46 }),
          el("div", { class: "modal-badge-banner-copy" }, [
            el("strong", { text: "Domain complete" }),
            el("span", {
              class: "muted-copy",
              text: `All ${stats.total || domainSkills.length} enabled skills in ${domain.name} are at Proficient (3.0) or above.`,
            }),
          ]),
        ]);
        body.appendChild(badgeBanner);
      }

      if (domain.description) {
        body.appendChild(el("p", { class: "muted-copy", text: domain.description }));
      }

      if (isIndividualTrack(domain)) {
        body.appendChild(el("div", { class: "chip-list" }, [buildPrivateTrackChip()]));
      }

      if (!domain.unlocked) {
        const reqs = Array.isArray(domain.unmet_requirements) ? domain.unmet_requirements : [];
        body.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", { text: "How to unlock this domain" }),
            reqs.length > 0
              ? el(
                  "ul",
                  { class: "criteria-ul" },
                  reqs.map((r) => el("li", { text: r }))
                )
              : el("span", { class: "muted-copy", text: "Complete the prerequisite foundations to open this branch." }),
          ])
        );
        if (domainSkills.length > 0) {
          body.appendChild(
            el("div", { class: "field-group" }, [
              el("span", { class: "section-label", text: `Preview (${domainSkills.length} skills inside)` }),
              el(
                "div",
                { class: "chip-list" },
                domainSkills.slice(0, 6).map((s) => el("span", { class: "badge", text: s.name }))
              ),
            ])
          );
        }
      } else {
        body.appendChild(
          el("div", { class: "chip-list" }, [
            el("span", { class: "badge success", text: `${stats.proficient}/${stats.total} proficient` }),
            el("span", { class: "badge", text: `${stats.unlocked}/${stats.total} unlocked` }),
            stats.mastered > 0
              ? el("span", {
                  class: "badge accent",
                  text: `${stats.mastered} advanced`,
                })
              : null,
          ])
        );
        const actions = el("div", { class: "card-actions-row" }, [
          appState.treeController
            ? el("button", {
                type: "button",
                class: "metro-btn accent",
                text: "Show domain in tree",
                onClick: () => {
                  close();
                  if (appState.treeController) appState.treeController.focusDomain(domain.id);
                },
              })
            : null,
          domain.has_quiz
            ? el("button", {
                type: "button",
                class: "metro-btn subtle",
                text: domain.pending_quiz_submission_id ? "Knowledge check pending" : "Knowledge check",
                onClick: () => {
                  close();
                  openQuizModal(domain.id);
                },
              })
            : null,
        ]);
        body.appendChild(actions);
      }
    },
  });
}

// ============================================================================
// Skill Detail Modal & Capability-Driven Sign-Off Modal
// ============================================================================

async function cancelPendingSignoffRequest(requestId, skillId) {
  await apiFetch(`/api/signoff-requests/${encodeURIComponent(requestId)}`, {
    method: "DELETE",
  });
  await appHooks.refreshLearnerState();
  if (appState.view === "home") {
    renderHomeView();
  } else if (appState.view === "tree" && appState.treeController) {
    appHooks.renderTreeView();
  }
  if (!document.getElementById("skillModalBackdrop").hidden && skillId) {
    openSkillModal(skillId);
  }
  showToast("Sign-off request cancelled.");
}

export function openSkillModal(skillId) {
  const state = appState.learnerState;
  const skill = getSkillById(skillId);
  if (!state || !skill) return;
  const domain = getDomainById(skill.domain_id);
  const viewer = state.viewer || {};
  const learnerName = userDisplayName(state.learner) || "Team member";

  document.getElementById("skillModalBreadcrumb").textContent = domain
    ? `${domain.name} · Ring ${domain.ring}`
    : skill.domain_id;
  document.getElementById("skillModalTitle").textContent = skill.name;

  const body = document.getElementById("skillModalBody");
  clear(body);

  // Status & Level Header
  const statusPillClass =
    skill.status === "locked_suspended"
      ? "level-pill suspended"
      : skill.effective_level >= 4.0
        ? "level-pill mastered"
        : skill.effective_level >= 3.0
          ? "level-pill proficient"
          : "level-pill";

  const canPinSelf = Boolean(viewer.is_self !== undefined ? viewer.is_self : isViewingOwnLearnerState());

  const canFastForward =
    Boolean(skill.has_quiz_check) &&
    skill.status === "unlocked" &&
    Number(skill.effective_level || 0) < 2.0;

  const canShowSignoff = Boolean(
    canPinSelf || (skill.approval && skill.approval.viewer_can_approve)
  );
  const signoffDisabled = skill.status === "locked" || skill.status === "locked_suspended";

  const actionRow = el("div", { class: "card-actions-row" }, [
    canShowSignoff
      ? el("button", {
          type: "button",
          class: canFastForward && canPinSelf ? "metro-btn subtle" : "metro-btn accent",
          text: "Sign off\u2026",
          disabled: signoffDisabled,
          title:
            skill.status === "locked_suspended"
              ? "Re-verify missing prerequisite before signing off"
              : undefined,
          onClick: () => openSignoffModal(skill.id),
        })
      : el("span", { class: "badge subtle", text: "Read-only view" }),
    canFastForward
      ? el("button", {
          type: "button",
          class: canPinSelf ? "metro-btn accent" : "metro-btn subtle",
          text: "Knowledge check (up to 2.0)",
          onClick: () => openQuizModal(skill.domain_id, { focusSkillId: skill.id }),
        })
      : null,
    canPinSelf
      ? iconActionButton({
          glyph: skill.is_active ? "\u2605" : "\u2606",
          label: skill.is_active ? "Focused \u2014 click to remove focus" : "Focus on this skill",
          active: Boolean(skill.is_active),
          onClick: async () => {
            await toggleActiveSkill(skill.id);
          },
        })
      : null,
    iconActionButton({
      glyph: "\u2399",
      label: "Print skill sheet",
      onClick: () => printProficiencyScale(skill, domain, learnerName),
    }),
  ]);

  const skillBadgeNode =
    skill.status !== "locked_suspended" && Number(skill.effective_level || 0) >= 2.0
      ? (() => {
          const tier =
            skill.effective_level >= 4.0
              ? "gold"
              : skill.effective_level >= 3.0
                ? "solid"
                : "preview";
          const badgeObj = {
            id: skill.id,
            kind: "skill",
            tier,
            name: skill.name,
            domain_icon: domain?.icon,
            badge_icon: skill.badge_icon,
          };
          const wrap = el("div", {
            class: "skill-modal-badge-wrap",
            title: formatBadgeTitle(badgeObj),
          });
          wrap.appendChild(createBadgeSvg(badgeObj, { size: 48 }));
          return wrap;
        })()
      : null;

  const isWorkActivity = skill.skill_type === "work_activity";
  const isIndividual = isIndividualTrack(skill);
  const effLevel = Number(skill.effective_level || 0);

  body.appendChild(
    el("div", { class: "skill-card-top" }, [
      el("div", { class: "skill-modal-summary-row" }, [
        skillBadgeNode,
        el("div", {}, [
          el("p", { class: "muted-copy", text: skill.summary }),
          el("div", { class: "chip-list", style: { marginTop: "8px" } }, [
            SKILL_TYPE_CHIP_LABELS[skill.skill_type]
              ? el("span", { class: "badge", text: SKILL_TYPE_CHIP_LABELS[skill.skill_type] })
              : null,
            isIndividual ? buildPrivateTrackChip() : null,
            isWorkActivity && effLevel === 2.5
              ? el("span", { class: "badge info", text: "With review" })
              : null,
            skill.peer_mentorable === false
              ? el("span", { class: "badge subtle", text: "Manager sign-off only" })
              : null,
            skill.is_overridden ? el("span", { class: "badge info", text: "Customized" }) : null,
          ]),
        ]),
      ]),
      el("div", { class: statusPillClass, text: formatLevel(skill.effective_level) }),
    ])
  );

  // Conditional Lockout / Locked / Pending Sign-Off Request / Pending Quiz / Pending Peer Callouts
  if (skill.status === "locked_suspended") {
    const reqText = (skill.unmet_requirements || []).join(" · ");
    body.appendChild(
      el("div", { class: "callout-banner warning" }, [
        el("strong", {
          text: `Paused at ${formatLevel(skill.achieved_level)} \u2014 prerequisite missing`,
        }),
        el("span", {
          class: "muted-copy",
          text: `Earned progress is preserved and resumes automatically once the missing prerequisites are re-earned${reqText ? `: ${reqText}` : "."}`,
        }),
      ])
    );
  } else if (skill.status === "locked") {
    const reqText = (skill.unmet_requirements || []).join(" · ") || "Complete prerequisite skills first.";
    body.appendChild(
      el("div", { class: "callout-banner info" }, [
        el("strong", { text: "Skill locked" }),
        el("span", { class: "muted-copy", text: reqText }),
      ])
    );
  }

  const pendingReq = skill.approval && skill.approval.pending_request ? skill.approval.pending_request : null;
  if (skill.status !== "locked_suspended" && pendingReq) {
    const cancelBtn = canPinSelf
      ? el("button", {
          type: "button",
          class: "metro-btn subtle sm",
          text: "Cancel request",
          onClick: async (evt) => {
            const btn = evt.currentTarget;
            if (btn.disabled) return;
            btn.disabled = true;
            try {
              await cancelPendingSignoffRequest(pendingReq.id, skill.id);
            } catch (err) {
              btn.disabled = false;
              showToast(err.message || "Could not cancel request.", "error");
            }
          },
        })
      : null;

    body.appendChild(
      el("div", { class: "callout-banner warning" }, [
        el("div", { class: "pending-req-callout-row" }, [
          el("div", {}, [
            el("strong", {
              text: `Proposed ${formatLevel(pendingReq.target_level)} · awaiting ${pendingReq.approver_name || "reviewer"}`,
            }),
            el("div", {
              class: "muted-copy",
              text: "The map updates automatically when they confirm.",
            }),
          ]),
          cancelBtn,
        ]),
      ])
    );
  }

  if (
    skill.status !== "locked_suspended" &&
    Number(skill.pending_proposed_level) > Number(skill.effective_level || 0)
  ) {
    body.appendChild(
      el("div", { class: "callout-banner warning" }, [
        el("strong", {
          text: `Knowledge check proposed ${formatLevel(skill.pending_proposed_level)} \u2014 awaiting manager confirmation`,
        }),
        el("span", {
          class: "muted-copy",
          text: "Shown as a dotted arc on the map until a manager confirms or adjusts it.",
        }),
      ])
    );
  }

  if (skill.pending_peer_endorsement) {
    const p = skill.pending_peer_endorsement;
    const names = (p.approvers || []).map((a) => a.name).join(", ");
    body.appendChild(
      el("div", { class: "callout-banner info" }, [
        el("strong", {
          text: `${p.count} of ${p.required} Peer Mentor sign-offs toward ${formatLevel(p.target_level)}`,
        }),
        names
          ? el("span", {
              class: "muted-copy",
              text: `Signed off by: ${names}. One more distinct Peer Mentor (or a manager) completes this level.`,
            })
          : null,
      ])
    );
  }

  body.appendChild(actionRow);

  // Applied Work Contexts (EPA work_context[] surfaced from 2.0 onward)
  const workContexts = Array.isArray(skill.work_context)
    ? skill.work_context.map((item) => String(item || "").trim()).filter(Boolean)
    : [];
  if (workContexts.length > 0) {
    const isContextActive = effLevel >= 2.0 || Boolean(skill.work_context_active);
    if (isContextActive) {
      let statusPillText = "Cleared for supervised work (2.0+)";
      let statusPillCls = "badge accent";
      if (effLevel >= 3.0) {
        statusPillText = "Entrusted (3.0+)";
        statusPillCls = "badge success";
      } else if (effLevel === 2.5) {
        statusPillText = "With review (2.5)";
        statusPillCls = "badge info";
      }
      body.appendChild(
        el("div", { class: "work-context-card" }, [
          el("div", { class: "work-context-card-head" }, [
            el("span", { class: "section-label", text: "Applied Work Contexts" }),
            el("span", { class: statusPillCls, text: statusPillText }),
          ]),
          el(
            "ul",
            { class: "criteria-ul work-context-list" },
            workContexts.map((ctx) => el("li", { text: ctx }))
          ),
        ])
      );
    } else {
      body.appendChild(
        el("div", { class: "work-context-locked-callout" }, [
          el("div", {
            class: "muted-copy work-context-locked-label",
            text: "Supervised work contexts unlock at 2.0 Foundations",
          }),
          el("details", { class: "work-context-preview-details" }, [
            el("summary", {
              class: "work-context-preview-summary",
              text: `Preview applied work contexts (${workContexts.length})`,
            }),
            el(
              "ul",
              { class: "criteria-ul work-context-list" },
              workContexts.map((ctx) => el("li", { text: ctx }))
            ),
          ]),
        ])
      );
    }
  }

  // Prerequisites & Downstream Unlocks
  const downstream = getDownstreamUnlocks(skill.id);
  const prereqChips = el("div", { class: "chip-list" });
  const collectPrereqIds = (node, out = []) => {
    if (!node || typeof node !== "object") return out;
    if (node.type === "skill_min" && node.skill_id) out.push(node.skill_id);
    if (Array.isArray(node.all_of)) node.all_of.forEach((c) => collectPrereqIds(c, out));
    if (Array.isArray(node.any_of)) node.any_of.forEach((c) => collectPrereqIds(c, out));
    return out;
  };
  const prereqIds = [...new Set(collectPrereqIds(skill.unlock_rules))];

  if (prereqIds.length || downstream.length) {
    prereqIds.forEach((pid) => {
      const ps = getSkillById(pid);
      if (ps) {
        prereqChips.appendChild(
          el("button", {
            type: "button",
            class: "chip-btn",
            text: `Req: ${ps.name} (${formatLevel(ps.effective_level)})`,
            onClick: () => openSkillModal(ps.id),
          })
        );
      }
    });
    downstream.forEach((ds) => {
      prereqChips.appendChild(
        el("button", {
          type: "button",
          class: "chip-btn",
          text: `Unlocks: ${ds.name}`,
          onClick: () => openSkillModal(ds.id),
        })
      );
    });
    if (prereqChips.childNodes.length > 0) {
      body.appendChild(
        el("div", { class: "field-group" }, [
          el("span", { class: "section-label", text: "Connections" }),
          prereqChips,
        ])
      );
    }
  }

  // 2.0 / 3.0 / 4.0 Skill Scale (Foundations first)
  const tiersWrap = el("div", { class: "scale-tiers" });
  const scale = skill.scale || {};
  ["2.0", "3.0", "4.0"].forEach((scoreKey) => {
    const tier = scale[scoreKey] || {};
    const numScore = Number(scoreKey);
    const isCurrent =
      skill.effective_level >= numScore &&
      (scoreKey === "4.0" || skill.effective_level < numScore + 1.0);
    const criteria = Array.isArray(tier.criteria) ? tier.criteria : [];
    tiersWrap.appendChild(
      el("div", { class: `scale-tier${isCurrent ? " current" : ""}` }, [
        el("div", { class: "scale-tier-head" }, [
          el("span", { class: "scale-score-tag", text: scoreKey }),
          el("strong", { text: tier.label || tierFallbackLabel(skill.skill_type, scoreKey) }),
        ]),
        el(
          "ul",
          { class: "criteria-ul" },
          criteria.length
            ? criteria.map((c) => el("li", { text: c }))
            : [el("li", { text: "No criteria defined." })]
        ),
      ])
    );
  });

  body.appendChild(
    el("div", { class: "field-group" }, [
      el("span", { class: "section-label", text: "Skill scale" }),
      tiersWrap,
    ])
  );

  // Derived Half-Step Reference (Collapsible via native <details>)
  const halfGrid = el(
    "div",
    { class: "half-step-grid" },
    halfStepGuideFor(skill.skill_type).map(([score, desc]) =>
      el("div", { class: "half-step-item" }, [
        el("strong", { class: "tabular", text: `${score}: ` }),
        el("span", { class: "muted-copy", text: desc }),
      ])
    )
  );
  body.appendChild(
    el("details", {}, [
      el("summary", {
        class: "field-label half-step-summary",
        text: "What do the proficiency levels mean? (0.0 – 4.0)",
      }),
      halfGrid,
    ])
  );

  // Resources (curated learning resources)
  if (Array.isArray(skill.resources) && skill.resources.length > 0) {
    const resourceCards = [];
    for (const res of skill.resources) {
      if (!res || typeof res !== "object" || !res.title) continue;
      const typeKey = String(res.type || "").toLowerCase();
      const modalityLabel = formatModalityLabel(typeKey);
      const modalityClass = [
        "book",
        "video",
        "guide",
        "interactive",
        "runbook",
        "sandbox",
        "internal",
      ].includes(typeKey)
        ? `resource-modality-pill modality-${typeKey} resource-badge-${typeKey}`
        : "resource-modality-pill";

      const titleNode = isSafeHttpsUrl(res.url)
        ? el("a", {
            class: "resource-title-link",
            href: res.url.trim(),
            target: "_blank",
            rel: "noopener noreferrer",
            text: `${res.title} ↗`,
          })
        : el("span", {
            class: "resource-title-text",
            text: res.title,
          });

      const metaChips = el("div", { class: "resource-meta-chips" });
      const expLabel = formatExperienceLevel(res.experience_level);
      if (expLabel) {
        metaChips.appendChild(el("span", { class: "resource-meta-chip resource-exp-chip", text: expLabel }));
      }
      if (res.duration_or_scope) {
        metaChips.appendChild(el("span", { class: "resource-meta-chip", text: res.duration_or_scope }));
      }
      const coversLabel = formatCoversLevels(res.covers_levels);
      if (coversLabel) {
        metaChips.appendChild(el("span", { class: "resource-meta-chip tabular", text: `Covers ${coversLabel}` }));
      }
      if (res.isbn) {
        metaChips.appendChild(el("span", { class: "resource-meta-chip tabular", text: `ISBN ${res.isbn}` }));
      }

      resourceCards.push(
        el("article", { class: "resource-card" }, [
          el("div", { class: "resource-card-top" }, [
            el("div", { class: "resource-title-wrap" }, [
              el("span", { class: modalityClass, text: modalityLabel }),
              titleNode,
            ]),
            res.co_review_recommended === true
              ? el("span", { class: "badge warning", text: "Discuss with your manager" })
              : null,
          ]),
          res.author_or_source
            ? el("div", { class: "resource-author", text: res.author_or_source })
            : null,
          metaChips.childNodes.length > 0 ? metaChips : null,
          res.notes ? el("p", { class: "resource-notes", text: res.notes }) : null,
        ])
      );
    }

    if (resourceCards.length > 0) {
      body.appendChild(
        el("div", { class: "field-group" }, [
          el("span", { class: "section-label", text: "Resources" }),
          el("div", { class: "resources-list-stack" }, resourceCards),
        ])
      );
    }
  }

  // Sign-Off History (Timestamp + Approver Name + Authority chip; zero free-text notes)
  const endorsements = skill.endorsements || [];
  const historyList =
    endorsements.length === 0
      ? el("p", { class: "muted-copy", text: "No sign-offs recorded yet." })
      : el(
          "div",
          { class: "slot-body" },
          endorsements.map((e) => {
            const authority = e.approver_authority || (e.approver_was_admin ? "line" : "peer");
            const approverDisplay = e.approver_name || "Former member";
            const isPeer = String(authority).toLowerCase() === "peer";
            return el(
              "div",
              {
                class: "metro-list-item",
                style: {
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "10px",
                  flexWrap: "wrap",
                },
              },
              [
                el("div", {}, [
                  el("strong", { class: "tabular", text: formatLevel(e.level) }),
                  el("span", { text: ` · ${approverDisplay}` }),
                  el("span", {
                    class: `badge${isPeer ? "" : " accent"}`,
                    style: { marginLeft: "8px" },
                    text: formatAuthorityLabel(authority),
                  }),
                ]),
                el("span", { class: "muted-copy tabular", text: formatDate(e.created_at) }),
              ]
            );
          })
        );

  body.appendChild(
    el("div", { class: "field-group" }, [
      el("div", { class: "section-header-inline" }, [
        el("span", { class: "section-label", text: "Sign-off history" }),
        skill.rubric_changed === true
          ? el("span", { class: "badge info", text: "Rubric updated since last endorsement" })
          : null,
      ]),
      historyList,
    ])
  );

  // Unobtrusive manager/admin footer action: Tailor a shared skill or edit a private individual track
  const isSelf = canPinSelf;
  function openPrivateSkillEditor({ mode, baseSkill, packId = null, revision = null, rawPayload = null }) {
    const isEdit = mode === "edit";
    const srcScale = (rawPayload && rawPayload.scale) || baseSkill.scale || {};
    const linesFrom = (arr) => (Array.isArray(arr) ? arr.join("\n") : "");
    const splitLines = (text) =>
      String(text || "")
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);

    const nameInput = el("input", {
      type: "text",
      class: "metro-input",
      value: (rawPayload && rawPayload.name) || baseSkill.name || "",
      maxlength: "140",
    });
    const summaryInput = el("textarea", {
      class: "metro-textarea",
      rows: "2",
      text: (rawPayload && rawPayload.summary) || baseSkill.summary || "",
    });
    const c2Input = el("textarea", {
      class: "metro-textarea",
      rows: "3",
      text: linesFrom(srcScale["2.0"] && srcScale["2.0"].criteria),
    });
    const c3Input = el("textarea", {
      class: "metro-textarea",
      rows: "3",
      text: linesFrom(srcScale["3.0"] && srcScale["3.0"].criteria),
    });
    const c4Input = el("textarea", {
      class: "metro-textarea",
      rows: "3",
      text: linesFrom(srcScale["4.0"] && srcScale["4.0"].criteria),
    });
    const wcInput = el("textarea", {
      class: "metro-textarea",
      rows: "3",
      placeholder: "Optional — one swappable applied-work context per line (no ticket IDs or due dates)",
      text: linesFrom((rawPayload && rawPayload.work_context) || baseSkill.work_context),
    });
    const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
    let currentRev = revision;

    openDialogModal({
      eyebrow: isEdit ? `Private track · ${learnerName}` : `Tailor skill · ${learnerName}`,
      title: isEdit ? `Edit private skill` : `Tailor "${baseSkill.name}" for ${learnerName}`,
      renderBody: (dlgBody, closeDlg) => {
        const saveBtn = el("button", {
          type: "submit",
          class: "metro-btn accent",
          text: isEdit ? "Save private skill" : `Create tailored skill for ${learnerName}`,
        });
        const form = el(
          "form",
          {
            class: "auth-form-stack",
            onSubmit: async (evt) => {
              evt.preventDefault();
              if (saveBtn.disabled) return;
              errEl.hidden = true;
              const cleanName = nameInput.value.trim();
              const cleanSummary = summaryInput.value.trim();
              const c2 = splitLines(c2Input.value);
              const c3 = splitLines(c3Input.value);
              const c4 = splitLines(c4Input.value);
              const wc = splitLines(wcInput.value);
              if (!cleanName || !cleanSummary || !c2.length || !c3.length || !c4.length) {
                errEl.textContent = "Name, summary, and at least one criterion for 2.0, 3.0, and 4.0 are required.";
                errEl.hidden = false;
                return;
              }
              const nextScale = {
                "2.0": {
                  label: (srcScale["2.0"] && srcScale["2.0"].label) || tierFallbackLabel(baseSkill.skill_type, "2.0"),
                  criteria: c2,
                },
                "3.0": {
                  label: (srcScale["3.0"] && srcScale["3.0"].label) || tierFallbackLabel(baseSkill.skill_type, "3.0"),
                  criteria: c3,
                },
                "4.0": {
                  label: (srcScale["4.0"] && srcScale["4.0"].label) || tierFallbackLabel(baseSkill.skill_type, "4.0"),
                  criteria: c4,
                },
              };
              saveBtn.disabled = true;
              saveBtn.textContent = "Saving…";
              try {
                let targetSkillId = baseSkill.id;
                if (isEdit) {
                  const nextPayload = {
                    ...(rawPayload || {}),
                    id: baseSkill.id,
                    domain_id: baseSkill.domain_id,
                    name: cleanName,
                    summary: cleanSummary,
                    scale: nextScale,
                    work_context: wc,
                    peer_mentorable: false,
                  };
                  await apiFetch(`/api/curricula/db-packs/${encodeURIComponent(packId)}/entities`, {
                    method: "PUT",
                    body: {
                      expected_revision: currentRev,
                      entity_type: "skill",
                      entity_id: baseSkill.id,
                      payload: nextPayload,
                    },
                  });
                } else {
                  const res = await cloneSkillToIndividual({
                    owner_user_id: state.learner.id,
                    source_skill_id: baseSkill.id,
                    overrides: {
                      name: cleanName,
                      summary: cleanSummary,
                      scale: nextScale,
                      work_context: wc,
                    },
                  });
                  targetSkillId = (res && res.skill && res.skill.id) || baseSkill.id;
                }
                closeDlg();
                await appHooks.refreshLearnerState();
                if (appState.view === "home") {
                  renderHomeView();
                } else if (appState.view === "tree" && appState.treeController) {
                  appHooks.renderTreeView();
                }
                showToast(
                  isEdit
                    ? `Updated private skill for ${learnerName}.`
                    : `Created tailored private skill for ${learnerName}.`
                );
                if (getSkillById(targetSkillId)) openSkillModal(targetSkillId);
              } catch (err) {
                if (err && err.status === 409 && err.data && err.data.current_revision != null) {
                  currentRev = Number(err.data.current_revision);
                  errEl.textContent = `This private track was updated elsewhere (Rev ${currentRev}). Review your changes and click Save again.`;
                } else {
                  errEl.textContent = (err && err.message) || "Could not save private skill.";
                }
                errEl.hidden = false;
                saveBtn.disabled = false;
                saveBtn.textContent = isEdit ? "Save private skill" : `Create tailored skill for ${learnerName}`;
              }
            },
          },
          [
            el("p", {
              class: "muted-copy",
              text: isEdit
                ? "Changes apply only to this member's private track (manager sign-off only)."
                : `Creates a private copy in ${learnerName}'s individual track without changing the shared team skill.`,
            }),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "Skill name" }),
              nameInput,
            ]),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "Summary" }),
              summaryInput,
            ]),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "2.0 Foundations criteria (one per line)" }),
              c2Input,
            ]),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "3.0 Target criteria (one per line)" }),
              c3Input,
            ]),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "4.0 Advanced criteria (one per line)" }),
              c4Input,
            ]),
            el("div", { class: "field-group" }, [
              el("label", { class: "field-label", text: "Applied work contexts (optional, one per line)" }),
              wcInput,
            ]),
            errEl,
            el("div", { class: "card-actions-row" }, [
              saveBtn,
              el("button", {
                type: "button",
                class: "metro-btn subtle",
                text: "Cancel",
                onClick: closeDlg,
              }),
            ]),
          ]
        );
        dlgBody.appendChild(form);
      },
    });
  }

  const canManageLineMember =
    !isSelf &&
    Boolean(
      viewer.is_super_admin ||
        (skill.approval &&
          skill.approval.viewer_can_approve &&
          Number(skill.approval.viewer_max_level) >= 4.0)
    ) &&
    state.learner &&
    state.learner.id != null;

  if (canManageLineMember && !isIndividual) {
    const tailorBtn = el("button", {
      type: "button",
      class: "metro-btn subtle sm",
      text: `Tailor for ${learnerName}`,
      onClick: () => openPrivateSkillEditor({ mode: "clone", baseSkill: skill }),
    });
    body.appendChild(
      el("div", { class: "skill-modal-footer" }, [
        el("span", {
          class: "muted-copy",
          text: "Need a role-specific version?",
        }),
        tailorBtn,
      ])
    );
  } else if (canManageLineMember && isIndividual && skill.pack_id) {
    const editPrivBtn = el("button", {
      type: "button",
      class: "metro-btn subtle sm",
      text: "Edit private skill",
      onClick: async () => {
        if (editPrivBtn.disabled) return;
        editPrivBtn.disabled = true;
        editPrivBtn.textContent = "Loading…";
        try {
          const packRes = await apiFetch(`/api/curricula/db-packs/${encodeURIComponent(skill.pack_id)}`);
          const packMeta = (packRes && packRes.pack) || packRes || {};
          const ents = (packRes && packRes.entities) || [];
          const ent = ents.find((e) => e.entity_type === "skill" && e.entity_id === skill.id);
          editPrivBtn.disabled = false;
          editPrivBtn.textContent = "Edit private skill";
          openPrivateSkillEditor({
            mode: "edit",
            baseSkill: skill,
            packId: skill.pack_id,
            revision: Number(packMeta.revision || 1),
            rawPayload: ent && ent.payload ? ent.payload : null,
          });
        } catch (err) {
          editPrivBtn.disabled = false;
          editPrivBtn.textContent = "Edit private skill";
          showToast((err && err.message) || "Could not load private skill for editing.", "error");
        }
      },
    });
    body.appendChild(
      el("div", { class: "skill-modal-footer" }, [
        el("span", {
          class: "muted-copy",
          text: "Private individual track (manager sign-off only).",
        }),
        editPrivBtn,
      ])
    );
  }

  openModal("skillModalBackdrop");
}

export function openSignoffModal(skillId) {
  const state = appState.learnerState;
  const skill = getSkillById(skillId);
  if (!state || !skill) return;

  const viewer = state.viewer || {};
  const viewerId = viewer.id != null ? Number(viewer.id) : Number(appState.user?.id);
  const learnerId = Number(state.learner?.id);
  const learnerName = userDisplayName(state.learner) || "Team member";
  const approval = skill.approval || {};

  if (!viewer.is_self && !approval.viewer_can_approve) {
    showToast("You have read-only visibility on this skill.", "error");
    return;
  }

  const titleEl = document.getElementById("signoffModalTitle");
  const body = document.getElementById("signoffModalBody");
  titleEl.textContent = `Sign off: ${skill.name}`;
  clear(body);

  // Build approver chips:
  // - When viewing someone else, restrict strictly to the logged-in viewer (direct approval only)
  //   so managers/visibility-grant viewers can never accidentally create self-requests.
  // - When viewing self, exclude self (zero self-sign-off) and list eligible managers/mentors.
  const rawChips = Array.isArray(approval.chips) ? approval.chips : [];
  const chips = [];
  const seenIds = new Set();
  if (!viewer.is_self) {
    if (approval.viewer_can_approve && viewerId && viewerId !== learnerId) {
      const vmax = approval.viewer_max_level != null ? Number(approval.viewer_max_level) : 4.0;
      chips.push({
        id: viewerId,
        name: userDisplayName(appState.user) || "You",
        relation: vmax <= 3.0 ? "mentor" : viewer.is_super_admin ? "guide" : "line",
        max_level: vmax,
      });
      seenIds.add(viewerId);
    }
  } else {
    for (const c of rawChips) {
      if (!c || c.id == null) continue;
      const cid = Number(c.id);
      if (cid === learnerId || seenIds.has(cid)) continue;
      seenIds.add(cid);
      chips.push({
        id: cid,
        name: c.name || c.display_name || `Member #${cid}`,
        relation: c.relation || "line",
        max_level: c.max_level != null ? Number(c.max_level) : approverMaxLevel(c),
      });
    }
    chips.sort((a, b) => {
      const aIsLine = a.relation !== "mentor" && a.relation !== "peer";
      const bIsLine = b.relation !== "mentor" && b.relation !== "peer";
      if (aIsLine !== bIsLine) return aIsLine ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
  }

  let selectedApproverId = chips.length > 0 ? chips[0].id : null;
  const initialApprover = chips.find((c) => c.id === selectedApproverId) || null;
  const viewerMaxLimit =
    !viewer.is_self && approval.viewer_can_approve && approval.viewer_max_level != null
      ? Number(approval.viewer_max_level)
      : 4.0;
  const initialMax = initialApprover
    ? Math.min(approverMaxLevel(initialApprover), initialApprover.id === viewerId ? viewerMaxLimit : 4.0)
    : 4.0;
  let selectedLevel = Math.min(initialMax, Math.max(0.5, Number(skill.effective_level || 0) + 0.5));

  let pollTimer = null;
  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  const isWorkSkill = skill.skill_type === "work_activity";
  const LEVEL_SUBTAGS = {
    0.5: "Starting",
    1.0: "With help",
    1.5: "Building",
    2.0: "Foundations",
    2.5: isWorkSkill ? "With review" : "Nearly there",
    3.0: isWorkSkill ? "Entrusted" : "Proficient",
    3.5: "Beyond",
    4.0: "Advanced",
  };

  async function submitDirectEndorsement(level) {
    const prevSkill = getSkillById(skill.id);
    const prevLevel = Number(prevSkill?.effective_level || 0);
    const prevDomain = prevSkill ? getDomainById(prevSkill.domain_id) : null;
    const prevDomainEarned = Boolean(prevDomain?.badge_earned);
    const prevHadGold = (appState.learnerState?.badges || []).some(
      (b) => b.kind === "skill" && b.tier === "gold"
    );

    const res = await apiFetch("/api/endorsements", {
      method: "POST",
      body: {
        learner_id: learnerId,
        skill_id: skill.id,
        level,
      },
    });
    stopPolling();
    closeModal("signoffModalBackdrop");
    await appHooks.refreshLearnerState();
    appHooks.refreshCurrentUser();

    const updatedSkill = getSkillById(skill.id) || res.skill;
    const newLevel = Number(updatedSkill ? updatedSkill.effective_level : level);
    const updatedDomain = updatedSkill ? getDomainById(updatedSkill.domain_id) : prevDomain;
    const newlyEarnedDomain = Boolean(updatedDomain?.badge_earned && !prevDomainEarned);
    const newlyGold = newLevel >= 4.0 && prevLevel < 4.0;
    const newlySolid = newLevel >= 3.0 && prevLevel < 3.0 && !newlyGold;
    const newlyPreview = newLevel >= 2.0 && prevLevel < 2.0 && !newlySolid && !newlyGold;
    const firstPeerMentor = newlyGold && !prevHadGold;

    const homeWillCelebrate =
      appState.view === "home" &&
      isViewingOwnLearnerState() &&
      Boolean(appState.learnerState?.celebrations?.pending_home?.has_any);

    if (appState.view === "home") {
      renderHomeView();
    } else if (appState.view === "admin" && appState.adminTab === "overview") {
      appHooks.refreshGuideHub();
    }
    if (appState.view === "tree" && appState.treeController) {
      const shouldCelebrateMap =
        isViewingOwnLearnerState() &&
        (newlyGold ||
          newlySolid ||
          newlyPreview ||
          newlyEarnedDomain ||
          appState.learnerState?.celebrations?.pending_map?.has_any);
      if (shouldCelebrateMap && !document.getElementById("skillModalBackdrop").hidden) {
        closeModal("skillModalBackdrop");
      }
      appHooks.renderTreeView(shouldCelebrateMap ? { sourceSkillIds: [skill.id] } : {});
    }
    if (!document.getElementById("skillModalBackdrop").hidden) {
      openSkillModal(skill.id);
    }

    if (updatedSkill && updatedSkill.pending_peer_endorsement && updatedSkill.effective_level < level) {
      const p = updatedSkill.pending_peer_endorsement;
      showToast(`Recorded ${p.count}/${p.required} Peer Mentor sign-off for ${formatLevel(p.target_level)}.`);
    } else if (!homeWillCelebrate && newlyEarnedDomain && updatedDomain) {
      showShineToast(
        {
          id: updatedDomain.id,
          kind: "domain",
          tier: "solid",
          name: updatedDomain.name,
          domain_icon: updatedDomain.icon,
          badge_icon: updatedDomain.badge_icon,
        },
        `Domain complete: ${updatedDomain.name}`,
        firstPeerMentor
          ? `${skill.name} reached 4.0. Peer Mentor unlocked.`
          : `All enabled skills in ${updatedDomain.name} are at 3.0 or above.`
      );
    } else if (!homeWillCelebrate && newlyGold) {
      showShineToast(
        {
          id: skill.id,
          kind: "skill",
          tier: "gold",
          name: skill.name,
          domain_icon: updatedDomain?.icon,
          badge_icon: updatedSkill?.badge_icon,
        },
        `Advanced (4.0): ${skill.name}`,
        firstPeerMentor && skill.peer_mentorable !== false
          ? "Peer Mentor unlocked. You can now sign off peers up to 3.0."
          : "Recorded at 4.0."
      );
    } else if (!homeWillCelebrate && newlySolid) {
      showShineToast(
        {
          id: skill.id,
          kind: "skill",
          tier: "solid",
          name: skill.name,
          domain_icon: updatedDomain?.icon,
          badge_icon: updatedSkill?.badge_icon,
        },
        `${isWorkSkill ? "Entrusted" : "Proficient"} (3.0): ${skill.name}`,
        `Recorded at ${formatLevel(newLevel)}.`
      );
    } else if (newlyPreview) {
      showShineToast(
        {
          id: skill.id,
          kind: "skill",
          tier: "preview",
          name: skill.name,
          domain_icon: updatedDomain?.icon,
          badge_icon: updatedSkill?.badge_icon,
        },
        `Foundations (2.0): ${skill.name}`,
        isWorkSkill
          ? "Cleared for supervised work. Next: Entrusted (3.0)."
          : "Next: demonstrate it independently for Proficient (3.0)."
      );
    } else {
      showToast(`${skill.name} recorded at ${formatLevel(newLevel)}.`);
    }
  }

  function renderSentConfirmation(approverName, targetLevel, requestId) {
    stopPolling();
    clear(body);
    const baselineLevel = Number(skill.effective_level || 0);

    const cancelBtn = requestId
      ? el("button", {
          type: "button",
          class: "metro-btn subtle",
          text: "Cancel request",
          onClick: async () => {
            if (cancelBtn.disabled) return;
            cancelBtn.disabled = true;
            try {
              stopPolling();
              await cancelPendingSignoffRequest(requestId, skill.id);
              renderSignoffForm();
            } catch (err) {
              cancelBtn.disabled = false;
              showToast(err.message || "Could not cancel request.", "error");
            }
          },
        })
      : null;

    body.appendChild(
      el("div", { class: "signoff-sent-state" }, [
        el("div", { class: "callout-banner info" }, [
          el("strong", {
            text: `Sent to ${approverName} (${formatLevel(targetLevel)})`,
          }),
          el("span", {
            class: "muted-copy",
            text: `Sent to ${approverName}. You can close this \u2014 the map updates when they confirm.`,
          }),
        ]),
        el("div", { class: "card-actions-row", style: { justifyContent: "flex-end" } }, [
          cancelBtn,
          el("button", {
            type: "button",
            class: "metro-btn accent",
            text: "Done",
            onClick: () => closeModal("signoffModalBackdrop"),
          }),
        ]),
      ])
    );

    // Gentle short poll while modal remains open so side-by-side approval updates live
    pollTimer = setInterval(async () => {
      const backdrop = document.getElementById("signoffModalBackdrop");
      if (!backdrop || backdrop.hidden) {
        stopPolling();
        return;
      }
      try {
        await appHooks.refreshLearnerState();
        const fresh = getSkillById(skill.id);
        if (!fresh) return;
        const freshPending = fresh.approval && fresh.approval.pending_request;
        if (Number(fresh.effective_level || 0) > baselineLevel || (!freshPending && requestId)) {
          stopPolling();
          if (appState.view === "home") renderHomeView();
          else if (appState.view === "tree" && appState.treeController) appHooks.renderTreeView();
          if (!document.getElementById("skillModalBackdrop").hidden) openSkillModal(skill.id);
          closeModal("signoffModalBackdrop");
          if (Number(fresh.effective_level || 0) > baselineLevel) {
            showToast(`${skill.name} confirmed at ${formatLevel(fresh.effective_level)}.`);
          }
        }
      } catch {
        // ignore transient poll errors
      }
    }, 5000);
  }

  function renderSignoffForm() {
    stopPolling();
    clear(body);

    const freshSkill = getSkillById(skill.id) || skill;
    const existingPending = freshSkill.approval && freshSkill.approval.pending_request;

    // Header context line: Name · currently X.X
    const currentStatusNote =
      isWorkSkill && Number(freshSkill.effective_level || 0) === 2.5 ? " · With review" : "";
    body.appendChild(
      el("div", { class: "signoff-subject-meta muted-copy tabular" }, [
        el("strong", { text: learnerName }),
        document.createTextNode(
          ` · currently ${formatLevel(freshSkill.effective_level)}${currentStatusNote}`
        ),
      ])
    );

    if (existingPending && viewer.is_self) {
      const cancelExistingBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Cancel request",
        onClick: async () => {
          if (cancelExistingBtn.disabled) return;
          cancelExistingBtn.disabled = true;
          try {
            await cancelPendingSignoffRequest(existingPending.id, skill.id);
            renderSignoffForm();
          } catch (err) {
            cancelExistingBtn.disabled = false;
            showToast(err.message || "Could not cancel request.", "error");
          }
        },
      });
      body.appendChild(
        el("div", { class: "callout-banner warning" }, [
          el("div", { class: "pending-req-callout-row" }, [
            el("span", {
              text: `Pending request: ${formatLevel(existingPending.target_level)} · awaiting ${existingPending.approver_name || "reviewer"}`,
            }),
            cancelExistingBtn,
          ]),
        ])
      );
    }

    const levelGrid = el("div", { class: "level-grid-8" });
    const levelBtns = new Map();
    const approverGrid = el("div", { class: "chip-list" });
    const actionWrap = el("div", { class: "signoff-action-wrap" });

    function activeApprover() {
      return chips.find((c) => c.id === selectedApproverId) || null;
    }

    function maxLevelForCurrentSelection() {
      const chosen = activeApprover();
      if (!chosen) return 4.0;
      const chipMax = approverMaxLevel(chosen);
      if (chosen.id === viewerId && approval.viewer_max_level != null) {
        return Math.min(chipMax, Number(approval.viewer_max_level));
      }
      return chipMax;
    }

    function syncLevelButtons() {
      const maxAllowed = maxLevelForCurrentSelection();
      if (selectedLevel > maxAllowed) {
        selectedLevel = maxAllowed;
      }
      levelBtns.forEach((btnEl, lvl) => {
        const disabled = chips.length > 0 && lvl > maxAllowed;
        const active = !disabled && lvl === selectedLevel;
        btnEl.disabled = disabled;
        btnEl.classList.toggle("active", active);
        btnEl.setAttribute("aria-pressed", String(active));
        if (disabled) {
          btnEl.title =
            activeApprover() && activeApprover().id === viewerId
              ? "Peer Mentors can confirm up to 3.0. Levels 3.5–4.0 require a manager."
              : "Peer Mentors can confirm up to 3.0. Select a manager for 3.5–4.0.";
        } else {
          btnEl.removeAttribute("title");
        }
      });
    }

    function renderApproverAndAction() {
      clear(approverGrid);
      clear(actionWrap);
      syncLevelButtons();

      if (chips.length === 0) {
        approverGrid.appendChild(
          el("p", {
            class: "muted-copy",
            text: `No one is configured to confirm ${formatLevel(selectedLevel)} for this skill yet.`,
          })
        );
        return;
      }

      chips.forEach((approver) => {
        const isSelected = approver.id === selectedApproverId;
        const relLabel = approverRelationLabel(approver.relation);
        approverGrid.appendChild(
          el("button", {
            type: "button",
            class: `metro-btn sm${isSelected ? " active" : ""}`,
            "aria-pressed": String(isSelected),
            text: `${approver.name} \u2014 ${relLabel}`,
            onClick: () => {
              selectedApproverId = approver.id;
              const nextMax = maxLevelForCurrentSelection();
              if (selectedLevel > nextMax) selectedLevel = nextMax;
              renderApproverAndAction();
            },
          })
        );
      });

      const chosen = activeApprover();
      if (!chosen) return;

      const isViewerApproving = chosen.id === viewerId && Boolean(approval.viewer_can_approve);
      if (isViewerApproving) {
        const approveBtn = el("button", {
          type: "button",
          class: "metro-btn accent",
          style: { width: "100%" },
          text: `Approve ${formatLevel(selectedLevel)}`,
          onClick: async () => {
            if (approveBtn.disabled) return;
            approveBtn.disabled = true;
            approveBtn.textContent = "Recording…";
            try {
              await submitDirectEndorsement(selectedLevel);
            } catch (err) {
              showToast(err.message || "Could not record sign-off.", "error");
              approveBtn.disabled = false;
              approveBtn.textContent = `Approve ${formatLevel(selectedLevel)}`;
            }
          },
        });
        actionWrap.appendChild(approveBtn);
      } else {
        const askBtn = el("button", {
          type: "button",
          class: "metro-btn accent",
          style: { width: "100%" },
          text: `Ask ${chosen.name} to review ${formatLevel(selectedLevel)}`,
          onClick: async () => {
            if (askBtn.disabled) return;
            askBtn.disabled = true;
            askBtn.textContent = "Sending…";
            try {
              const res = await apiFetch("/api/signoff-requests", {
                method: "POST",
                body: {
                  skill_id: skill.id,
                  target_level: selectedLevel,
                  approver_id: chosen.id,
                },
              });
              const reqId = (res && res.request && res.request.id) || (res && res.id) || null;
              await appHooks.refreshLearnerState();
              if (appState.view === "home") renderHomeView();
              else if (appState.view === "tree" && appState.treeController) appHooks.renderTreeView();
              if (!document.getElementById("skillModalBackdrop").hidden) openSkillModal(skill.id);
              renderSentConfirmation(chosen.name, selectedLevel, reqId);
            } catch (err) {
              showToast(err.message || "Could not send sign-off request.", "error");
              askBtn.disabled = false;
              askBtn.textContent = `Ask ${chosen.name} to review ${formatLevel(selectedLevel)}`;
            }
          },
        });
        actionWrap.appendChild(askBtn);
      }
    }

    LEVELS_ALL.forEach((lvl) => {
      const b = el(
        "button",
        {
          type: "button",
          class: `metro-btn level-btn${lvl === selectedLevel ? " active" : ""}${lvl === 3.0 ? " level-btn-target" : ""}`,
          "aria-pressed": String(lvl === selectedLevel),
          onClick: () => {
            if (b.disabled) return;
            selectedLevel = lvl;
            renderApproverAndAction();
          },
        },
        [
          el("span", { class: "tabular", text: formatLevel(lvl) }),
          el("small", { text: LEVEL_SUBTAGS[lvl] || "" }),
        ]
      );
      levelBtns.set(lvl, b);
      levelGrid.appendChild(b);
    });

    const signoffScale = skill.scale || {};
    const criteriaPreview = el("details", { class: "flyout-disclosure" }, [
      el("summary", { text: "View proficiency criteria (2.0 – 4.0)" }),
      el(
        "div",
        { class: "scale-tiers", style: { marginTop: "8px" } },
        ["2.0", "3.0", "4.0"].map((k) => {
          const tier = signoffScale[k] || {};
          const items = Array.isArray(tier.criteria) ? tier.criteria : [];
          return el("div", { class: "scale-tier" }, [
            el("div", { class: "scale-tier-head" }, [
              el("span", { class: "scale-score-tag", text: k }),
              el("strong", { text: tier.label || tierFallbackLabel(skill.skill_type, k) }),
            ]),
            el(
              "ul",
              { class: "criteria-ul" },
              items.length ? items.map((c) => el("li", { text: c })) : [el("li", { text: "No criteria defined." })]
            ),
          ]);
        })
      ),
    ]);

    body.appendChild(criteriaPreview);
    body.appendChild(
      el("div", { class: "field-group" }, [
        el("span", { class: "field-label", text: "Proficiency level" }),
        levelGrid,
      ])
    );
    body.appendChild(
      el("div", { class: "field-group" }, [
        el("div", { class: "section-header-inline" }, [
          el("span", { class: "field-label", text: "Signing" }),
          skill.peer_mentorable === false
            ? el("span", { class: "badge subtle", text: "Manager sign-off only" })
            : null,
        ]),
        approverGrid,
      ])
    );
    body.appendChild(buildCalmCheckTip());
    body.appendChild(actionWrap);

    renderApproverAndAction();
  }

  renderSignoffForm();
  openModal("signoffModalBackdrop", stopPolling);
}
