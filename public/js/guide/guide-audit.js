/**
 * WorkCurriculum — Team: Direct-Manipulation Sign-Off Ledger & Inline Rollback
 */

import { apiFetch } from "../api.js?v=47";
import { formatAuthorityLabel, formatDate, formatLevel } from "../constants.js?v=47";
import { appState, userDisplayName } from "../state.js?v=47";
import { clear, confirmActionDialog, el, showToast } from "../ui-kit.js?v=47";

let auditLoadSeq = 0;

const SVG_NS = "http://www.w3.org/2000/svg";

function auditIcon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const add = (tag, attrs) => {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.appendChild(n);
  };
  if (name === "filter") {
    add("path", { d: "M3 5h18l-7 8v6l-4-2v-4L3 5Z" });
  } else if (name === "restore") {
    add("path", { d: "M21 12a9 9 0 1 1-3-6.7L21 8" });
    add("path", { d: "M21 3v5h-5" });
  }
  return svg;
}

function iconBtn({ icon, label, onClick }) {
  const btn = el("button", {
    type: "button",
    class: "icon-action-btn",
    title: label,
    "aria-label": label,
    onClick,
  });
  btn.appendChild(auditIcon(icon));
  return btn;
}

// Persistent lightweight UI state for the ledger view
const ledgerUi = {
  filterOpen: false,
  approverIds: [], // up to 2 approver user IDs (strings)
  learnerId: "",
  dateFrom: "", // YYYY-MM-DD
  dateTo: "",   // YYYY-MM-DD
  includeRevoked: true,
  selectedIds: new Set(),
};

function matchesDateRange(isoTs, dateFrom, dateTo) {
  if (!dateFrom && !dateTo) return true;
  if (!isoTs) return false;
  const d = new Date(isoTs);
  if (Number.isNaN(d.getTime())) return false;
  if (dateFrom) {
    const start = new Date(`${dateFrom}T00:00:00`);
    if (!Number.isNaN(start.getTime()) && d < start) return false;
  }
  if (dateTo) {
    const end = new Date(`${dateTo}T23:59:59.999`);
    if (!Number.isNaN(end.getTime()) && d > end) return false;
  }
  return true;
}

function buildApproverMultiSelect(users, onChange) {
  const wrap = el("div", { class: "approver-multiselect" });
  let menuOpen = false;

  const userById = new Map(users.map((u) => [String(u.id), u]));

  const summaryText = () => {
    if (ledgerUi.approverIds.length === 0) return "All Approvers";
    const names = ledgerUi.approverIds
      .map((id) => (userById.get(String(id)) ? userDisplayName(userById.get(String(id))) : id));
    return names.join(" + ");
  };

  const triggerBtn = el("button", {
    type: "button",
    class: `metro-select approver-ms-trigger${ledgerUi.approverIds.length > 0 ? " has-value" : ""}`,
    "aria-haspopup": "listbox",
    "aria-expanded": "false",
    text: summaryText(),
  });

  const menu = el("div", { class: "approver-ms-menu", role: "listbox", hidden: true });

  const renderMenu = () => {
    clear(menu);
    const count = ledgerUi.approverIds.length;
    menu.appendChild(
      el("div", { class: "approver-ms-hint" }, [
        el("span", { text: "Select up to 2 approvers" }),
        count > 0
          ? el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              style: { minHeight: "44px", padding: "4px 12px", fontSize: "12px" },
              text: "Clear",
              onClick: (e) => {
                e.stopPropagation();
                ledgerUi.approverIds = [];
                triggerBtn.textContent = summaryText();
                triggerBtn.classList.toggle("has-value", false);
                closeMenu();
                onChange();
              },
            })
          : null,
      ])
    );

    users.forEach((u) => {
      const uid = String(u.id);
      const checked = ledgerUi.approverIds.includes(uid);
      const atMax = !checked && count >= 2;
      const cb = el("input", {
        type: "checkbox",
        checked,
        disabled: atMax,
        onChange: () => {
          if (cb.checked) {
            if (ledgerUi.approverIds.length < 2 && !ledgerUi.approverIds.includes(uid)) {
              ledgerUi.approverIds = [...ledgerUi.approverIds, uid];
            }
          } else {
            ledgerUi.approverIds = ledgerUi.approverIds.filter((x) => x !== uid);
          }
          triggerBtn.textContent = summaryText();
          triggerBtn.classList.toggle("has-value", ledgerUi.approverIds.length > 0);
          closeMenu();
          onChange();
        },
      });
      menu.appendChild(
        el(
          "label",
          { class: `approver-ms-option${atMax ? " is-disabled" : ""}` },
          [
            cb,
            el("span", { text: userDisplayName(u) }),
            u.is_super_admin
              ? el("span", {
                  class: "muted-copy",
                  style: { marginLeft: "auto", fontSize: "12px" },
                  text: "Org Admin",
                })
              : null,
          ]
        )
      );
    });
  };

  const closeMenu = () => {
    menuOpen = false;
    menu.hidden = true;
    triggerBtn.setAttribute("aria-expanded", "false");
    document.removeEventListener("click", handleDocClick);
    document.removeEventListener("keydown", handleDocKeyDown);
  };

  const handleDocClick = (e) => {
    if (!wrap.isConnected || !wrap.contains(e.target)) closeMenu();
  };

  const handleDocKeyDown = (e) => {
    if (!wrap.isConnected) {
      closeMenu();
      return;
    }
    if (e.key === "Escape") {
      closeMenu();
      triggerBtn.focus();
    }
  };

  triggerBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (menuOpen) {
      closeMenu();
    } else {
      menuOpen = true;
      renderMenu();
      menu.hidden = false;
      triggerBtn.setAttribute("aria-expanded", "true");
      document.addEventListener("click", handleDocClick);
      document.addEventListener("keydown", handleDocKeyDown);
    }
  });

  wrap.appendChild(triggerBtn);
  wrap.appendChild(menu);
  return wrap;
}

export async function renderGuideAuditTab(container) {
  const reqId = ++auditLoadSeq;
  const users = appState.adminUsers || [];

  const [auditData, currData] = await Promise.all([
    apiFetch("/api/admin/audit?include_revoked=1"),
    appState.curriculumData
      ? Promise.resolve(appState.curriculumData)
      : apiFetch("/api/admin/curriculum").catch(() => null),
  ]);
  if (reqId !== auditLoadSeq) return;
  if (currData && !appState.curriculumData) {
    appState.curriculumData = currData;
  }

  const skillNameById = new Map(
    Object.values((appState.curriculumData && appState.curriculumData.skills) || {}).map((s) => [
      s.id,
      s.name || s.id,
    ])
  );

  const allEntries = (auditData.endorsements || []).map((row) => ({
    ...row,
    skill_name: row.skill_name || skillNameById.get(row.skill_id) || row.skill_id,
  }));
  const batches = auditData.revocation_batches || [];

  const reload = () => renderGuideAuditTab(container);

  const undoBatch = (batchId) => {
    confirmActionDialog({
      eyebrow: "Undo Rollback",
      title: `Restore batch #${batchId}?`,
      message: "All sign-offs revoked in this batch will become active again.",
      confirmLabel: "Restore Sign-Offs",
      onConfirm: async () => {
        try {
          await apiFetch(`/api/admin/rollbacks/${batchId}/undo`, { method: "POST" });
          showToast(`Restored rollback batch #${batchId}.`);
          await reload();
        } catch (err) {
          showToast(err.message || "Could not undo rollback.", "error");
        }
      },
    });
  };

  const draw = () => {
    clear(container);

    const filtered = allEntries.filter((row) => {
      if (!ledgerUi.includeRevoked && row.revoked_by_batch_id) return false;
      if (
        ledgerUi.approverIds.length > 0 &&
        !ledgerUi.approverIds.includes(String(row.approver_id))
      ) {
        return false;
      }
      if (ledgerUi.learnerId && String(row.learner_id) !== String(ledgerUi.learnerId)) {
        return false;
      }
      if (!matchesDateRange(row.created_at, ledgerUi.dateFrom, ledgerUi.dateTo)) {
        return false;
      }
      return true;
    });

    const visibleEntries = filtered.slice(0, 150);
    const selectableRows = visibleEntries.filter((r) => !r.revoked_by_batch_id);
    const selectableIdSet = new Set(selectableRows.map((r) => r.id));

    // Prune any checked IDs no longer in the visible selectable set
    for (const id of Array.from(ledgerUi.selectedIds)) {
      if (!selectableIdSet.has(id)) ledgerUi.selectedIds.delete(id);
    }

    const selectedRows = selectableRows.filter((r) => ledgerUi.selectedIds.has(r.id));
    const selectedCount = selectedRows.length;
    const allSelected = selectableRows.length > 0 && selectedCount === selectableRows.length;

    const filterBtn = el(
      "button",
      {
        type: "button",
        class: `metro-btn sm${ledgerUi.filterOpen ? " active" : " subtle"}`,
        "aria-expanded": String(ledgerUi.filterOpen),
        style: { display: "inline-flex", alignItems: "center", gap: "6px" },
        onClick: () => {
          ledgerUi.filterOpen = !ledgerUi.filterOpen;
          if (!ledgerUi.filterOpen) {
            ledgerUi.selectedIds.clear();
          }
          draw();
        },
      },
      [auditIcon("filter"), el("span", { text: "Filter" })]
    );
    const btnSvg = filterBtn.querySelector("svg");
    if (btnSvg) {
      btnSvg.style.width = "16px";
      btnSvg.style.height = "16px";
      btnSvg.style.fill = "none";
      btnSvg.style.stroke = "currentColor";
      btnSvg.style.strokeWidth = "1.8";
    }

    // Expandable Filter & Rollback Tray
    let filterTray = null;
    if (ledgerUi.filterOpen) {
      const learnerSelect = el(
        "select",
        {
          class: "metro-select audit-filter-select",
          "aria-label": "Filter by person",
          onChange: (e) => {
            ledgerUi.learnerId = e.target.value;
            draw();
          },
        },
        [
          el("option", { value: "", text: "All people" }),
          ...users.map((u) => {
            const opt = el("option", { value: u.id, text: userDisplayName(u) });
            if (String(u.id) === String(ledgerUi.learnerId)) opt.selected = true;
            return opt;
          }),
        ]
      );

      const fromInput = el("input", {
        type: "date",
        class: "metro-input audit-date-input",
        value: ledgerUi.dateFrom,
        "aria-label": "From date",
        title: "From date",
        onChange: (e) => {
          ledgerUi.dateFrom = e.target.value;
          draw();
        },
      });

      const toInput = el("input", {
        type: "date",
        class: "metro-input audit-date-input",
        value: ledgerUi.dateTo,
        "aria-label": "To date",
        title: "To date",
        onChange: (e) => {
          ledgerUi.dateTo = e.target.value;
          draw();
        },
      });

      const revokedToggle = el(
        "label",
        { class: "audit-switch-wrap" },
        [
          el("span", { class: "audit-switch-label", text: "Show revoked" }),
          el(
            "button",
            {
              type: "button",
              role: "switch",
              "aria-checked": ledgerUi.includeRevoked ? "true" : "false",
              "aria-label": "Show revoked sign-offs",
              class: `metro-switch${ledgerUi.includeRevoked ? " is-on" : ""}`,
              onClick: () => {
                ledgerUi.includeRevoked = !ledgerUi.includeRevoked;
                draw();
              },
            },
            [el("span", { class: "metro-switch-thumb" })]
          ),
        ]
      );

      const rollbackBtn = el("button", {
        type: "button",
        class: "metro-btn danger sm",
        disabled: selectedCount === 0,
        text: selectedCount > 0 ? `Rollback (${selectedCount})` : "Rollback",
        onClick: async () => {
          if (selectedCount === 0 || rollbackBtn.disabled) return;
          const ids = selectedRows.map((r) => r.id);
          const uniqueLearners = new Set(selectedRows.map((r) => r.learner_id));
          const lCount = uniqueLearners.size;
          let previewSummary = `Roll back ${selectedCount} sign-off${selectedCount === 1 ? "" : "s"} affecting ${lCount} ${lCount === 1 ? "person" : "people"}? You can undo this later from Rollbacks.`;
          rollbackBtn.disabled = true;
          rollbackBtn.textContent = "Previewing…";
          try {
            const preview = await apiFetch("/api/admin/rollbacks/preview", {
              method: "POST",
              body: { endorsement_ids: ids },
            });
            if (preview && typeof preview === "object") {
              const affectedPeople = Number(preview.affected_learners_count ?? lCount);
              const affectedEndorsements = Number(preview.affected_endorsements_count ?? selectedCount);
              const suspendedCount = Number(preview.newly_suspended_count ?? 0);
              const dropsCount = Number(preview.skill_drops_count ?? 0);
              const bits = [
                `${affectedEndorsements} sign-off${affectedEndorsements === 1 ? "" : "s"}`,
                `${affectedPeople} ${affectedPeople === 1 ? "person" : "people"}`,
              ];
              if (dropsCount > 0) bits.push(`${dropsCount} skill level drop${dropsCount === 1 ? "" : "s"}`);
              if (suspendedCount > 0) {
                bits.push(`${suspendedCount} downstream skill${suspendedCount === 1 ? "" : "s"} paused (locked_suspended)`);
              }
              previewSummary = `Impact preview: ${bits.join(" · ")}. Earned history is preserved and can be undone later from Rollbacks.`;
            }
          } catch {
            // Fall back to local count summary if preview fails
          } finally {
            rollbackBtn.disabled = false;
            rollbackBtn.textContent = `Rollback (${selectedCount})`;
          }
          confirmActionDialog({
            eyebrow: "Confirm Rollback",
            title: "Rollback selected sign-offs?",
            message: previewSummary,
            confirmLabel: `Rollback ${selectedCount}`,
            danger: true,
            onConfirm: async () => {
              const res = await apiFetch("/api/admin/rollbacks", {
                method: "POST",
                body: { endorsement_ids: ids },
              });
              ledgerUi.selectedIds.clear();
              showToast(`Rolled back ${res.revoked_count || ids.length} sign-off${ids.length === 1 ? "" : "s"}.`);
              await reload();
            },
          });
        },
      });

      filterTray = el("div", { class: "audit-filter-tray" }, [
        buildApproverMultiSelect(users, draw),
        learnerSelect,
        el("div", { class: "audit-date-range" }, [
          fromInput,
          el("span", { class: "muted-copy", text: "–" }),
          toInput,
        ]),
        revokedToggle,
        el("div", { style: { marginLeft: "auto" } }, [rollbackBtn]),
      ]);
    }

    // Ledger Table
    const selectAllCb = el("input", {
      type: "checkbox",
      checked: allSelected,
      disabled: selectableRows.length === 0,
      "aria-label": "Select all visible active sign-offs",
      title: "Select all",
      onChange: () => {
        if (selectAllCb.checked) {
          selectableRows.forEach((r) => ledgerUi.selectedIds.add(r.id));
        } else {
          ledgerUi.selectedIds.clear();
        }
        draw();
      },
    });

    const headerCells = [
      ledgerUi.filterOpen ? el("th", { class: "audit-check-col" }, [selectAllCb]) : null,
      el("th", { text: "When" }),
      el("th", { text: "Person" }),
      el("th", { text: "Skill" }),
      el("th", { text: "Level" }),
      el("th", { text: "Approver" }),
      el("th", { style: { textAlign: "right" }, text: "Status" }),
    ].filter(Boolean);

    const tableRows = visibleEntries.map((row) => {
      const isRevoked = Boolean(row.revoked_by_batch_id);
      const isChecked = !isRevoked && ledgerUi.selectedIds.has(row.id);

      const rowCheckCell = ledgerUi.filterOpen
        ? el("td", { class: "audit-check-col" }, [
            isRevoked
              ? null
              : el("input", {
                  type: "checkbox",
                  checked: isChecked,
                  "aria-label": `Select sign-off for ${row.learner_name || row.learner_id} on ${row.skill_name}`,
                  onChange: (e) => {
                    if (e.target.checked) ledgerUi.selectedIds.add(row.id);
                    else ledgerUi.selectedIds.delete(row.id);
                    draw();
                  },
                }),
          ])
        : null;

      return el("tr", { class: isRevoked ? "audit-row-revoked" : "" }, [
        rowCheckCell,
        el("td", { class: "tabular muted-copy", text: formatDate(row.created_at) }),
        el("td", { text: row.learner_name || row.learner_id }),
        el("td", { text: row.skill_name || row.skill_id }),
        el("td", { class: "tabular" }, [
          el("span", {
            class: `badge${isRevoked ? " subtle" : " accent"}`,
            text: formatLevel(row.level),
          }),
        ]),
        el("td", {}, [
          el("span", { text: row.approver_name || "Former member" }),
          el("span", {
            class: "muted-copy",
            style: { marginLeft: "6px", fontSize: "12px" },
            text: formatAuthorityLabel(row.approver_authority || (row.approver_was_admin ? "line" : "peer")),
          }),
        ]),
        el("td", { style: { textAlign: "right", whiteSpace: "nowrap" } }, [
          isRevoked
            ? el("div", { class: "pack-actions-bar", style: { justifyContent: "flex-end" } }, [
                el("span", { class: "badge danger", text: `Revoked #${row.revoked_by_batch_id}` }),
                iconBtn({
                  icon: "restore",
                  label: `Restore rollback batch #${row.revoked_by_batch_id}`,
                  onClick: () => undoBatch(row.revoked_by_batch_id),
                }),
              ])
            : el("span", { class: "badge success", text: "Active" }),
        ]),
      ].filter(Boolean));
    });

    container.appendChild(
      el("div", { class: "metro-slot" }, [
        el("div", { class: "slot-header" }, [
          el("div", { class: "slot-title-group" }, [
            el("span", { class: "eyebrow", text: "Append-Only History" }),
            el("h3", { class: "slot-title", text: `Sign-Off Ledger (${filtered.length})` }),
          ]),
          filterBtn,
        ]),
        filterTray,
        filtered.length === 0
          ? el("div", { class: "slot-body" }, [
              el("p", {
                class: "muted-copy",
                text: "No sign-offs match the current filter.",
              }),
            ])
          : el("div", { class: "data-table-wrap" }, [
              el("table", { class: "data-table" }, [
                el("thead", {}, [el("tr", {}, headerCells)]),
                el("tbody", {}, tableRows),
              ]),
              filtered.length > 150
                ? el("p", {
                    class: "muted-copy",
                    style: { marginTop: "10px", padding: "0 16px 12px" },
                    text: `Showing most recent 150 of ${filtered.length} entries — narrow with Filter.`,
                  })
                : null,
            ]),
      ])
    );

    // Rollback History (hidden when empty)
    if (batches.length > 0) {
      container.appendChild(
        el("div", { class: "metro-slot" }, [
          el("div", { class: "slot-header" }, [
            el("div", { class: "slot-title-group" }, [
              el("span", { class: "eyebrow", text: "Reversible History" }),
              el("h3", { class: "slot-title", text: `Rollbacks (${batches.length})` }),
            ]),
          ]),
          el(
            "div",
            { class: "slot-body" },
            batches.map((b) =>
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
                      el("strong", {
                        text: `#${b.id} · ${b.target_approver_a_name || b.target_approver_a}${b.target_approver_b ? ` + ${b.target_approver_b_name || b.target_approver_b}` : ""}`,
                      }),
                      b.undone_at
                        ? el("span", { class: "badge subtle", text: "Restored" })
                        : el("span", { class: "badge danger", text: `${b.affected_count || 0} revoked` }),
                    ]),
                    el("div", {
                      class: "muted-copy",
                      text: `${formatDate(b.created_at)}${b.reason ? ` · "${b.reason}"` : ""}`,
                    }),
                  ]),
                  b.undone_at
                    ? null
                    : iconBtn({
                        icon: "restore",
                        label: `Undo rollback #${b.id}`,
                        onClick: () => undoBatch(b.id),
                      }),
                ]
              )
            )
          ),
        ])
      );
    }
    // Collapsible Security Events Log Viewer (GET /api/admin/security-events)
    const secBody = el("div", { class: "slot-body" }, [
      el("p", { class: "muted-copy", text: "Expand to load recent security events." }),
    ]);
    let secLoaded = false;

    async function loadSecurityEvents() {
      clear(secBody);
      secBody.appendChild(el("p", { class: "muted-copy", text: "Loading security events…" }));
      try {
        const res = await apiFetch("/api/admin/security-events");
        const events = Array.isArray(res.events) ? res.events : [];
        clear(secBody);
        if (events.length === 0) {
          secBody.appendChild(el("p", { class: "muted-copy", text: "No security events recorded yet." }));
          return;
        }
        secBody.appendChild(
          el("div", { class: "data-table-wrap" }, [
            el("table", { class: "data-table" }, [
              el("thead", {}, [
                el("tr", {}, [
                  el("th", { text: "When" }),
                  el("th", { text: "Event" }),
                  el("th", { text: "Actor" }),
                  el("th", { text: "Subject" }),
                  el("th", { text: "Details" }),
                ]),
              ]),
              el(
                "tbody",
                {},
                events.slice(0, 100).map((ev) => {
                  const metaObj = ev.meta && typeof ev.meta === "object" ? ev.meta : null;
                  const metaText =
                    metaObj && Object.keys(metaObj).length > 0
                      ? Object.entries(metaObj)
                          .map(([k, v]) => `${k}=${v}`)
                          .join(" · ")
                      : "—";
                  return el("tr", {}, [
                    el("td", { class: "tabular muted-copy", text: formatDate(ev.at) }),
                    el("td", {}, [el("span", { class: "badge subtle", text: ev.event || "—" })]),
                    el("td", { text: ev.actor_name || (ev.actor_id != null ? `#${ev.actor_id}` : "System") }),
                    el("td", { text: ev.subject_name || (ev.subject_id != null ? `#${ev.subject_id}` : "—") }),
                    el("td", { class: "muted-copy tabular", style: { fontSize: "12.5px" }, text: metaText }),
                  ]);
                })
              ),
            ]),
          ])
        );
      } catch (err) {
        clear(secBody);
        secBody.appendChild(
          el("p", { class: "form-error", text: err.message || "Could not load security events." })
        );
      }
    }

    const secDetails = el("details", { class: "metro-slot security-events-details" }, [
      el("summary", { class: "slot-header security-events-summary" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: "PII-Free Audit Log" }),
          el("h3", { class: "slot-title", text: "Security events" }),
        ]),
        el("button", {
          type: "button",
          class: "metro-btn subtle sm",
          text: "Refresh",
          onClick: (evt) => {
            evt.preventDefault();
            evt.stopPropagation();
            secDetails.open = true;
            secLoaded = true;
            loadSecurityEvents();
          },
        }),
      ]),
      secBody,
    ]);
    secDetails.addEventListener("toggle", () => {
      if (secDetails.open && !secLoaded) {
        secLoaded = true;
        loadSecurityEvents();
      }
    });
    container.appendChild(secDetails);
  };

  draw();
}
