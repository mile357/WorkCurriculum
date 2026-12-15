/**
 * WorkCurriculum — Team: Subtree-Scoped My Team View & Peer Mentor Request Queue
 * Powered by a single lightweight GET /api/team?root=<id> call (zero N+1 /api/state fan-out).
 */

import { apiFetch } from "../api.js?v=47";
import {
  LEVELS_ALL,
  formatAuthorityLabel,
  formatDate,
  formatLevel,
  tierFallbackLabel,
} from "../constants.js?v=47";
import { openSignoffModal } from "../modals.js?v=47";
import { appHooks, appState, userDisplayName } from "../state.js?v=47";
import { clear, el, openDialogModal, showToast } from "../ui-kit.js?v=47";
import { openBundleImportDialog } from "./guide-packs-panel.js?v=47";
import { openPlacementReviewModal } from "./guide-placements.js?v=47";

const SVG_NS = "http://www.w3.org/2000/svg";

let overviewLoadSeq = 0;

function overviewIcon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const add = (tag, attrs) => {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.appendChild(n);
  };
  if (name === "check") {
    add("path", { d: "M20 6 9 17l-5-5" });
  } else if (name === "globe") {
    add("circle", { cx: "12", cy: "12", r: "9" });
    add("path", { d: "M3 12h18" });
    add("path", { d: "M12 3a14.5 14.5 0 0 0 0 18 14.5 14.5 0 0 0 0-18" });
  } else if (name === "home") {
    add("path", { d: "M3 10.5 12 3l9 7.5" });
    add("path", { d: "M5 9.5V20h14V9.5" });
    add("path", { d: "M9.5 20v-6h5v6" });
  } else if (name === "upload") {
    add("path", { d: "M12 16V4m0 0-4 4m4-4 4 4" });
    add("path", { d: "M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2" });
  }
  return svg;
}

function iconBtn({ icon, label, disabled = false, onClick }) {
  const btn = el("button", {
    type: "button",
    class: "icon-action-btn",
    title: label,
    "aria-label": label,
    disabled,
    onClick,
  });
  btn.appendChild(overviewIcon(icon));
  return btn;
}

async function openOnDemandSignoff(person, skillId = null) {
  const personName = userDisplayName(person) || "Team member";
  try {
    const data = await apiFetch(`/api/state?learner_id=${encodeURIComponent(person.id)}`);
    appState.inspectingLearnerId = person.id;
    appState.learnerState = data;
    if (skillId) {
      openSignoffModal(skillId);
      return;
    }
    openQuickSkillPicker(person, data);
  } catch (err) {
    showToast((err && err.message) || `Could not load skills for ${personName}.`, "error");
  }
}

function openQuickSkillPicker(person, data) {
  const personName = userDisplayName(person) || "Team member";
  const domainsById = new Map((data.domains || []).map((d) => [d.id, d]));
  const unlockedSkills = (data.skills || [])
    .filter((s) => s.status !== "locked")
    .sort((a, b) => {
      if (Boolean(a.is_active) !== Boolean(b.is_active)) return a.is_active ? -1 : 1;
      return String(a.name || a.id).localeCompare(String(b.name || b.id));
    });

  openDialogModal({
    eyebrow: `Sign off · ${personName}`,
    title: "Choose a skill",
    renderBody: (body, close) => {
      const searchInput = el("input", {
        type: "search",
        class: "metro-input",
        placeholder: "Search unlocked skills or domains…",
      });
      const listWrap = el("div", {
        class: "slot-body",
        style: { padding: "10px 0 0", maxHeight: "52vh", overflowY: "auto" },
      });

      const renderList = () => {
        clear(listWrap);
        const q = searchInput.value.trim().toLowerCase();
        const matches = unlockedSkills.filter((s) => {
          if (!q) return true;
          const dom = domainsById.get(s.domain_id);
          const domName = dom ? dom.name.toLowerCase() : "";
          return String(s.name || "").toLowerCase().includes(q) || domName.includes(q);
        });

        if (matches.length === 0) {
          listWrap.appendChild(
            el("p", {
              class: "muted-copy",
              text: q ? "No matching unlocked skills." : "No unlocked skills available yet.",
            })
          );
          return;
        }

        if (matches.length > 40) {
          listWrap.appendChild(
            el("p", {
              class: "muted-copy",
              style: { fontSize: "12.5px", marginBottom: "6px" },
              text: `Showing 40 of ${matches.length} skills — type to narrow.`,
            })
          );
        }

        matches.slice(0, 40).forEach((skill) => {
          const dom = domainsById.get(skill.domain_id);
          listWrap.appendChild(
            el(
              "button",
              {
                type: "button",
                class: "metro-list-item",
                style: {
                  width: "100%",
                  textAlign: "left",
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "12px",
                  cursor: "pointer",
                },
                onClick: () => {
                  close();
                  appState.inspectingLearnerId = person.id;
                  appState.learnerState = data;
                  openSignoffModal(skill.id);
                },
              },
              [
                el("div", {}, [
                  el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                    el("strong", { text: skill.name }),
                    skill.is_active ? el("span", { class: "badge accent", text: "Focused" }) : null,
                  ]),
                  el("div", {
                    class: "muted-copy",
                    text: dom ? dom.name : skill.domain_id,
                  }),
                ]),
                el("span", {
                  class: "badge tabular",
                  text: formatLevel(skill.effective_level),
                }),
              ]
            )
          );
        });
      };

      searchInput.addEventListener("input", renderList);
      body.appendChild(searchInput);
      body.appendChild(listWrap);
      renderList();
      requestAnimationFrame(() => searchInput.focus());
    },
  });
}

function openAdjustRequestDialog(req, { maxLevel = 4.0, requesterName = "", onResolved } = {}) {
  const isWork = req.skill_type === "work_activity";
  const SUBTAGS = {
    0.5: "Starting",
    1.0: "With help",
    1.5: "Building",
    2.0: "Foundations",
    2.5: isWork ? "With review" : "Nearly there",
    3.0: isWork ? "Entrusted" : "Proficient",
    3.5: "Beyond",
    4.0: "Advanced",
  };
  let chosenLevel = Math.min(maxLevel, Number(req.target_level || 2.5));

  openDialogModal({
    eyebrow: `Adjust sign-off · ${requesterName || req.learner_name || "Team member"}`,
    title: req.skill_name || req.skill_id,
    renderBody: (body, close) => {
      const grid = el("div", { class: "level-grid-8" });
      const btns = new Map();

      const confirmBtn = el("button", {
        type: "button",
        class: "metro-btn accent",
        text: `Record ${formatLevel(chosenLevel)}`,
      });

      const declineBtn = el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Decline request",
      });

      function syncBtns() {
        btns.forEach((btnEl, lvl) => {
          const disabled = lvl > maxLevel;
          const active = !disabled && lvl === chosenLevel;
          btnEl.disabled = disabled;
          btnEl.classList.toggle("active", active);
          btnEl.setAttribute("aria-pressed", String(active));
          if (disabled) {
            btnEl.title = "Peer Mentors can confirm up to 3.0.";
          }
        });
        confirmBtn.textContent = `Record ${formatLevel(chosenLevel)}`;
      }

      LEVELS_ALL.forEach((lvl) => {
        const b = el(
          "button",
          {
            type: "button",
            class: `metro-btn level-btn${lvl === 3.0 ? " level-btn-target" : ""}`,
            onClick: () => {
              if (b.disabled) return;
              chosenLevel = lvl;
              syncBtns();
            },
          },
          [
            el("span", { class: "tabular", text: formatLevel(lvl) }),
            el("small", { text: SUBTAGS[lvl] || "" }),
          ]
        );
        btns.set(lvl, b);
        grid.appendChild(b);
      });

      confirmBtn.addEventListener("click", async () => {
        if (confirmBtn.disabled) return;
        confirmBtn.disabled = true;
        declineBtn.disabled = true;
        try {
          await apiFetch(`/api/signoff-requests/${encodeURIComponent(req.id)}/resolve`, {
            method: "POST",
            body: { action: "adjust", level: chosenLevel },
          });
          close();
          showToast(`Recorded ${req.skill_name || req.skill_id} at ${formatLevel(chosenLevel)}.`);
          if (typeof onResolved === "function") await onResolved();
        } catch (err) {
          confirmBtn.disabled = false;
          declineBtn.disabled = false;
          showToast(err.message || "Could not record sign-off.", "error");
        }
      });

      declineBtn.addEventListener("click", async () => {
        if (declineBtn.disabled) return;
        confirmBtn.disabled = true;
        declineBtn.disabled = true;
        try {
          await apiFetch(`/api/signoff-requests/${encodeURIComponent(req.id)}/resolve`, {
            method: "POST",
            body: { action: "decline" },
          });
          close();
          showToast("Request declined.");
          if (typeof onResolved === "function") await onResolved();
        } catch (err) {
          confirmBtn.disabled = false;
          declineBtn.disabled = false;
          showToast(err.message || "Could not decline request.", "error");
        }
      });

      body.appendChild(
        el("p", {
          class: "muted-copy tabular",
          text: `Requested ${formatLevel(req.target_level)} · currently ${formatLevel(req.current_level)}`,
        })
      );
      const scaleDetails = buildScalePreviewDetails(req);
      if (scaleDetails) {
        body.appendChild(scaleDetails);
      }
      body.appendChild(
        el("div", { class: "field-group" }, [
          el("span", { class: "field-label", text: "Select level to record" }),
          grid,
        ])
      );
      body.appendChild(
        el("div", { class: "card-actions-row", style: { justifyContent: "space-between", marginTop: "8px" } }, [
          declineBtn,
          confirmBtn,
        ])
      );

      syncBtns();
    },
  });
}

function buildScalePreviewDetails(req) {
  const scale = req && req.scale;
  if (!scale || typeof scale !== "object") return null;
  const tiers = ["2.0", "3.0", "4.0"]
    .map((scoreKey) => {
      const t = scale[scoreKey];
      if (!t) return null;
      const criteria = Array.isArray(t.criteria) ? t.criteria : [];
      return el("div", { class: "scale-tier" }, [
        el("div", { class: "scale-tier-head" }, [
          el("span", { class: "scale-score-tag", text: scoreKey }),
          el("strong", { text: t.label || tierFallbackLabel(req.skill_type, scoreKey) }),
        ]),
        el(
          "ul",
          { class: "criteria-ul" },
          criteria.map((c) => el("li", { text: c }))
        ),
      ]);
    })
    .filter(Boolean);

  if (tiers.length === 0) return null;
  return el("details", { class: "peer-req-scale" }, [
    el("summary", { class: "field-label half-step-summary", text: "View proficiency criteria (2.0 – 4.0)" }),
    el("div", { class: "scale-tiers", style: { marginTop: "8px" } }, tiers),
  ]);
}

function buildSubtreeSearchControl({ onDrillToRoot }) {
  const wrap = el("div", { class: "team-search-wrap" });
  const input = el("input", {
    type: "search",
    class: "metro-input team-search-input",
    placeholder: "Find a person…",
    "aria-label": "Find a person in your team",
    autocomplete: "off",
  });
  const dropdown = el("div", { class: "team-search-results", hidden: true, role: "listbox" });
  let debounceTimer = null;
  let searchSeq = 0;

  function closeDropdown() {
    dropdown.hidden = true;
    clear(dropdown);
  }

  async function runSearch(query) {
    const seq = ++searchSeq;
    if (!query) {
      closeDropdown();
      return;
    }
    try {
      const res = await apiFetch(
        `/api/people/search?q=${encodeURIComponent(query)}&scope=subtree`
      );
      if (seq !== searchSeq) return;
      const list = Array.isArray(res.people) ? res.people : [];
      clear(dropdown);
      if (list.length === 0) {
        dropdown.appendChild(
          el("div", { class: "team-search-empty muted-copy", text: "No matching people found." })
        );
      } else {
        list.slice(0, 12).forEach((p) => {
          const pName = userDisplayName(p);
          const row = el("div", { class: "team-search-row", role: "option" }, [
            el("div", { class: "team-search-identity" }, [
              el("strong", { text: pName }),
              p.job_title ? el("span", { class: "muted-copy", text: p.job_title }) : null,
            ]),
            el("div", { class: "team-search-actions" }, [
              iconBtn({
                icon: "home",
                label: `Open ${pName}'s Home`,
                onClick: () => {
                  closeDropdown();
                  appHooks.navigateTo("home", { learnerId: p.id });
                },
              }),
              iconBtn({
                icon: "globe",
                label: `Open ${pName}'s skill tree`,
                onClick: () => {
                  closeDropdown();
                  appHooks.openTreeView(p.id);
                },
              }),
              p.has_reports
                ? el("button", {
                    type: "button",
                    class: "metro-btn subtle sm",
                    text: `Team (${p.report_count || ""}) \u203a`,
                    onClick: () => {
                      closeDropdown();
                      input.value = "";
                      onDrillToRoot(p.id);
                    },
                  })
                : null,
            ]),
          ]);
          dropdown.appendChild(row);
        });
      }
      dropdown.hidden = false;
    } catch {
      if (seq !== searchSeq) return;
      closeDropdown();
    }
  }

  input.addEventListener("input", () => {
    clearTimeout(debounceTimer);
    const q = input.value.trim();
    if (!q) {
      closeDropdown();
      return;
    }
    debounceTimer = setTimeout(() => runSearch(q), 180);
  });

  input.addEventListener("keydown", (evt) => {
    if (evt.key === "Escape") {
      closeDropdown();
    }
  });

  const handleDocClick = (evt) => {
    if (!wrap.isConnected) {
      document.removeEventListener("click", handleDocClick);
      return;
    }
    if (!wrap.contains(evt.target)) closeDropdown();
  };
  document.addEventListener("click", handleDocClick);

  wrap.appendChild(input);
  wrap.appendChild(dropdown);
  return wrap;
}

export async function renderGuideOverviewTab(container, { switchTab, onRefreshHub } = {}) {
  const reqId = ++overviewLoadSeq;
  clear(container);
  container.appendChild(el("p", { class: "muted-copy", text: "Loading team\u2026" }));

  const rootParam =
    appState.teamRootId !== null && appState.teamRootId !== undefined
      ? `?root=${encodeURIComponent(appState.teamRootId)}`
      : "";

  let teamData;
  try {
    teamData = await apiFetch(`/api/team${rootParam}`);
  } catch (err) {
    if (reqId !== overviewLoadSeq) return;
    // If cached teamRootId is no longer valid, fall back to own root once
    if (appState.teamRootId !== null) {
      appState.teamRootId = null;
      return renderGuideOverviewTab(container, { switchTab, onRefreshHub });
    }
    clear(container);
    container.appendChild(
      el("p", { class: "form-error", text: err.message || "Could not load team." })
    );
    return;
  }

  if (reqId !== overviewLoadSeq) return;
  clear(container);

  const reloadAll = async () => {
    await appHooks.refreshCurrentUser();
    await renderGuideOverviewTab(container, { switchTab, onRefreshHub });
  };

  const drillToRoot = (nextRootId) => {
    appState.teamRootId = nextRootId === null || nextRootId === undefined ? null : Number(nextRootId);
    renderGuideOverviewTab(container, { switchTab, onRefreshHub });
  };

  const breadcrumbs = Array.isArray(teamData.breadcrumbs) ? teamData.breadcrumbs : [];
  const members = Array.isArray(teamData.members) ? teamData.members : [];
  const incomingPeerRequests = Array.isArray(teamData.incoming_peer_requests)
    ? teamData.incoming_peer_requests
    : [];

  // Header bar: Breadcrumbs + "Find a person…" subtree search
  const crumbNav = el("nav", { class: "team-breadcrumbs", "aria-label": "Team hierarchy" });
  const myId = Number(appState.user?.id);
  if (breadcrumbs.length === 0) {
    crumbNav.appendChild(el("span", { class: "team-crumb-current", text: "My team" }));
  } else {
    breadcrumbs.forEach((crumb, idx) => {
      const isFirst = idx === 0;
      const isLast = idx === breadcrumbs.length - 1;
      const label =
        isFirst && Number(crumb.id) === myId
          ? "My team"
          : `${crumb.display_name || crumb.name || "Team"}'s team`;
      if (idx > 0) {
        crumbNav.appendChild(el("span", { class: "team-crumb-sep", "aria-hidden": "true", text: "\u203a" }));
      }
      if (isLast) {
        crumbNav.appendChild(el("span", { class: "team-crumb-current", text: label }));
      } else {
        crumbNav.appendChild(
          el("button", {
            type: "button",
            class: "team-crumb-btn",
            text: label,
            onClick: () => drillToRoot(isFirst && Number(crumb.id) === myId ? null : crumb.id),
          })
        );
      }
    });
  }

  container.appendChild(
    el("div", { class: "team-header-bar" }, [
      crumbNav,
      buildSubtreeSearchControl({ onDrillToRoot: drillToRoot }),
    ])
  );

  // Band A: Incoming Sign-Off Requests (Peer Mentor single-skill cards + skip-level / Org Admin requests)
  if (incomingPeerRequests.length > 0) {
    const allMentor = incomingPeerRequests.every(
      (r) => !r.relation || String(r.relation).toLowerCase() === "mentor"
    );
    const peerSection = el("section", { class: "metro-slot peer-requests-band" }, [
      el("div", { class: "slot-header" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: allMentor ? "Peer Mentor" : "Incoming requests" }),
          el("h3", {
            class: "slot-title",
            text: allMentor
              ? `Peer sign-off requests (${incomingPeerRequests.length})`
              : `Sign-off requests (${incomingPeerRequests.length})`,
          }),
        ]),
      ]),
    ]);

    const reqList = el("div", { class: "slot-body" });
    incomingPeerRequests.forEach((req) => {
      const reqRelation = String(req.relation || "mentor").toLowerCase();
      const reqMaxLevel =
        req.max_level != null && Number.isFinite(Number(req.max_level))
          ? Number(req.max_level)
          : reqRelation === "mentor"
            ? 3.0
            : 4.0;
      const relationBadgeText = formatAuthorityLabel(reqRelation);

      const confirmBtn = el("button", {
        type: "button",
        class: "metro-btn accent sm",
        text: `\u2713 Confirm ${formatLevel(req.target_level)}`,
        onClick: async () => {
          if (confirmBtn.disabled) return;
          confirmBtn.disabled = true;
          try {
            await apiFetch(`/api/signoff-requests/${encodeURIComponent(req.id)}/resolve`, {
              method: "POST",
              body: { action: "approve" },
            });
            showToast(`Confirmed ${req.skill_name || req.skill_id} at ${formatLevel(req.target_level)}.`);
            await reloadAll();
          } catch (err) {
            confirmBtn.disabled = false;
            showToast(err.message || "Could not confirm sign-off.", "error");
          }
        },
      });

      const adjustBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Adjust\u2026",
        onClick: () =>
          openAdjustRequestDialog(req, {
            maxLevel: reqMaxLevel,
            requesterName: req.learner_name,
            onResolved: reloadAll,
          }),
      });

      const declineBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Decline",
        onClick: async () => {
          if (declineBtn.disabled) return;
          declineBtn.disabled = true;
          try {
            await apiFetch(`/api/signoff-requests/${encodeURIComponent(req.id)}/resolve`, {
              method: "POST",
              body: { action: "decline" },
            });
            showToast("Request declined.");
            await reloadAll();
          } catch (err) {
            declineBtn.disabled = false;
            showToast(err.message || "Could not decline request.", "error");
          }
        },
      });

      reqList.appendChild(
        el("article", { class: "metro-list-item peer-request-card" }, [
          el("div", { class: "peer-request-head" }, [
            el("div", {}, [
              el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                el("strong", { text: req.learner_name || "Colleague" }),
                el("span", { class: "muted-copy", text: "\u00b7" }),
                el("strong", { text: req.skill_name || req.skill_id }),
                el("span", {
                  class: `badge${reqRelation === "mentor" ? "" : " accent"}`,
                  text: relationBadgeText,
                }),
              ]),
              el("div", { class: "muted-copy tabular", style: { marginTop: "2px" } }, [
                `${req.domain_name ? `${req.domain_name} · ` : ""}${formatLevel(req.current_level)} \u2192 ${formatLevel(req.target_level)} · ${formatDate(req.created_at)}`,
              ]),
            ]),
            el("div", { class: "card-actions-row" }, [confirmBtn, adjustBtn, declineBtn]),
          ]),
          buildScalePreviewDetails(req),
        ])
      );
    });

    peerSection.appendChild(reqList);
    container.appendChild(peerSection);
  }

  // Band B: Subtree Direct Reports Grid (Uniform Team Cards — zero mastery counts, zero last_activity, zero Edit/Archive)
  if (members.length === 0) {
    if (incomingPeerRequests.length === 0) {
      container.appendChild(
        el("div", { class: "metro-slot" }, [
          el("div", { class: "slot-body" }, [
            el("p", {
              class: "muted-copy",
              text: "No direct reports at this level.",
            }),
          ]),
        ])
      );
    }
    return;
  }

  const grid = el("div", { class: "cards-grid" });

  members.forEach((person) => {
    const personName = userDisplayName(person) || "Team member";
    const isSelf = appState.user && Number(person.id) === Number(appState.user.id);
    const pendingReqs = Array.isArray(person.pending_requests_for_viewer)
      ? person.pending_requests_for_viewer
      : [];
    const pendingPlacementsCount = Number(person.pending_placements_count || 0);
    const focusSkills = Array.isArray(person.focus) ? person.focus : [];

    // Band 1: Identity (Name + Job Title + optional "Team of N ›" drill-in)
    const identityBand = el("div", { class: "person-card-identity" }, [
      el("div", { class: "person-card-name-row" }, [
        el("div", { class: "person-card-name-col" }, [
          el("div", { class: "chip-list", style: { alignItems: "center" } }, [
            el("h3", { class: "slot-title", text: personName }),
            person.is_super_admin ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
            isSelf ? el("span", { class: "badge info", text: "You" }) : null,
          ]),
          person.job_title
            ? el("div", { class: "person-card-title muted-copy", text: person.job_title })
            : null,
        ]),
        person.has_reports
          ? el("button", {
              type: "button",
              class: "metro-btn subtle sm team-drill-btn",
              text: `Team of ${person.report_count || ""} \u203a`.replace("  ", " "),
              title: `View ${personName}'s team`,
              onClick: () => drillToRoot(person.id),
            })
          : null,
      ]),
    ]);

    // Band 2: Uniform iconic action row (Home, Skill Tree, Sign off)
    const actionRow = el("div", { class: "pack-actions-bar person-card-actions" }, [
      iconBtn({
        icon: "home",
        label: `Open ${personName}'s Home`,
        onClick: () => appHooks.navigateTo("home", { learnerId: person.id }),
      }),
      iconBtn({
        icon: "globe",
        label: `Open ${personName}'s skill tree`,
        onClick: () => appHooks.openTreeView(person.id),
      }),
      !isSelf
        ? iconBtn({
            icon: "check",
            label: `Sign off a skill for ${personName}`,
            onClick: () => openOnDemandSignoff(person, null),
          })
        : null,
      !isSelf
        ? iconBtn({
            icon: "upload",
            label: `Import private track for ${personName}`,
            onClick: () =>
              openBundleImportDialog({
                lockedOwner: { id: person.id, name: personName },
                onImported: reloadAll,
              }),
          })
        : null,
    ]);

    // Band 3: Conditional Alert Band (Sign-off walkthrough requests + pending knowledge checks)
    const alertItems = [];
    pendingReqs.forEach((req) => {
      const confirmBtn = el("button", {
        type: "button",
        class: "metro-btn accent sm",
        text: "\u2713 Confirm",
        onClick: async () => {
          if (confirmBtn.disabled) return;
          confirmBtn.disabled = true;
          try {
            await apiFetch(`/api/signoff-requests/${encodeURIComponent(req.id)}/resolve`, {
              method: "POST",
              body: { action: "approve" },
            });
            showToast(`Confirmed ${req.skill_name || req.skill_id} at ${formatLevel(req.target_level)}.`);
            await reloadAll();
          } catch (err) {
            confirmBtn.disabled = false;
            showToast(err.message || "Could not confirm sign-off.", "error");
          }
        },
      });
      const adjustBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Adjust\u2026",
        onClick: () =>
          openAdjustRequestDialog(req, {
            maxLevel:
              req.max_level != null && Number.isFinite(Number(req.max_level))
                ? Number(req.max_level)
                : 4.0,
            requesterName: personName,
            onResolved: reloadAll,
          }),
      });

      const alertScalePreview = buildScalePreviewDetails(req);
      alertItems.push(
        el("div", { class: "team-alert-row", style: { flexWrap: "wrap" } }, [
          el("span", {
            class: "team-alert-text tabular",
            text: `Ready to walk through: ${req.skill_name || req.skill_id} \u2192 ${formatLevel(req.target_level)}`,
          }),
          el("div", { class: "card-actions-row" }, [confirmBtn, adjustBtn]),
          alertScalePreview
            ? el("div", { style: { flexBasis: "100%", marginTop: "4px" } }, [alertScalePreview])
            : null,
        ])
      );
    });

    if (pendingPlacementsCount > 0) {
      alertItems.push(
        el("button", {
          type: "button",
          class: "metro-btn accent sm person-card-pending-btn",
          text: `${pendingPlacementsCount} knowledge check${pendingPlacementsCount === 1 ? "" : "s"} to confirm`,
          onClick: async (evt) => {
            const btn = evt.currentTarget;
            if (btn.disabled) return;
            btn.disabled = true;
            try {
              const res = await apiFetch("/api/admin/placements");
              const allSubs = res.submissions || res.placements || [];
              const mine = allSubs.filter((s) => Number(s.learner_id) === Number(person.id));
              if (mine.length === 0) {
                showToast("No pending knowledge checks found for this person.");
                await reloadAll();
                return;
              }
              openPlacementReviewModal(mine, {
                learnerName: personName,
                onReviewed: reloadAll,
              });
            } catch (err) {
              showToast(err.message || "Could not load knowledge checks.", "error");
            } finally {
              btn.disabled = false;
            }
          },
        })
      );
    }

    const alertBand =
      alertItems.length > 0 ? el("div", { class: "team-alert-band" }, alertItems) : null;

    // Band 4: Focused skills (no mastery counts, no last_activity)
    const focusSection = el("div", { class: "field-group" }, [
      el("span", { class: "field-label", text: "Focused" }),
    ]);

    if (focusSkills.length === 0) {
      focusSection.appendChild(
        el("p", { class: "muted-copy", text: "No focus skills set." })
      );
    } else {
      const focusList = el("div", { class: "slot-body", style: { padding: "0" } });
      focusSkills.forEach((f) => {
        focusList.appendChild(
          el(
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
                el("strong", { text: f.name || f.skill_id }),
                el("div", {
                  class: "muted-copy tabular",
                  text: `Current: ${formatLevel(f.effective_level)}`,
                }),
              ]),
              !isSelf
                ? el("button", {
                    type: "button",
                    class: "metro-btn subtle sm",
                    text: "Sign off\u2026",
                    onClick: () => openOnDemandSignoff(person, f.skill_id),
                  })
                : null,
            ]
          )
        );
      });
      focusSection.appendChild(focusList);
    }

    grid.appendChild(
      el("article", { class: "metro-slot" }, [
        el("div", { class: "slot-header person-card-header" }, [
          identityBand,
          actionRow,
          alertBand,
        ]),
        el("div", { class: "slot-body" }, [focusSection]),
      ])
    );
  });

  container.appendChild(grid);
}
