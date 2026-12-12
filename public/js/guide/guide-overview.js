/**
 * WorkCurriculum — Team: Overview (Uniform Person Cards, Iconic Actions & Knowledge Checks)
 */

import { createBadgeSvg, formatBadgeTitle } from "../../badges.js?v=42";
import { printProficiencyScale } from "../../print.js?v=42";
import { apiFetch } from "../api.js?v=42";
import { formatLevel } from "../constants.js?v=42";
import { openSignoffModal, openSkillModal } from "../modals.js?v=42";
import { appHooks, appState } from "../state.js?v=42";
import { clear, el, openDialogModal, showToast } from "../ui-kit.js?v=42";
import { confirmDeletePerson, openPersonDialog, restorePerson } from "./guide-people.js?v=42";
import { openPlacementReviewModal } from "./guide-placements.js?v=42";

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
  if (name === "pencil") {
    add("path", { d: "M12 20h9" });
    add("path", { d: "M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z" });
  } else if (name === "check") {
    add("path", { d: "M20 6 9 17l-5-5" });
  } else if (name === "globe") {
    add("circle", { cx: "12", cy: "12", r: "9" });
    add("path", { d: "M3 12h18" });
    add("path", { d: "M12 3a14.5 14.5 0 0 0 0 18 14.5 14.5 0 0 0 0-18" });
  } else if (name === "home") {
    add("path", { d: "M3 10.5 12 3l9 7.5" });
    add("path", { d: "M5 9.5V20h14V9.5" });
    add("path", { d: "M9.5 20v-6h5v6" });
  } else if (name === "print") {
    add("path", { d: "M6 9V3h12v6" });
    add("path", { d: "M6 18H4a1 1 0 0 1-1-1v-6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v6a1 1 0 0 1-1 1h-2" });
    add("path", { d: "M6 14h12v7H6z" });
  } else if (name === "trash") {
    add("path", { d: "M3 6h18" });
    add("path", { d: "M8 6V4h8v2" });
    add("path", { d: "M19 6l-1 14H6L5 6" });
    add("path", { d: "M10 11v6" });
    add("path", { d: "M14 11v6" });
  } else if (name === "restore") {
    add("path", { d: "M21 12a9 9 0 1 1-3-6.7L21 8" });
    add("path", { d: "M21 3v5h-5" });
  }
  return svg;
}

function iconBtn({ icon, label, danger = false, disabled = false, onClick }) {
  const btn = el("button", {
    type: "button",
    class: `icon-action-btn${danger ? " danger" : ""}`,
    title: label,
    "aria-label": label,
    disabled,
    onClick,
  });
  btn.appendChild(overviewIcon(icon));
  return btn;
}

function openQuickSkillPicker(person, data, mode = "signoff") {
  const domainsById = new Map((data.domains || []).map((d) => [d.id, d]));
  const unlockedSkills = (data.skills || [])
    .filter((s) => s.status !== "locked")
    .sort((a, b) => {
      if (Boolean(a.is_active) !== Boolean(b.is_active)) return a.is_active ? -1 : 1;
      return String(a.name || a.id).localeCompare(String(b.name || b.id));
    });

  openDialogModal({
    eyebrow: `${mode === "print" ? "Print skill sheet" : "Sign off"} \u00b7 ${person.name}`,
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
                  if (mode === "print") {
                    printProficiencyScale(skill, dom, person.name);
                    return;
                  }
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

function openArchivedPeopleModal(archivedUsers, onRestored) {
  openDialogModal({
    eyebrow: "Archived people",
    title: `Archived (${archivedUsers.length})`,
    renderBody: (body, close) => {
      const list = el("div", { class: "slot-body", style: { padding: "0" } });
      archivedUsers.forEach((person) => {
        const isOrgAdmin = person.role === "admin";
        list.appendChild(
          el(
            "div",
            {
              class: "metro-list-item",
              style: {
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "12px",
                flexWrap: "wrap",
              },
            },
            [
              el("div", {}, [
                el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                  el("strong", { text: person.name }),
                  isOrgAdmin ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
                ]),
                el("div", {
                  class: "muted-copy",
                  text: `Archived ${String(person.archived_at || "").slice(0, 10)}`,
                }),
              ]),
              iconBtn({
                icon: "restore",
                label: `Restore ${person.name}`,
                onClick: async (evt) => {
                  const btn = evt.currentTarget;
                  if (btn.disabled) return;
                  btn.disabled = true;
                  try {
                    await restorePerson(person, async () => {
                      close();
                      if (typeof onRestored === "function") await onRestored();
                    });
                  } catch (err) {
                    btn.disabled = false;
                    showToast((err && err.message) || `Could not restore ${person.name}.`, "error");
                  }
                },
              }),
            ]
          )
        );
      });
      body.appendChild(list);
    },
  });
}

export async function renderGuideOverviewTab(container, { switchTab, onRefreshHub } = {}) {
  const reqId = ++overviewLoadSeq;
  const allUsers = appState.adminUsers || [];
  const archivedUsers = allUsers
    .filter((u) => Boolean(u.archived_at))
    .sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
  const users = allUsers
    .filter((u) => !u.archived_at)
    .sort((a, b) => {
      return String(a.name || "").localeCompare(String(b.name || ""));
    });

  const reloadHub = async () => {
    if (typeof onRefreshHub === "function") {
      await onRefreshHub();
    } else {
      await renderGuideOverviewTab(container, { switchTab, onRefreshHub });
    }
  };

  clear(container);

  if (users.length === 0) {
    container.appendChild(
      el("div", { class: "metro-slot" }, [
        el("div", { class: "slot-header" }, [
          el("div", { class: "slot-title-group" }, [
            el("span", { class: "eyebrow", text: "Team" }),
            el("h3", { class: "slot-title", text: "No people added yet" }),
          ]),
        ]),
        el("div", { class: "slot-body" }, [
          el("p", {
            class: "muted-copy",
            text: "Add your first team member to track skills, sign off progress, and review knowledge checks here.",
          }),
          el("div", { class: "card-actions-row" }, [
            el("button", {
              type: "button",
              class: "metro-btn accent",
              text: "+ Add person",
              onClick: () => openPersonDialog(null, reloadHub),
            }),
          ]),
        ]),
      ])
    );
    return;
  }

  container.appendChild(
    el("p", { class: "muted-copy", text: "Loading team\u2026" })
  );

  const [placementsRes, ...memberResults] = await Promise.all([
    apiFetch("/api/admin/placements").catch(() => ({ submissions: [], _failed: true })),
    ...users.map((person) =>
      apiFetch(`/api/state?learner_id=${encodeURIComponent(person.id)}`)
        .then((data) => ({ person, data, error: null }))
        .catch((error) => ({ person, data: null, error }))
    ),
  ]);

  if (reqId !== overviewLoadSeq) return;
  clear(container);

  const submissions = placementsRes.submissions || placementsRes.placements || [];
  const pendingByUserId = new Map();
  submissions.forEach((sub) => {
    const uid = Number(sub.learner_id);
    if (!pendingByUserId.has(uid)) pendingByUserId.set(uid, []);
    pendingByUserId.get(uid).push(sub);
  });

  // Top-left "+ Add person" (+ quiet "Archived (N)" button when archived people exist)
  container.appendChild(
    el(
      "div",
      {
        style: {
          display: "flex",
          justifyContent: "flex-start",
          alignItems: "center",
          gap: "10px",
          flexWrap: "wrap",
        },
      },
      [
        el("button", {
          type: "button",
          class: "metro-btn accent sm",
          text: "+ Add person",
          onClick: () => openPersonDialog(null, reloadHub),
        }),
        archivedUsers.length > 0
          ? el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: `Archived (${archivedUsers.length})`,
              onClick: () => openArchivedPeopleModal(archivedUsers, reloadHub),
            })
          : null,
      ]
    )
  );

  const grid = el("div", { class: "cards-grid" });

  memberResults.forEach(({ person, data, error }) => {
    const isOrgAdmin = person.role === "admin";
    const isSelf = appState.user && Number(person.id) === Number(appState.user.id);
    const personSubs = pendingByUserId.get(Number(person.id)) || [];
    const pendingCount = personSubs.length;

    // Band 1: Full-width identity header (name + Org Admin / You chips; no levels, ranks or counts)
    const identityBand = el("div", { class: "person-card-identity" }, [
      el("div", { class: "person-card-name-row" }, [
        el("h3", { class: "slot-title", text: person.name }),
        el("div", { class: "chip-list", style: { alignItems: "center" } }, [
          isOrgAdmin ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
          isSelf ? el("span", { class: "badge info", text: "You" }) : null,
        ]),
      ]),
    ]);

    // Band 2: Uniform iconic action row (Home, Skill Tree, Sign off, Print, then Edit / Archive)
    const actionRow = el("div", { class: "pack-actions-bar person-card-actions" }, [
      iconBtn({
        icon: "home",
        label: `Open ${person.name}'s Home`,
        onClick: () => appHooks.navigateTo("home", { learnerId: person.id }),
      }),
      iconBtn({
        icon: "globe",
        label: `Open ${person.name}'s skill tree`,
        onClick: () => appHooks.openTreeView(person.id),
      }),
      iconBtn({
        icon: "check",
        label: `Sign off a skill for ${person.name}`,
        disabled: !data,
        onClick: () => {
          if (data) openQuickSkillPicker(person, data, "signoff");
        },
      }),
      iconBtn({
        icon: "print",
        label: `Print a skill sheet for ${person.name}`,
        disabled: !data,
        onClick: () => {
          if (data) openQuickSkillPicker(person, data, "print");
        },
      }),
      iconBtn({
        icon: "pencil",
        label: `Edit ${person.name} / PIN`,
        onClick: () => openPersonDialog(person, reloadHub),
      }),
      !isSelf
        ? iconBtn({
            icon: "trash",
            label: `Archive ${person.name}`,
            danger: true,
            onClick: () => confirmDeletePerson(person, reloadHub),
          })
        : null,
    ]);

    // Band 3: Full-width pending knowledge-check banner (when applicable)
    const pendingRow =
      pendingCount > 0
        ? el("button", {
            type: "button",
            class: "metro-btn accent sm person-card-pending-btn",
            text: `${pendingCount} knowledge check${pendingCount === 1 ? "" : "s"} to confirm`,
            onClick: () =>
              openPlacementReviewModal(personSubs, {
                learnerName: person.name,
                onReviewed: () => renderGuideOverviewTab(container, { switchTab, onRefreshHub }),
              }),
          })
        : null;

    // Band 4: Body (Focused skills + recent badges)
    const bodyNodes = [];

    if (error || !data) {
      bodyNodes.push(
        el("p", {
          class: "form-error",
          text: (error && error.message) || `Could not load progress for ${person.name}.`,
        })
      );
    } else {
      const skills = Array.isArray(data.skills) ? data.skills : [];
      const skillById = new Map(skills.map((s) => [s.id, s]));

      let activeSkills = [];
      if (Array.isArray(data.active_skill_ids) && data.active_skill_ids.length > 0) {
        activeSkills = data.active_skill_ids
          .map((id) => skillById.get(id))
          .filter(Boolean);
      } else {
        activeSkills = skills.filter((s) => s.is_active);
      }

      const focusSection = el("div", { class: "field-group" }, [
        el("span", { class: "field-label", text: "Focused" }),
      ]);

      if (activeSkills.length === 0) {
        focusSection.appendChild(
          el("p", {
            class: "muted-copy",
            text: "No focus skills set.",
          })
        );
      } else {
        const activeList = el("div", { class: "slot-body" });
        activeSkills.forEach((skill) => {
          const isLocked = skill.status === "locked";
          activeList.appendChild(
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
                  el("strong", { text: skill.name }),
                  el("div", {
                    class: "muted-copy tabular",
                    text: `Current: ${formatLevel(skill.effective_level)}`,
                  }),
                ]),
                el("div", { class: "card-actions-row" }, [
                  el("button", {
                    type: "button",
                    class: "metro-btn subtle sm",
                    text: "View",
                    onClick: () => {
                      appState.inspectingLearnerId = person.id;
                      appState.learnerState = data;
                      openSkillModal(skill.id);
                    },
                  }),
                  el("button", {
                    type: "button",
                    class: "metro-btn accent sm",
                    disabled: isLocked,
                    text: "Sign off\u2026",
                    onClick: () => {
                      appState.inspectingLearnerId = person.id;
                      appState.learnerState = data;
                      openSignoffModal(skill.id);
                    },
                  }),
                ]),
              ]
            )
          );
        });
        focusSection.appendChild(activeList);
      }
      bodyNodes.push(focusSection);

      const allBadges = Array.isArray(data.badges) ? data.badges : [];
      const recentBadges = allBadges.slice(0, 6);
      if (recentBadges.length > 0) {
        const badgeStrip = el("div", {
          class: "chip-list",
          role: "list",
          "aria-label": `${person.name}'s recent badges`,
          style: { alignItems: "center", gap: "8px" },
        });
        recentBadges.forEach((b) => {
          const title = formatBadgeTitle(b);
          const badgeBtn = el(
            "button",
            {
              type: "button",
              class: `home-badge-btn home-badge-btn--${b.kind === "domain" ? "domain" : "skill"}`,
              role: "listitem",
              title,
              "aria-label": title,
              onClick: () => {
                if (b.kind !== "domain") {
                  appState.inspectingLearnerId = person.id;
                  appState.learnerState = data;
                  openSkillModal(b.id);
                } else {
                  appHooks.openTreeView(person.id);
                }
              },
            },
            [createBadgeSvg(b, { size: b.kind === "domain" ? 36 : 34 })]
          );
          badgeStrip.appendChild(badgeBtn);
        });
        bodyNodes.push(
          el("div", { class: "field-group" }, [
            el("span", { class: "field-label", text: "Recent badges" }),
            badgeStrip,
          ])
        );
      }
    }

    grid.appendChild(
      el("article", { class: "metro-slot" }, [
        el("div", { class: "slot-header person-card-header" }, [
          identityBand,
          actionRow,
          pendingRow,
        ]),
        el("div", { class: "slot-body" }, bodyNodes),
      ])
    );
  });

  container.appendChild(grid);
}
