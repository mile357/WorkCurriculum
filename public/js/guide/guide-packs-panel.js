/**
 * WorkCurriculum — Team: Unified Installed Packs, Inline Domain/Skill Editor & GitHub Sync
 */

import {
  apiFetch,
  createCurriculumAssignment,
  fetchCurriculumAssignments,
  importCurriculumBundle,
  revokeCurriculumAssignment,
  searchPeople,
} from "../api.js?v=47";
import { EXPERIENCE_LEVEL_LABELS, formatDate } from "../constants.js?v=47";
import { appState, isSuperAdmin } from "../state.js?v=47";
import {
  buildPrivateTrackChip,
  clear,
  confirmActionDialog,
  el,
  openDialogModal,
  showToast,
} from "../ui-kit.js?v=47";

const SVG_NS = "http://www.w3.org/2000/svg";

// Persist accordion expansion across saves/refreshes during the session
const expandedPacks = new Set();
const expandedDomains = new Set();
const editingDomains = new Set();
const expandedSkills = new Set();

function svgIcon(name) {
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
  } else if (name === "trash") {
    add("path", { d: "M3 6h18" });
    add("path", { d: "M8 6V4h8v2" });
    add("path", { d: "M19 6l-1 14H6L5 6" });
    add("path", { d: "M10 11v6" });
    add("path", { d: "M14 11v6" });
  } else if (name === "refresh") {
    add("path", { d: "M21 12a9 9 0 1 1-2.64-6.36" });
    add("path", { d: "M21 3v6h-6" });
  } else if (name === "restore") {
    add("path", { d: "M3 12a9 9 0 1 0 3-6.7L3 8" });
    add("path", { d: "M3 3v5h5" });
  } else if (name === "chevronDown") {
    add("path", { d: "m6 9 6 6 6-6" });
  } else if (name === "chevronRight") {
    add("path", { d: "m9 6 6 6-6 6" });
  }
  return svg;
}

function iconBtn({ icon, label, active = false, danger = false, expanded = null, onClick }) {
  const attrs = {
    type: "button",
    class: `icon-action-btn${active ? " active" : ""}${danger ? " danger" : ""}`,
    title: label,
    "aria-label": label,
    onClick,
  };
  if (expanded !== null) {
    attrs["aria-expanded"] = String(Boolean(expanded));
  }
  const btn = el("button", attrs);
  btn.appendChild(svgIcon(icon));
  return btn;
}

function toggleSwitch({ checked, label, onToggle }) {
  return el(
    "button",
    {
      type: "button",
      role: "switch",
      "aria-checked": checked ? "true" : "false",
      "aria-label": label,
      title: label,
      class: `metro-switch${checked ? " is-on" : ""}`,
      onClick: onToggle,
    },
    [el("span", { class: "metro-switch-thumb" })]
  );
}

function openInstallFromGitHubDialog(onInstalled) {
  const repoInput = el("input", {
    type: "text",
    class: "metro-input",
    placeholder: "https://github.com/owner/repo",
  });
  const branchInput = el("input", {
    type: "text",
    class: "metro-input",
    value: "main",
    placeholder: "main",
  });
  const subpathInput = el("input", {
    type: "text",
    class: "metro-input",
    placeholder: "Optional (auto-detects pack.json or packs/*)",
  });
  const previewBox = el("div", { class: "slot-body", style: { padding: "12px 0 0" } });

  openDialogModal({
    eyebrow: "Public GitHub Repository",
    title: "Install Curriculum Pack",
    renderBody: (body, close) => {
      let inspectSession = null;
      const selectedPackIds = new Set();

      const renderPreview = () => {
        clear(previewBox);
        if (!inspectSession) return;
        const packs = inspectSession.packs || [];
        if (packs.length === 0) {
          previewBox.appendChild(
            el("p", { class: "muted-copy", text: "No valid packs found in that repository." })
          );
          return;
        }

        previewBox.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", {
              text: `Found ${packs.length} pack${packs.length === 1 ? "" : "s"} in ${inspectSession.repo_url} (${inspectSession.branch})`,
            }),
          ])
        );

        const list = el("div", { class: "metro-list" });
        for (const p of packs) {
          const isValid = p.valid !== false;
          const cb = el("input", {
            type: "checkbox",
            disabled: !isValid,
            onChange: () => {
              if (cb.checked) selectedPackIds.add(p.pack_id);
              else selectedPackIds.delete(p.pack_id);
            },
          });
          if (selectedPackIds.has(p.pack_id) && isValid) {
            cb.checked = true;
          }

          const metaBits = [
            `${p.domain_count || 0} domain${p.domain_count === 1 ? "" : "s"}`,
            `${p.skill_count || 0} skill${p.skill_count === 1 ? "" : "s"}`,
          ];
          if (p.author) metaBits.push(`by ${p.author}`);
          if (p.subpath) metaBits.push(p.subpath);

          const detailLines = [el("div", { class: "muted-copy", text: metaBits.join(" · ") })];
          if (p.description) {
            detailLines.push(el("div", { class: "muted-copy", text: p.description }));
          }
          if (Array.isArray(p.requires) && p.requires.length > 0) {
            detailLines.push(
              el("div", {
                class: "muted-copy",
                text: `Requires: ${p.requires.map((r) => r.id).join(", ")}`,
              })
            );
          }
          if (Array.isArray(p.resource_domains) && p.resource_domains.length > 0) {
            detailLines.push(
              el("div", {
                class: "muted-copy",
                text: `External study links: ${p.resource_domains.slice(0, 6).join(", ")}${
                  p.resource_domains.length > 6 ? ` (+${p.resource_domains.length - 6} more)` : ""
                }`,
              })
            );
          }
          if (!isValid && Array.isArray(p.validation_errors)) {
            detailLines.push(
              el("div", {
                class: "form-error",
                text: p.validation_errors.join(" "),
              })
            );
          }

          list.appendChild(
            el(
              "label",
              {
                class: "metro-list-item",
                style: {
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "12px",
                  cursor: isValid ? "pointer" : "default",
                },
              },
              [
                cb,
                el("div", { style: { flex: "1 1 auto" } }, [
                  el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                    el("strong", { text: `${p.name || p.pack_id} (${p.pack_id})` }),
                    p.already_installed
                      ? el("span", { class: "badge subtle", text: "Installed (Will Refresh)" })
                      : el("span", { class: "badge accent", text: "New Pack" }),
                  ]),
                  ...detailLines,
                ]),
              ]
            )
          );
        }
        previewBox.appendChild(list);

        previewBox.appendChild(
          el("div", { class: "card-actions-row", style: { marginTop: "12px" } }, [
            el("button", {
              type: "button",
              class: "metro-btn accent",
              text: "Install Selected Pack(s)",
              onClick: async (evt) => {
                const chosen = Array.from(selectedPackIds);
                if (chosen.length === 0) {
                  showToast("Select at least one pack to install.", "error");
                  return;
                }
                const btn = evt.currentTarget;
                btn.disabled = true;
                btn.textContent = "Installing…";
                try {
                  const res = await apiFetch("/api/admin/sync/install-packs", {
                    method: "POST",
                    body: {
                      session_token: inspectSession.session_token,
                      pack_ids: chosen,
                    },
                  });
                  const count = (res.installed_pack_ids || []).length;
                  showToast(`Installed ${count} pack${count === 1 ? "" : "s"}.`);
                  close();
                  if (typeof onInstalled === "function") await onInstalled();
                } catch (err) {
                  showToast(err.message || "Could not install pack.", "error");
                  btn.disabled = false;
                  btn.textContent = "Install Selected Pack(s)";
                }
              },
            }),
          ])
        );
      };

      body.appendChild(
        el("div", { class: "form-grid" }, [
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", text: "GitHub Repository URL" }),
            repoInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", text: "Branch" }),
            branchInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", text: "Subpath (Optional)" }),
            subpathInput,
          ]),
        ])
      );

      body.appendChild(
        el("div", { class: "card-actions-row" }, [
          el("button", {
            type: "button",
            class: "metro-btn accent",
            text: "Inspect Repository",
            onClick: async (evt) => {
              const repoUrl = repoInput.value.trim();
              if (!repoUrl) {
                showToast("Enter a public GitHub repository URL.", "error");
                return;
              }
              const btn = evt.currentTarget;
              btn.disabled = true;
              btn.textContent = "Inspecting…";
              try {
                inspectSession = await apiFetch("/api/admin/sync/inspect-repo", {
                  method: "POST",
                  body: {
                    repo_url: repoUrl,
                    branch: branchInput.value.trim() || "main",
                    subpath: subpathInput.value.trim(),
                  },
                });
                selectedPackIds.clear();
                for (const p of inspectSession.packs || []) {
                  if (p.valid !== false && !p.already_installed) {
                    selectedPackIds.add(p.pack_id);
                  }
                }
                if (selectedPackIds.size === 0 && (inspectSession.packs || []).length === 1) {
                  const only = inspectSession.packs[0];
                  if (only.valid !== false) selectedPackIds.add(only.pack_id);
                }
                renderPreview();
              } catch (err) {
                showToast(err.message || "Could not inspect GitHub repository.", "error");
              } finally {
                btn.disabled = false;
                btn.textContent = "Inspect Repository";
              }
            },
          }),
        ])
      );

      body.appendChild(previewBox);
    },
  });
}

function openPackUpdateModal(pack, report, onApplied) {
  const cleanCount = (report.clean_updates || []).length;
  const modConflicts = report.modified_conflicts || [];
  const disUpdates = report.disabled_updates || [];
  const newItems = report.new_items || [];
  const removed = report.removed_upstream || [];

  const totalChanges =
    cleanCount + modConflicts.length + disUpdates.length + newItems.length + removed.length;
  if (totalChanges === 0) {
    showToast(`"${pack.name || pack.id}" is already up to date.`);
    return;
  }

  const resolutions = {};
  modConflicts.forEach((c) => {
    const key = c.key || `${c.entity_type}:${c.entity_id}`;
    resolutions[key] = "keep_mine";
  });
  disUpdates.forEach((c) => {
    const key = c.key || `${c.entity_type}:${c.entity_id}`;
    resolutions[key] = "keep_disabled";
  });
  newItems.forEach((c) => {
    const key = c.key || `${c.entity_type}:${c.entity_id}`;
    resolutions[key] = "add";
  });
  removed.forEach((c) => {
    const key = c.key || `${c.entity_type}:${c.entity_id}`;
    resolutions[key] = "keep_mine";
  });

  openDialogModal({
    eyebrow: "GitHub Update Available",
    title: pack.name || pack.id,
    renderBody: (body, close) => {
      const renderContent = () => {
        clear(body);
        const parts = [];
        if (cleanCount) parts.push(`${cleanCount} update${cleanCount === 1 ? "" : "s"}`);
        if (newItems.length) parts.push(`${newItems.length} new`);
        if (modConflicts.length) parts.push(`${modConflicts.length} local edit conflict${modConflicts.length === 1 ? "" : "s"}`);
        if (disUpdates.length) parts.push(`${disUpdates.length} hidden item update${disUpdates.length === 1 ? "" : "s"}`);
        if (removed.length) parts.push(`${removed.length} removed upstream`);

        body.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", { text: `Found ${parts.join(", ")}.` }),
          ])
        );

        const makeChoiceRow = (key, label, choices) => {
          const btnRow = el("div", { class: "card-actions-row" });
          choices.forEach(([val, text]) => {
            btnRow.appendChild(
              el("button", {
                type: "button",
                class: `metro-btn sm${resolutions[key] === val ? " active" : " subtle"}`,
                text,
                onClick: () => {
                  resolutions[key] = val;
                  renderContent();
                },
              })
            );
          });
          return el("div", { class: "metro-list-item" }, [
            el("strong", { text: label }),
            btnRow,
          ]);
        };

        modConflicts.forEach((c) => {
          const key = c.key || `${c.entity_type}:${c.entity_id}`;
          body.appendChild(
            makeChoiceRow(key, `Edited Locally: ${c.name || key}`, [
              ["keep_mine", "Keep My Edit"],
              ["take_upstream", "Use Upstream"],
            ])
          );
        });
        disUpdates.forEach((c) => {
          const key = c.key || `${c.entity_type}:${c.entity_id}`;
          body.appendChild(
            makeChoiceRow(key, `Hidden Item Updated: ${c.name || key}`, [
              ["keep_disabled", "Keep Hidden"],
              ["enable_update", "Restore & Update"],
            ])
          );
        });
        newItems.forEach((c) => {
          const key = c.key || `${c.entity_type}:${c.entity_id}`;
          body.appendChild(
            makeChoiceRow(key, `New Upstream Item: ${c.name || key}`, [
              ["add", "Add"],
              ["skip", "Skip"],
            ])
          );
        });
        removed.forEach((c) => {
          const key = c.key || `${c.entity_type}:${c.entity_id}`;
          body.appendChild(
            makeChoiceRow(key, `Removed Upstream: ${c.name || key}`, [
              ["keep_mine", "Keep Local"],
              ["take_upstream", "Remove"],
            ])
          );
        });

        body.appendChild(
          el("div", { class: "card-actions-row", style: { marginTop: "8px" } }, [
            el("button", {
              type: "button",
              class: "metro-btn accent",
              text: "Apply Updates",
              onClick: async (evt) => {
                const btn = evt.currentTarget;
                btn.disabled = true;
                btn.textContent = "Applying…";
                try {
                  await apiFetch("/api/admin/sync/apply", {
                    method: "POST",
                    body: {
                      sync_token: report.sync_token,
                      resolutions,
                    },
                  });
                  showToast(`Updated "${pack.name || pack.id}".`);
                  close();
                  if (typeof onApplied === "function") await onApplied();
                } catch (err) {
                  showToast(err.message || "Could not apply update.", "error");
                  btn.disabled = false;
                  btn.textContent = "Apply Updates";
                }
              },
            }),
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "Cancel",
              onClick: close,
            }),
          ])
        );
      };
      renderContent();
    },
  });
}

function openBulkUpdatesDialog(batchReport, onApplied) {
  const updates = Array.isArray(batchReport?.updates) ? batchReport.updates : [];
  const errors = Array.isArray(batchReport?.errors) ? batchReport.errors : [];
  const upToDateCount = Number(batchReport?.up_to_date_count) || 0;

  const selectedIds = new Set(updates.map((u) => u.pack_id));
  const resolutionsByPack = new Map();
  for (const u of updates) {
    const res = {};
    (u.modified_conflicts || []).forEach((c) => {
      res[`${c.entity_type}:${c.entity_id}`] = "keep_mine";
    });
    (u.disabled_updates || []).forEach((c) => {
      res[`${c.entity_type}:${c.entity_id}`] = "keep_disabled";
    });
    (u.new_items || []).forEach((c) => {
      res[`${c.entity_type}:${c.entity_id}`] = "add";
    });
    (u.removed_upstream || []).forEach((c) => {
      res[`${c.entity_type}:${c.entity_id}`] = "keep_mine";
    });
    resolutionsByPack.set(u.pack_id, res);
  }

  let step = "select"; // "select" | "resolve"
  let isApplying = false;

  const getPackConflicts = (u) => {
    const list = [];
    (u.modified_conflicts || []).forEach((c) => {
      list.push({
        kind: "modified",
        key: `${c.entity_type}:${c.entity_id}`,
        entity_type: c.entity_type,
        name: c.name || c.entity_id,
      });
    });
    (u.disabled_updates || []).forEach((c) => {
      list.push({
        kind: "disabled",
        key: `${c.entity_type}:${c.entity_id}`,
        entity_type: c.entity_type,
        name: c.name || c.entity_id,
      });
    });
    (u.removed_upstream || []).forEach((c) => {
      list.push({
        kind: "removed",
        key: `${c.entity_type}:${c.entity_id}`,
        entity_type: c.entity_type,
        name: c.name || c.entity_id,
      });
    });
    return list;
  };

  const formatChangeSummary = (u) => {
    const parts = [];
    const clean = (u.clean_updates || []).length;
    const added = (u.new_items || []).length;
    const conflicts =
      (u.modified_conflicts || []).length +
      (u.disabled_updates || []).length +
      (u.removed_upstream || []).length;
    if (clean) parts.push(`${clean} update${clean === 1 ? "" : "s"}`);
    if (added) parts.push(`${added} new`);
    if (conflicts) parts.push(`${conflicts} customized`);
    return parts.join(" · ") || "Updated";
  };

  openDialogModal({
    eyebrow: "GitHub Curriculum Updates",
    title: updates.length > 0 ? "Updates Available" : "Update Check",
    renderBody: (body, close) => {
      const applySelectedPacks = async (triggerBtn) => {
        const chosen = updates.filter((u) => selectedIds.has(u.pack_id));
        if (chosen.length === 0) return;
        isApplying = true;
        if (triggerBtn) {
          triggerBtn.disabled = true;
        }
        let succeeded = 0;
        const failed = [];
        for (let i = 0; i < chosen.length; i++) {
          const u = chosen[i];
          if (triggerBtn) {
            triggerBtn.textContent = `Updating ${i + 1}/${chosen.length}…`;
          }
          try {
            await apiFetch("/api/admin/sync/apply", {
              method: "POST",
              body: {
                sync_token: u.sync_token,
                resolutions: resolutionsByPack.get(u.pack_id) || {},
              },
            });
            succeeded += 1;
          } catch (err) {
            failed.push(`${u.pack_name || u.pack_id}: ${err.message || "failed"}`);
          }
        }
        isApplying = false;
        if (failed.length > 0) {
          showToast(
            `Updated ${succeeded} pack${succeeded === 1 ? "" : "s"}; ${failed.length} failed (${failed[0]}).`,
            "error"
          );
        } else {
          showToast(
            `Updated ${succeeded} pack${succeeded === 1 ? "" : "s"} successfully.`
          );
        }
        close();
        if (typeof onApplied === "function") await onApplied();
      };

      const render = () => {
        clear(body);

        if (step === "select") {
          const summaryBits = [];
          if (updates.length > 0) {
            summaryBits.push(
              `${updates.length} pack${updates.length === 1 ? "" : "s"} ha${updates.length === 1 ? "s" : "ve"} updates available`
            );
          } else {
            summaryBits.push("No pack updates available");
          }
          if (upToDateCount > 0) {
            summaryBits.push(`${upToDateCount} already up to date`);
          }
          body.appendChild(
            el("p", {
              class: "muted-copy",
              text: `${summaryBits.join(" · ")}.`,
            })
          );

          if (updates.length > 0) {
            const allChecked = selectedIds.size === updates.length;
            const selectAllCb = el("input", {
              type: "checkbox",
              "aria-label": "Select all packs",
            });
            selectAllCb.checked = allChecked;
            selectAllCb.indeterminate = selectedIds.size > 0 && !allChecked;
            selectAllCb.addEventListener("change", () => {
              if (selectAllCb.checked) {
                updates.forEach((u) => selectedIds.add(u.pack_id));
              } else {
                selectedIds.clear();
              }
              render();
            });

            const tbody = el("tbody");
            for (const u of updates) {
              const rowCb = el("input", {
                type: "checkbox",
                "aria-label": `Select ${u.pack_name || u.pack_id}`,
              });
              rowCb.checked = selectedIds.has(u.pack_id);
              rowCb.addEventListener("change", () => {
                if (rowCb.checked) selectedIds.add(u.pack_id);
                else selectedIds.delete(u.pack_id);
                render();
              });

              const curVer = u.local_version || "—";
              const newVer =
                u.upstream_version && u.upstream_version !== u.local_version
                  ? u.upstream_version
                  : u.upstream_version
                    ? `${u.upstream_version} (updated)`
                    : "Updated";

              const conflicts = getPackConflicts(u);
              const customCell = u.has_customizations
                ? el("span", {
                    class: "badge warning",
                    text: conflicts.length > 0 ? `Yes (${conflicts.length})` : "Yes",
                    title:
                      conflicts.length > 0
                        ? `${conflicts.length} customized item(s) overlap with upstream updates`
                        : "Pack has local customizations (none conflict with this update)",
                  })
                : el("span", { class: "badge subtle", text: "No" });

              const tr = el("tr", {}, [
                el("td", { style: { width: "36px" } }, [rowCb]),
                el("td", {}, [
                  el("div", { style: { fontWeight: "600" }, text: u.pack_name || u.pack_id }),
                  el("div", { class: "muted-copy", style: { fontSize: "12px" }, text: formatChangeSummary(u) }),
                ]),
                el("td", { text: curVer }),
                el("td", { text: newVer }),
                el("td", {}, [customCell]),
              ]);
              tbody.appendChild(tr);
            }

            body.appendChild(
              el("div", { class: "table-scroll-wrap" }, [
                el("table", { class: "data-table" }, [
                  el("thead", {}, [
                    el("tr", {}, [
                      el("th", { style: { width: "36px" } }, [selectAllCb]),
                      el("th", { text: "Pack" }),
                      el("th", { text: "Current" }),
                      el("th", { text: "New" }),
                      el("th", { text: "Customized" }),
                    ]),
                  ]),
                  tbody,
                ]),
              ])
            );
          }

          if (errors.length > 0) {
            body.appendChild(
              el("div", { class: "callout-banner warning", style: { marginTop: "10px" } }, [
                el("strong", {
                  text: `Could not check ${errors.length} pack${errors.length === 1 ? "" : "s"}:`,
                }),
                ...errors.map((e) =>
                  el("div", {
                    class: "muted-copy",
                    style: { fontSize: "13px", marginTop: "4px" },
                    text: `${e.pack_name || e.pack_id}: ${e.error}`,
                  })
                ),
              ])
            );
          }

          const updateBtn = el("button", {
            type: "button",
            class: "metro-btn accent",
            text: selectedIds.size > 0 ? `Update (${selectedIds.size})` : "Update",
            onClick: async (evt) => {
              const chosen = updates.filter((u) => selectedIds.has(u.pack_id));
              if (chosen.length === 0) return;
              const hasConflicts = chosen.some((u) => getPackConflicts(u).length > 0);
              if (hasConflicts) {
                step = "resolve";
                render();
                return;
              }
              await applySelectedPacks(evt.currentTarget);
            },
          });
          updateBtn.disabled = selectedIds.size === 0 || isApplying;

          body.appendChild(
            el("div", { class: "card-actions-row", style: { marginTop: "12px" } }, [
              updates.length > 0 ? updateBtn : null,
              el("button", {
                type: "button",
                class: "metro-btn subtle",
                text: updates.length > 0 ? "Cancel" : "Close",
                onClick: close,
              }),
            ])
          );
          return;
        }

        // Step 2: Resolve customizations across selected packs
        const chosen = updates.filter((u) => selectedIds.has(u.pack_id));
        const packsWithConflicts = chosen
          .map((u) => ({ pack: u, conflicts: getPackConflicts(u) }))
          .filter((entry) => entry.conflicts.length > 0);

        let skillCount = 0;
        let domainCount = 0;
        let otherCount = 0;
        for (const { conflicts } of packsWithConflicts) {
          for (const c of conflicts) {
            if (c.entity_type === "skill") skillCount += 1;
            else if (c.entity_type === "domain") domainCount += 1;
            else otherCount += 1;
          }
        }
        const countBits = [];
        if (skillCount) countBits.push(`${skillCount} skill${skillCount === 1 ? "" : "s"}`);
        if (domainCount) countBits.push(`${domainCount} domain${domainCount === 1 ? "" : "s"}`);
        if (otherCount) countBits.push(`${otherCount} other item${otherCount === 1 ? "" : "s"}`);

        body.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", {
              text: `You have customized ${countBits.join(" and ")} in the selected updates.`,
            }),
            el("div", {
              class: "muted-copy",
              style: { fontSize: "13px", marginTop: "4px" },
              text: "Choose whether to keep your version or switch to the updated version for each item, or apply a choice to all at once.",
            }),
          ])
        );

        const setAllChoices = (mode) => {
          for (const { pack, conflicts } of packsWithConflicts) {
            const res = resolutionsByPack.get(pack.pack_id) || {};
            for (const c of conflicts) {
              if (c.kind === "modified") {
                res[c.key] = mode === "mine" ? "keep_mine" : "take_upstream";
              } else if (c.kind === "disabled") {
                res[c.key] = mode === "mine" ? "keep_disabled" : "enable_update";
              } else if (c.kind === "removed") {
                res[c.key] = mode === "mine" ? "keep_mine" : "take_upstream";
              }
            }
            resolutionsByPack.set(pack.pack_id, res);
          }
          render();
        };

        body.appendChild(
          el("div", { class: "card-actions-row", style: { marginTop: "8px", marginBottom: "8px" } }, [
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Keep All Mine",
              onClick: () => setAllChoices("mine"),
            }),
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Use All Updated",
              onClick: () => setAllChoices("upstream"),
            }),
          ])
        );

        for (const { pack, conflicts } of packsWithConflicts) {
          const res = resolutionsByPack.get(pack.pack_id) || {};
          body.appendChild(
            el("h4", {
              style: { margin: "12px 0 6px", fontSize: "14px" },
              text: pack.pack_name || pack.pack_id,
            })
          );
          for (const c of conflicts) {
            const typeLabel =
              c.entity_type === "skill"
                ? "Skill"
                : c.entity_type === "domain"
                  ? "Domain"
                  : c.entity_type;
            const choices =
              c.kind === "disabled"
                ? [
                    ["keep_disabled", "Keep Hidden"],
                    ["enable_update", "Use Updated"],
                  ]
                : c.kind === "removed"
                  ? [
                      ["keep_mine", "Keep Mine"],
                      ["take_upstream", "Remove"],
                    ]
                  : [
                      ["keep_mine", "Keep Mine"],
                      ["take_upstream", "Use Updated"],
                    ];

            const btnRow = el("div", { class: "card-actions-row" });
            choices.forEach(([val, label]) => {
              btnRow.appendChild(
                el("button", {
                  type: "button",
                  class: `metro-btn sm${res[c.key] === val ? " active" : " subtle"}`,
                  text: label,
                  onClick: () => {
                    res[c.key] = val;
                    render();
                  },
                })
              );
            });

            body.appendChild(
              el("div", { class: "metro-list-item" }, [
                el("div", { class: "card-actions-row" }, [
                  el("span", { class: "badge subtle", text: typeLabel }),
                  el("strong", { text: c.name }),
                ]),
                btnRow,
              ])
            );
          }
        }

        body.appendChild(
          el("div", { class: "card-actions-row", style: { marginTop: "12px" } }, [
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "← Back",
              onClick: () => {
                step = "select";
                render();
              },
            }),
            el("button", {
              type: "button",
              class: "metro-btn accent",
              text: `Update (${chosen.length})`,
              onClick: async (evt) => {
                await applySelectedPacks(evt.currentTarget);
              },
            }),
            el("button", {
              type: "button",
              class: "metro-btn subtle",
              text: "Cancel",
              onClick: close,
            }),
          ])
        );
      };

      render();
    },
  });
}

function openCreateCustomSkillDialog(domain, onCreated) {
  const nameInput = el("input", {
    type: "text",
    class: "metro-input",
    placeholder: "e.g., Incident Severity Triage",
  });
  const summaryInput = el("input", {
    type: "text",
    class: "metro-input",
    placeholder: "Classify operational impact and escalate incidents safely.",
  });
  const c20 = el("textarea", { class: "metro-textarea", placeholder: "One foundational criterion per line" });
  const c30 = el("textarea", { class: "metro-textarea", placeholder: "One proficient target criterion per line" });
  const c40 = el("textarea", { class: "metro-textarea", placeholder: "One advanced transfer or mentoring criterion per line" });

  const toLines = (txt) =>
    txt
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);

  openDialogModal({
    eyebrow: domain.name,
    title: "Create Custom Team Skill",
    renderBody: (body, close) => {
      body.appendChild(el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Skill Name" }), nameInput]));
      body.appendChild(el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Summary" }), summaryInput]));
      body.appendChild(el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "2.0 Foundations Criteria" }), c20]));
      body.appendChild(el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "3.0 Proficient Criteria" }), c30]));
      body.appendChild(el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "4.0 Advanced Criteria (Complete at least one)" }), c40]));
      body.appendChild(
        el("button", {
          type: "button",
          class: "metro-btn accent",
          text: "Create Custom Skill",
          onClick: async (evt) => {
            const btn = evt.currentTarget;
            if (btn.disabled) return;
            try {
              const l2 = toLines(c20.value);
              const l3 = toLines(c30.value);
              const l4 = toLines(c40.value);
              if (!nameInput.value.trim() || !l2.length || !l3.length || !l4.length) {
                showToast("Provide name and at least one criterion for 2.0, 3.0, and 4.0.", "error");
                return;
              }
              btn.disabled = true;
              btn.textContent = "Creating…";
              await apiFetch("/api/admin/curriculum/custom-skill", {
                method: "POST",
                body: {
                  domain_id: domain.id,
                  name: nameInput.value.trim(),
                  summary: summaryInput.value.trim(),
                  scale: {
                    "2.0": { label: "Foundational Knowledge", criteria: l2 },
                    "3.0": { label: "Proficient (Target)", criteria: l3 },
                    "4.0": { label: "Advanced (Complete at least one)", criteria: l4 },
                  },
                },
              });
              showToast("Custom skill created.");
              close();
              if (typeof onCreated === "function") await onCreated();
            } catch (err) {
              btn.disabled = false;
              btn.textContent = "Create Custom Skill";
              showToast(err.message, "error");
            }
          },
        })
      );
    },
  });
}

function buildSkillInlineEditor(skill, onRefresh) {
  const nameInput = el("input", { type: "text", class: "metro-input", value: skill.name || "" });
  const summaryInput = el("input", { type: "text", class: "metro-input", value: skill.summary || "" });
  const c20 = el("textarea", {
    class: "metro-textarea",
    value: ((skill.scale && skill.scale["2.0"] && skill.scale["2.0"].criteria) || []).join("\n"),
  });
  const c30 = el("textarea", {
    class: "metro-textarea",
    value: ((skill.scale && skill.scale["3.0"] && skill.scale["3.0"].criteria) || []).join("\n"),
  });
  const c40 = el("textarea", {
    class: "metro-textarea",
    value: ((skill.scale && skill.scale["4.0"] && skill.scale["4.0"].criteria) || []).join("\n"),
  });

  // Editable local copy of study resources (preserving workplace experience_level)
  const resources = (Array.isArray(skill.resources) ? skill.resources : []).map((r) => ({
    title: r.title || "",
    type: r.type || "guide",
    author_or_source: r.author_or_source || "",
    url: r.url || "",
    isbn: r.isbn || "",
    experience_level: r.experience_level || "",
    age_band: r.age_band || "",
    covers_levels: Array.isArray(r.covers_levels) && r.covers_levels.length ? [...r.covers_levels] : ["2.0", "3.0"],
    duration_or_scope: r.duration_or_scope || "",
    notes: r.notes || "",
    co_review_recommended: Boolean(r.co_review_recommended),
  }));

  const resourcesListWrap = el("div", {
    style: { display: "flex", flexDirection: "column", gap: "8px" },
  });
  const resourcesCountLabel = el("label", { class: "field-label" });

  const renderResourcesList = () => {
    clear(resourcesListWrap);
    resourcesCountLabel.textContent = `Study Resources (${resources.length})`;
    if (resources.length === 0) {
      resourcesListWrap.appendChild(
        el("p", { class: "muted-copy", text: "No study resources attached yet." })
      );
      return;
    }

    resources.forEach((res, idx) => {
      const typeSelect = el(
        "select",
        {
          class: "metro-select",
          onChange: (e) => {
            res.type = e.target.value;
            renderResourcesList();
          },
        },
        [
          ["guide", "Guide / Article"],
          ["video", "Video"],
          ["book", "Book"],
          ["interactive", "Interactive"],
          ["runbook", "Runbook"],
          ["sandbox", "Sandbox"],
          ["internal", "Internal"],
        ].map(([val, label]) => {
          const opt = el("option", { value: val, text: label });
          if (res.type === val) opt.selected = true;
          return opt;
        })
      );

      const levelPills = el("div", { class: "chip-list", style: { alignItems: "center" } });
      ["2.0", "3.0", "4.0"].forEach((lvl) => {
        const active = res.covers_levels.includes(lvl);
        levelPills.appendChild(
          el("button", {
            type: "button",
            class: `metro-btn sm${active ? " active" : " subtle"}`,
            "aria-pressed": String(active),
            style: { minHeight: "44px", padding: "4px 12px" },
            text: lvl,
            onClick: () => {
              if (res.covers_levels.includes(lvl)) {
                if (res.covers_levels.length > 1) {
                  res.covers_levels = res.covers_levels.filter((x) => x !== lvl);
                }
              } else {
                res.covers_levels = [...res.covers_levels, lvl].sort();
              }
              renderResourcesList();
            },
          })
        );
      });

      resourcesListWrap.appendChild(
        el("div", { class: "metro-list-item", style: { display: "flex", flexDirection: "column", gap: "8px" } }, [
          el(
            "div",
            { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" } },
            [
              el("input", {
                type: "text",
                class: "metro-input",
                value: res.title,
                placeholder: "Resource title",
                onInput: (e) => {
                  res.title = e.target.value;
                },
              }),
              iconBtn({
                icon: "trash",
                label: "Remove resource",
                danger: true,
                onClick: () => {
                  resources.splice(idx, 1);
                  renderResourcesList();
                },
              }),
            ]
          ),
          el("div", { class: "form-grid" }, [
            typeSelect,
            el(
              "select",
              {
                class: "metro-select",
                "aria-label": "Experience level",
                value: res.experience_level || "all-levels",
                onChange: (e) => {
                  res.experience_level = e.target.value;
                  res.age_band = "";
                },
              },
              Object.entries(EXPERIENCE_LEVEL_LABELS).map(([k, lbl]) => {
                const opt = el("option", { value: k, text: lbl });
                if ((res.experience_level || "all-levels") === k) opt.selected = true;
                return opt;
              })
            ),
            el("input", {
              type: "text",
              class: "metro-input",
              value: res.author_or_source,
              placeholder: "Author or source (e.g., SRE Handbook, Internal Wiki)",
              onInput: (e) => {
                res.author_or_source = e.target.value;
              },
            }),
            el("input", {
              type: "text",
              class: "metro-input",
              value: res.duration_or_scope,
              placeholder: "Length / scope (e.g., 10 min read)",
              onInput: (e) => {
                res.duration_or_scope = e.target.value;
              },
            }),
          ]),
          el("div", { class: "form-grid" }, [
            el("input", {
              type: "url",
              class: "metro-input",
              value: res.url,
              placeholder: ["book", "runbook", "sandbox", "internal"].includes(res.type)
                ? "Optional https:// link"
                : "https://...",
              onInput: (e) => {
                res.url = e.target.value;
              },
            }),
            res.type === "book"
              ? el("input", {
                  type: "text",
                  class: "metro-input",
                  value: res.isbn,
                  placeholder: "ISBN (optional)",
                  onInput: (e) => {
                    res.isbn = e.target.value;
                  },
                })
              : null,
          ]),
          el("input", {
            type: "text",
            class: "metro-input",
            value: res.notes,
            placeholder: "Why this resource helps",
            onInput: (e) => {
              res.notes = e.target.value;
            },
          }),
          el(
            "div",
            { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
            [el("span", { class: "muted-copy", text: "Covers:" }), levelPills]
          ),
        ])
      );
    });
  };

  renderResourcesList();

  const toLines = (txt) =>
    txt
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);

  const actions = [
    el("button", {
      type: "button",
      class: "metro-btn accent sm",
      text: "Save Changes",
      onClick: async (evt) => {
        const btn = evt.currentTarget;
        if (btn.disabled) return;
        btn.disabled = true;
        btn.textContent = "Saving…";
        try {
          const nextScale = {
            "2.0": {
              label: (skill.scale && skill.scale["2.0"] && skill.scale["2.0"].label) || "Foundational Knowledge",
              criteria: toLines(c20.value),
            },
            "3.0": {
              label:
                (skill.scale && skill.scale["3.0"] && skill.scale["3.0"].label) ||
                (skill.skill_type === "work_activity" ? "Entrusted (Target)" : "Proficient (Target)"),
              criteria: toLines(c30.value),
            },
            "4.0": {
              label:
                (skill.scale && skill.scale["4.0"] && skill.scale["4.0"].label) ||
                "Advanced (Complete at least one)",
              criteria: toLines(c40.value),
            },
          };
          const cleanResources = resources.map((r) => {
            const out = {
              title: r.title.trim(),
              type: r.type || "guide",
              author_or_source: r.author_or_source.trim() || "Team Resource",
              covers_levels: r.covers_levels && r.covers_levels.length ? r.covers_levels : ["2.0", "3.0"],
              duration_or_scope: r.duration_or_scope.trim() || "Self-paced",
              notes: r.notes.trim() || "Recommended study resource.",
              co_review_recommended: Boolean(r.co_review_recommended),
            };
            if (r.experience_level) {
              out.experience_level = r.experience_level;
            } else if (r.age_band) {
              out.age_band = r.age_band;
            } else {
              out.experience_level = "all-levels";
            }
            if (r.url && r.url.trim()) out.url = r.url.trim();
            if (r.type === "book" && r.isbn && r.isbn.trim()) out.isbn = r.isbn.trim();
            return out;
          });
          await apiFetch("/api/admin/curriculum/override", {
            method: "PUT",
            body: {
              entity_type: "skill",
              entity_id: skill.id,
              pack_id: skill.pack_id || "",
              override_data: {
                name: nameInput.value.trim(),
                summary: summaryInput.value.trim(),
                scale: nextScale,
                resources: cleanResources,
              },
            },
          });
          showToast(`Saved "${nameInput.value.trim() || skill.name}".`);
          if (typeof onRefresh === "function") await onRefresh();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Save Changes";
          showToast(err.message || "Could not save skill changes.", "error");
        }
      },
    }),
  ];

  if (skill.is_overridden) {
    actions.push(
      el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Reset to Default",
        onClick: async (evt) => {
          const btn = evt.currentTarget;
          if (btn.disabled) return;
          btn.disabled = true;
          try {
            await apiFetch("/api/admin/curriculum/override", {
              method: "PUT",
              body: {
                entity_type: "skill",
                entity_id: skill.id,
                pack_id: skill.pack_id || "",
                disabled: false,
                override_data: null,
              },
            });
            showToast("Skill reset to pack default.");
            if (typeof onRefresh === "function") await onRefresh();
          } catch (err) {
            btn.disabled = false;
            showToast(err.message || "Could not reset skill.", "error");
          }
        },
      })
    );
  }

  return el("div", { class: "skill-inline-editor" }, [
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Skill Name" }), nameInput]),
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Summary" }), summaryInput]),
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "2.0 Foundations Criteria (one per line)" }), c20]),
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "3.0 Proficient / Target Criteria (one per line)" }), c30]),
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "4.0 Advanced Criteria (one per line)" }), c40]),
    el("div", { class: "field-group" }, [
      el(
        "div",
        { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" } },
        [
          resourcesCountLabel,
          el("button", {
            type: "button",
            class: "metro-btn subtle sm",
            text: "+ Add Resource",
            onClick: () => {
              resources.push({
                title: "",
                type: "guide",
                author_or_source: "",
                url: "",
                isbn: "",
                experience_level: "all-levels",
                age_band: "",
                covers_levels: ["2.0", "3.0"],
                duration_or_scope: "",
                notes: "",
                co_review_recommended: false,
              });
              renderResourcesList();
            },
          }),
        ]
      ),
      resourcesListWrap,
    ]),
    el("div", { class: "card-actions-row" }, actions),
  ]);
}

function buildDomainInlineEditor(domain, onRefresh) {
  const nameInput = el("input", { type: "text", class: "metro-input", value: domain.name || "" });
  const descInput = el("input", { type: "text", class: "metro-input", value: domain.description || "" });

  const actions = [
    el("button", {
      type: "button",
      class: "metro-btn accent sm",
      text: "Save Domain",
      onClick: async (evt) => {
        const btn = evt.currentTarget;
        if (btn.disabled) return;
        btn.disabled = true;
        btn.textContent = "Saving…";
        try {
          await apiFetch("/api/admin/curriculum/override", {
            method: "PUT",
            body: {
              entity_type: "domain",
              entity_id: domain.id,
              pack_id: domain.pack_id || "",
              override_data: {
                name: nameInput.value.trim(),
                description: descInput.value.trim(),
              },
            },
          });
          editingDomains.delete(domain.id);
          showToast(`Saved domain "${nameInput.value.trim() || domain.name}".`);
          if (typeof onRefresh === "function") await onRefresh();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Save Domain";
          showToast(err.message || "Could not save domain.", "error");
        }
      },
    }),
  ];

  if (domain.is_overridden) {
    actions.push(
      el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Reset to Default",
        onClick: async (evt) => {
          const btn = evt.currentTarget;
          if (btn.disabled) return;
          btn.disabled = true;
          try {
            await apiFetch("/api/admin/curriculum/override", {
              method: "PUT",
              body: {
                entity_type: "domain",
                entity_id: domain.id,
                pack_id: domain.pack_id || "",
                disabled: false,
                override_data: null,
              },
            });
            editingDomains.delete(domain.id);
            showToast("Domain reset to pack default.");
            if (typeof onRefresh === "function") await onRefresh();
          } catch (err) {
            btn.disabled = false;
            showToast(err.message || "Could not reset domain.", "error");
          }
        },
      })
    );
  }

  return el("div", { class: "skill-inline-editor" }, [
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Domain Name" }), nameInput]),
    el("div", { class: "field-group" }, [el("label", { class: "field-label", text: "Description" }), descInput]),
    el("div", { class: "card-actions-row" }, actions),
  ]);
}

export function renderInstalledPacksSection({
  packsMap,
  domainsMap,
  skillsMap,
  syncSources,
  packSyncAllowed = true,
  onRefresh,
  onUiChange,
}) {
  const redraw = typeof onUiChange === "function" ? onUiChange : onRefresh;
  const packsList = Object.values(packsMap || {})
    .filter((p) => p.id !== "local-custom")
    .sort((a, b) => String(a.id || "").localeCompare(String(b.id || "")));

  const allDomains = Object.values(domainsMap || {});
  const allSkills = Object.values(skillsMap || {});
  const sourcesByPack = new Map((syncSources || []).map((s) => [s.pack_id, s]));

  const togglePack = async (pack, nextDisabled, cascade = false) => {
    try {
      const res = await apiFetch("/api/admin/packs/toggle", {
        method: "POST",
        body: { pack_id: pack.id, disabled: nextDisabled, cascade },
      });
      if (res && res.requires_confirmation) {
        const names = (res.affected_packs || []).map((p) => p.name).join(", ");
        const verb = nextDisabled ? "Disabling" : "Enabling";
        const effect = nextDisabled
          ? `${verb} "${pack.name}" will also disable: ${names} (which requires it).`
          : `${verb} "${pack.name}" will also enable its required pack: ${names}.`;
        confirmActionDialog({
          eyebrow: "Pack Dependencies",
          title: nextDisabled ? "Disable Pack & Dependents?" : "Enable Pack & Required Base?",
          message: effect,
          confirmLabel: nextDisabled ? "Disable All" : "Enable All",
          onConfirm: () => togglePack(pack, nextDisabled, true),
        });
        return;
      }
      if (nextDisabled && Array.isArray(res.soft_dependents) && res.soft_dependents.length > 0) {
        const softNames = res.soft_dependents.map((p) => p.name).join(", ");
        showToast(
          `Disabled "${pack.name}". ${softNames} remains active (cross-pack prerequisites skipped).`
        );
      } else {
        showToast(nextDisabled ? `Disabled "${pack.name}".` : `Enabled "${pack.name}".`);
      }
      if (typeof onRefresh === "function") await onRefresh();
    } catch (err) {
      showToast(err.message || "Could not update pack status.", "error");
    }
  };

  const performRemovePack = async (pack, cascade = false) => {
    try {
      const res = await apiFetch("/api/admin/packs/remove", {
        method: "POST",
        body: { pack_id: pack.id, cascade },
      });
      if (res && res.requires_confirmation) {
        const names = (res.affected_packs || []).map((p) => p.name).join(", ");
        confirmActionDialog({
          eyebrow: "Required Dependents",
          title: `Remove "${pack.name}" & Dependents?`,
          message: `Removing "${pack.name}" will also remove: ${names} (which requires it). Progress history is preserved if you re-install later.`,
          confirmLabel: "Remove All",
          danger: true,
          onConfirm: () => performRemovePack(pack, true),
        });
        return;
      }
      expandedPacks.delete(pack.id);
      showToast(`Removed "${pack.name}". Progress history was preserved.`);
      if (typeof onRefresh === "function") await onRefresh();
    } catch (err) {
      showToast(err.message || "Could not remove pack.", "error");
    }
  };

  const listBody = el("div", { class: "slot-body" });

  if (packsList.length === 0) {
    listBody.appendChild(
      el("p", {
        class: "muted-copy",
        text: packSyncAllowed
          ? "No filesystem curriculum packs installed yet. Import a JSON bundle above or install a pack from GitHub."
          : "No filesystem curriculum packs installed yet. Use Import Bundle above to upload a WorkCurriculumBuilder pack.",
      })
    );
  } else {
    for (const pack of packsList) {
      const src = sourcesByPack.get(pack.id);
      const repoUrl = (src && src.repo_url) || pack.source_repo || "";
      const branch = (src && src.branch) || pack.source_branch || "main";
      const subpath = (src && src.subpath) || pack.source_path || "";
      const isPackExpanded = expandedPacks.has(pack.id);

      const packDomains = allDomains
        .filter((d) => d.pack_id === pack.id)
        .sort((a, b) => (a.ring - b.ring) || (a.order - b.order));

      const metaBits = [
        `v${pack.version || "1.0.0"}`,
        `${pack.domain_count || packDomains.length} domain${(pack.domain_count || packDomains.length) === 1 ? "" : "s"}`,
        `${pack.skill_count || 0} skill${pack.skill_count === 1 ? "" : "s"}`,
      ];
      if (pack.tree_name) metaBits.push(pack.tree_name);
      if (src && src.last_synced_at) metaBits.push(`Synced ${src.last_synced_at.slice(0, 10)}`);

      const actionsBar = el("div", { class: "pack-actions-bar" });

      // 1. Enabled Toggle Switch
      const packSwitch = toggleSwitch({
        checked: !pack.disabled,
        label: pack.disabled ? `Enable ${pack.name}` : `Disable ${pack.name}`,
        onToggle: async () => {
          if (packSwitch.disabled) return;
          packSwitch.disabled = true;
          try {
            await togglePack(pack, !pack.disabled, false);
          } finally {
            packSwitch.disabled = false;
          }
        },
      });
      actionsBar.appendChild(packSwitch);

      const isCorePack = pack.storage === "core";

      // 2. Check for Updates (Refresh Icon — hidden for read-only image core packs or when WC_ALLOW_PACK_SYNC=0)
      if (packSyncAllowed && repoUrl && !isCorePack) {
        const refreshButton = iconBtn({
          icon: "refresh",
          label: `Check updates for ${pack.name}`,
          onClick: async () => {
            refreshButton.disabled = true;
            refreshButton.classList.add("is-spinning");
            try {
              const report = await apiFetch("/api/admin/sync/check", {
                method: "POST",
                body: {
                  pack_id: pack.id,
                  repo_url: repoUrl,
                  branch,
                  subpath,
                },
              });
              openPackUpdateModal(pack, report, onRefresh);
            } catch (err) {
              showToast(err.message || "Could not check for updates.", "error");
            } finally {
              refreshButton.disabled = false;
              refreshButton.classList.remove("is-spinning");
            }
          },
        });
        actionsBar.appendChild(refreshButton);
      }

      // 3. Edit / Expand Pack (Pencil Icon)
      actionsBar.appendChild(
        iconBtn({
          icon: "pencil",
          label: isPackExpanded ? `Close ${pack.name} editor` : `Edit ${pack.name}`,
          active: isPackExpanded,
          expanded: isPackExpanded,
          onClick: () => {
            if (expandedPacks.has(pack.id)) expandedPacks.delete(pack.id);
            else expandedPacks.add(pack.id);
            if (typeof redraw === "function") redraw();
          },
        })
      );

      // 4. Delete Pack (Trash Icon — hidden for read-only image core packs)
      if (!isCorePack) {
        actionsBar.appendChild(
          iconBtn({
            icon: "trash",
            label: `Remove ${pack.name}`,
            danger: true,
            onClick: () => {
              confirmActionDialog({
                eyebrow: "Remove Pack",
                title: `Remove "${pack.name}"?`,
                message:
                  "This removes the pack files from disk. Progress history is preserved in the ledger if you re-install it later.",
                confirmLabel: "Remove Pack",
                danger: true,
                onConfirm: () => performRemovePack(pack, false),
              });
            },
          })
        );
      }

      const cardChildren = [
        el("div", { class: "pack-card-header" }, [
          el("div", { style: { flex: "1 1 260px" } }, [
            el("div", { class: "chip-list", style: { alignItems: "center" } }, [
              el("strong", { text: pack.name || pack.id }),
              pack.disabled
                ? el("span", { class: "badge subtle", text: "Disabled" })
                : el("span", { class: "badge success", text: "Active" }),
              isCorePack ? el("span", { class: "badge subtle", text: "Core" }) : null,
            ]),
            el("div", { class: "muted-copy", text: metaBits.join(" · ") }),
            pack.description
              ? el("div", { class: "muted-copy", text: pack.description })
              : null,
          ]),
          actionsBar,
        ]),
      ];

      // Expanded Pack -> Domains List
      if (isPackExpanded) {
        const panel = el("div", { class: "pack-accordion-panel" });

        if (packDomains.length === 0) {
          panel.appendChild(
            el("p", { class: "muted-copy", text: "This pack does not define any domains." })
          );
        } else {
          for (const domain of packDomains) {
            const domainSkills = allSkills
              .filter((s) => s.domain_id === domain.id)
              .sort((a, b) => (a.order || 999) - (b.order || 999));
            const isDomainHidden = Boolean(domain.disabled && !domain.pack_disabled);
            const isDomainExpanded = expandedDomains.has(domain.id);
            const isDomainEditing = editingDomains.has(domain.id);

            const domainActions = el("div", { class: "pack-actions-bar" }, [
              iconBtn({
                icon: isDomainExpanded ? "chevronDown" : "chevronRight",
                label: isDomainExpanded ? `Collapse ${domain.name} skills` : `Show ${domain.name} skills`,
                active: isDomainExpanded,
                expanded: isDomainExpanded,
                onClick: () => {
                  if (expandedDomains.has(domain.id)) expandedDomains.delete(domain.id);
                  else expandedDomains.add(domain.id);
                  if (typeof redraw === "function") redraw();
                },
              }),
              iconBtn({
                icon: "pencil",
                label: isDomainEditing ? `Close ${domain.name} editor` : `Edit ${domain.name}`,
                active: isDomainEditing,
                expanded: isDomainEditing,
                onClick: () => {
                  if (editingDomains.has(domain.id)) {
                    editingDomains.delete(domain.id);
                  } else {
                    editingDomains.add(domain.id);
                    expandedDomains.add(domain.id);
                  }
                  if (typeof redraw === "function") redraw();
                },
              }),
              iconBtn({
                icon: isDomainHidden ? "restore" : "trash",
                label: isDomainHidden ? `Restore ${domain.name}` : `Hide ${domain.name}`,
                danger: !isDomainHidden,
                onClick: async (evt) => {
                  const btn = evt.currentTarget;
                  if (btn.disabled) return;
                  btn.disabled = true;
                  try {
                    await apiFetch("/api/admin/curriculum/override", {
                      method: "PUT",
                      body: {
                        entity_type: "domain",
                        entity_id: domain.id,
                        pack_id: domain.pack_id || "",
                        disabled: !isDomainHidden,
                      },
                    });
                    showToast(isDomainHidden ? `Restored "${domain.name}".` : `Hidden "${domain.name}".`);
                    if (typeof onRefresh === "function") await onRefresh();
                  } catch (err) {
                    btn.disabled = false;
                    showToast(err.message || "Could not update domain.", "error");
                  }
                },
              }),
            ]);

            const domainCardChildren = [
              el("div", { class: "domain-accordion-header" }, [
                el("div", { style: { flex: "1 1 220px" } }, [
                  el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                    el("span", { class: "badge subtle", text: `Ring ${domain.ring}` }),
                    el("strong", { text: domain.name }),
                    el("span", { class: "muted-copy", text: `(${domainSkills.length})` }),
                    isDomainHidden ? el("span", { class: "badge danger", text: "Hidden" }) : null,
                    domain.is_overridden ? el("span", { class: "badge accent", text: "Edited" }) : null,
                  ]),
                  domain.description
                    ? el("div", { class: "muted-copy", text: domain.description })
                    : null,
                ]),
                domainActions,
              ]),
            ];

            if (isDomainEditing) {
              domainCardChildren.push(buildDomainInlineEditor(domain, onRefresh));
            }

            if (isDomainExpanded) {
              const skillsPanel = el("div", { class: "domain-accordion-panel" }, [
                el(
                  "div",
                  {
                    style: {
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: "8px",
                    },
                  },
                  [
                    el("span", { class: "eyebrow", text: `Skills (${domainSkills.length})` }),
                    el("button", {
                      type: "button",
                      class: "metro-btn subtle sm",
                      text: "+ Custom Skill",
                      onClick: () => openCreateCustomSkillDialog(domain, onRefresh),
                    }),
                  ]
                ),
              ]);

              for (const skill of domainSkills) {
                const isSkillHidden = Boolean(skill.disabled && !skill.pack_disabled && !isDomainHidden);
                const isSkillExpanded = expandedSkills.has(skill.id);

                const skillActions = el("div", { class: "pack-actions-bar" }, [
                  iconBtn({
                    icon: "pencil",
                    label: isSkillExpanded ? `Close ${skill.name} editor` : `Edit ${skill.name}`,
                    active: isSkillExpanded,
                    expanded: isSkillExpanded,
                    onClick: () => {
                      if (expandedSkills.has(skill.id)) expandedSkills.delete(skill.id);
                      else expandedSkills.add(skill.id);
                      if (typeof redraw === "function") redraw();
                    },
                  }),
                  iconBtn({
                    icon: isSkillHidden ? "restore" : "trash",
                    label: isSkillHidden ? `Restore ${skill.name}` : `Hide ${skill.name}`,
                    danger: !isSkillHidden,
                    onClick: async (evt) => {
                      const btn = evt.currentTarget;
                      if (btn.disabled) return;
                      btn.disabled = true;
                      try {
                        await apiFetch("/api/admin/curriculum/override", {
                          method: "PUT",
                          body: {
                            entity_type: "skill",
                            entity_id: skill.id,
                            pack_id: skill.pack_id || "",
                            disabled: !isSkillHidden,
                          },
                        });
                        showToast(isSkillHidden ? `Restored "${skill.name}".` : `Hidden "${skill.name}".`);
                        if (typeof onRefresh === "function") await onRefresh();
                      } catch (err) {
                        btn.disabled = false;
                        showToast(err.message || "Could not update skill.", "error");
                      }
                    },
                  }),
                ]);

                const skillCardChildren = [
                  el("div", { class: "skill-accordion-header" }, [
                    el("div", { style: { flex: "1 1 200px" } }, [
                      el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                        el("strong", { text: skill.name }),
                        isSkillHidden ? el("span", { class: "badge danger", text: "Hidden" }) : null,
                        skill.is_overridden ? el("span", { class: "badge accent", text: "Edited" }) : null,
                        skill.pack_id === "local-custom"
                          ? el("span", { class: "badge accent", text: "Custom" })
                          : null,
                      ]),
                      skill.summary
                        ? el("div", { class: "muted-copy", text: skill.summary })
                        : null,
                    ]),
                    skillActions,
                  ]),
                ];

                if (isSkillExpanded) {
                  skillCardChildren.push(buildSkillInlineEditor(skill, onRefresh));
                }

                skillsPanel.appendChild(
                  el(
                    "div",
                    { class: `skill-accordion-card${isSkillHidden ? " is-hidden" : ""}` },
                    skillCardChildren
                  )
                );
              }

              domainCardChildren.push(skillsPanel);
            }

            panel.appendChild(
              el(
                "div",
                { class: `domain-accordion-card${isDomainHidden ? " is-hidden" : ""}` },
                domainCardChildren
              )
            );
          }
        }

        cardChildren.push(panel);
      }

      listBody.appendChild(
        el("div", { class: "metro-list-item pack-card-wrap" }, cardChildren)
      );
    }
  }

  const checkUpdatesBtn = el("button", {
    type: "button",
    class: "metro-btn subtle sm",
    text: "Check for Updates",
    onClick: async () => {
      checkUpdatesBtn.disabled = true;
      checkUpdatesBtn.textContent = "Checking…";
      try {
        const report = await apiFetch("/api/admin/sync/check-all", {
          method: "POST",
          body: {},
        });
        const checked = Number(report?.checked_count) || 0;
        const found = (report?.updates || []).length;
        const errs = (report?.errors || []).length;
        if (checked === 0) {
          showToast("No installed packs have a GitHub source configured.");
        } else if (found === 0 && errs === 0) {
          showToast(
            `All ${checked} synced pack${checked === 1 ? "" : "s"} are up to date.`
          );
        } else {
          openBulkUpdatesDialog(report, onRefresh);
        }
      } catch (err) {
        showToast(err.message || "Could not check for updates.", "error");
      } finally {
        checkUpdatesBtn.disabled = false;
        checkUpdatesBtn.textContent = "Check for Updates";
      }
    },
  });

  return el("div", { class: "metro-slot" }, [
    el("div", { class: "slot-header" }, [
      el("div", { class: "slot-title-group" }, [
        el("span", { class: "eyebrow", text: "Modular Curriculum" }),
        el("h3", { class: "slot-title", text: "Installed Packs" }),
      ]),
      packSyncAllowed
        ? el("div", { class: "card-actions-row" }, [
            checkUpdatesBtn,
            el("button", {
              type: "button",
              class: "metro-btn accent sm",
              text: "+ Install from GitHub",
              onClick: () => openInstallFromGitHubDialog(onRefresh),
            }),
          ])
        : el("span", {
            class: "badge subtle",
            text: "GitHub sync disabled",
            title: "WC_ALLOW_PACK_SYNC=0 — use Encrypted DB Packs & Bundle Import above.",
          }),
    ]),
    listBody,
  ]);
}

// ============================================================================
// Encrypted DB Packs & JSON Bundle Import (M4)
// ============================================================================

function normalizeImportedBundle(parsed) {
  if (
    parsed &&
    typeof parsed === "object" &&
    !Array.isArray(parsed) &&
    parsed.bundle &&
    typeof parsed.bundle === "object" &&
    !Array.isArray(parsed.bundle) &&
    !parsed.pack
  ) {
    const scopeHint =
      parsed.scope === "shared_db" || parsed.scope === "individual"
        ? parsed.scope
        : null;
    const ownerHint =
      parsed.owner_user_id != null && parsed.owner_user_id !== ""
        ? parsed.owner_user_id
        : null;
    const rawAssignTo =
      typeof parsed.assign_to === "string"
        ? parsed.assign_to.trim().toLowerCase()
        : "";
    const assignToHint =
      rawAssignTo === "org" || rawAssignTo === "owner" || rawAssignTo === "none"
        ? rawAssignTo
        : null;
    const expectedRevisionHint =
      parsed.expected_revision != null && parsed.expected_revision !== ""
        ? parsed.expected_revision
        : null;
    return {
      bundle: parsed.bundle,
      scope: scopeHint,
      owner_user_id: ownerHint,
      assign_to: assignToHint,
      expected_revision: expectedRevisionHint,
      isEnvelope: true,
    };
  }
  return {
    bundle: parsed,
    scope: null,
    owner_user_id: null,
    assign_to: null,
    expected_revision: null,
    isEnvelope: false,
  };
}

function formatBundlePreviewLines(res) {
  const preview = (res && res.preview) || {};
  const lines = [];
  const packId = preview.pack_id || (res && res.pack && res.pack.id) || "";
  const packName = preview.pack_name || preview.name || (res && res.pack && res.pack.name) || "";
  if (packName || packId) {
    lines.push(`Pack: ${packName || packId}${packName && packId ? ` (${packId})` : ""}`);
  }
  const action = preview.action || (preview.is_update ? "update" : "");
  if (action) {
    lines.push(`Operation: ${action}`);
  }
  const domainCount =
    preview.domains_count ??
    preview.domain_count ??
    (Array.isArray(preview.domains) ? preview.domains.length : null);
  const skillCount =
    preview.skills_count ??
    preview.skill_count ??
    (Array.isArray(preview.skills) ? preview.skills.length : null);
  const quizCount =
    preview.quizzes_count ??
    preview.quiz_count ??
    (Array.isArray(preview.quizzes) ? preview.quizzes.length : null);
  const entityBits = [];
  if (domainCount != null) entityBits.push(`${domainCount} domain${domainCount === 1 ? "" : "s"}`);
  if (skillCount != null) entityBits.push(`${skillCount} skill${skillCount === 1 ? "" : "s"}`);
  if (quizCount != null) entityBits.push(`${quizCount} quiz${quizCount === 1 ? "" : "zes"}`);
  if (entityBits.length > 0) {
    lines.push(`Entities: ${entityBits.join(" · ")}`);
  }
  const currentRevision = preview.current_revision ?? preview.existing_revision;
  if (currentRevision != null || preview.next_revision != null) {
    const revText =
      currentRevision != null && preview.next_revision != null
        ? `Rev ${currentRevision} → Rev ${preview.next_revision}`
        : preview.next_revision != null
          ? `Next revision: ${preview.next_revision}`
          : `Current revision: ${currentRevision}`;
    lines.push(revText);
  }
  return lines;
}

export function openBundleImportDialog({ dbPacks = [], initialPack = null, lockedOwner = null, onImported } = {}) {
  const existingById = new Map((dbPacks || []).map((p) => [String(p.id || ""), p]));
  const isLockedIndividual = Boolean(lockedOwner);
  const isUpdatingIndividual = Boolean(
    !isLockedIndividual && initialPack && (initialPack.scope === "individual" || initialPack.is_individual)
  );
  const effectiveScope = isLockedIndividual || isUpdatingIndividual ? "individual" : "shared_db";
  const effectiveOwnerId = isLockedIndividual
    ? Number(lockedOwner.id)
    : isUpdatingIndividual && initialPack && initialPack.owner_user_id != null
      ? Number(initialPack.owner_user_id)
      : null;

  const revisionInput = el("input", {
    type: "hidden",
    value: initialPack && initialPack.revision != null ? String(initialPack.revision) : "",
  });
  const revisionStatusBadge = el("span", {
    class: "badge subtle tabular",
    hidden: !(initialPack && initialPack.revision != null),
    text: initialPack && initialPack.revision != null ? `Updating from Rev ${initialPack.revision}` : "",
  });

  const fileInput = el("input", {
    type: "file",
    class: "metro-input",
    accept: ".json,application/json",
  });

  const jsonTextarea = el("textarea", {
    class: "metro-textarea bundle-import-textarea",
    rows: "8",
    placeholder:
      'Paste JSON bundle exported by builder/export_bundle.py (envelope or raw {"pack": {...}, "domains": [...], "skills": [...]})',
  });

  const previewWrap = el("div", { class: "slot-body", style: { padding: "8px 0 0" } });

  openDialogModal({
    eyebrow: isLockedIndividual ? "Private Individual Track" : "Encrypted Database Storage",
    title: initialPack
      ? `Update DB Pack: ${initialPack.name || initialPack.id}`
      : isLockedIndividual
        ? `Import Private Track — ${lockedOwner.name}`
        : "Import Curriculum Bundle",
    renderBody: (body, close) => {
      let validatedSignature = null;
      let validatedBundle = null;

      const computeSignature = () =>
        `${effectiveScope}|${effectiveOwnerId ?? ""}|${revisionInput.value.trim()}|${jsonTextarea.value}`;

      const importBtn = el("button", {
        type: "button",
        class: "metro-btn accent",
        text: "Import Pack",
        disabled: true,
      });

      const invalidatePreview = () => {
        if (validatedSignature !== computeSignature()) {
          importBtn.disabled = true;
        }
      };

      const applyEnvelopeHints = (normalized) => {
        if (!normalized) return;
        if (normalized.expected_revision != null && !revisionInput.value.trim()) {
          revisionInput.value = String(normalized.expected_revision);
        }
        const pid =
          normalized.bundle &&
          normalized.bundle.pack &&
          normalized.bundle.pack.id;
        const match = pid ? existingById.get(String(pid)) : null;
        if (match && match.revision != null && !revisionInput.value.trim()) {
          revisionInput.value = String(match.revision);
          revisionStatusBadge.textContent = `Updating from Rev ${match.revision}`;
          revisionStatusBadge.hidden = false;
        }
      };

      revisionInput.addEventListener("input", invalidatePreview);
      jsonTextarea.addEventListener("input", () => {
        const raw = jsonTextarea.value.trim();
        if (raw) {
          try {
            const parsed = JSON.parse(raw);
            const normalized = normalizeImportedBundle(parsed);
            if (normalized.isEnvelope) {
              applyEnvelopeHints(normalized);
            }
          } catch {
            // Leave JSON parse validation for Validate & Preview
          }
        }
        invalidatePreview();
      });

      fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        try {
          const text = await file.text();
          jsonTextarea.value = text;
          validatedSignature = null;
          validatedBundle = null;
          importBtn.disabled = true;
          clear(previewWrap);
          try {
            const parsed = JSON.parse(text);
            const normalized = normalizeImportedBundle(parsed);
            applyEnvelopeHints(normalized);
          } catch {
            // Leave JSON parse validation for Validate & Preview
          }
          showToast(`Loaded "${file.name}". Click Validate & Preview to inspect.`);
        } catch (err) {
          showToast((err && err.message) || "Could not read selected file.", "error");
        }
      });

      const renderPreviewResult = (res, conflictErr = null) => {
        clear(previewWrap);
        if (conflictErr) {
          const is409 = conflictErr.status === 409;
          const serverRev =
            conflictErr.data && conflictErr.data.current_revision != null
              ? Number(conflictErr.data.current_revision)
              : null;
          const children = [
            el("strong", {
              text: is409 ? "Revision conflict (409)" : "Import failed",
            }),
            el("span", {
              class: "muted-copy",
              text: is409
                ? `${conflictErr.message || "This pack was modified by another session."}${serverRev != null ? ` Latest revision is Rev ${serverRev}.` : ""}`
                : conflictErr.message || "Could not import curriculum bundle.",
            }),
          ];
          if (is409 && serverRev != null) {
            children.push(
              el("button", {
                type: "button",
                class: "metro-btn subtle sm",
                style: { marginTop: "6px" },
                text: `Reload latest revision (Rev ${serverRev}) & re-validate`,
                onClick: () => {
                  revisionInput.value = String(serverRev);
                  revisionStatusBadge.textContent = `Updating from Rev ${serverRev}`;
                  revisionStatusBadge.hidden = false;
                  validateBtn.click();
                },
              })
            );
          }
          previewWrap.appendChild(el("div", { class: "callout-banner warning" }, children));
          return;
        }
        if (!res) return;

        const isValid = Boolean(res.valid);
        const errors = Array.isArray(res.errors) ? res.errors.filter(Boolean) : [];
        const warnings = Array.isArray(res.warnings) ? res.warnings.filter(Boolean) : [];
        const summaryLines = formatBundlePreviewLines(res);

        previewWrap.appendChild(
          el("div", { class: `callout-banner ${isValid ? "info" : "warning"}` }, [
            el("strong", {
              text: isValid
                ? "Bundle validated — ready to import"
                : `Validation found ${errors.length || 1} issue${errors.length === 1 ? "" : "s"}`,
            }),
            ...summaryLines.map((line) => el("div", { class: "muted-copy", text: line })),
          ])
        );

        if (errors.length > 0) {
          previewWrap.appendChild(
            el("div", { class: "field-group" }, [
              el("span", { class: "section-label", text: `Errors (${errors.length})` }),
              el(
                "ul",
                { class: "criteria-ul form-error" },
                errors.map((e) =>
                  el("li", { text: typeof e === "string" ? e : e.message || JSON.stringify(e) })
                )
              ),
            ])
          );
        }

        if (warnings.length > 0) {
          previewWrap.appendChild(
            el("div", { class: "callout-banner warning" }, [
              el("strong", { text: `Warnings (${warnings.length})` }),
              el(
                "ul",
                { class: "criteria-ul" },
                warnings.map((w) =>
                  el("li", { text: typeof w === "string" ? w : w.message || JSON.stringify(w) })
                )
              ),
            ])
          );
        }
      };

      const validateBtn = el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Validate & Preview",
      });

      validateBtn.addEventListener("click", async () => {
        const raw = jsonTextarea.value.trim();
        if (!raw) {
          showToast("Paste or upload a curriculum bundle JSON first.", "error");
          return;
        }
        let parsed = null;
        try {
          parsed = JSON.parse(raw);
        } catch (parseErr) {
          renderPreviewResult({
            valid: false,
            errors: [`Invalid JSON: ${parseErr.message}`],
            warnings: [],
          });
          importBtn.disabled = true;
          return;
        }

        const normalized = normalizeImportedBundle(parsed);
        applyEnvelopeHints(normalized);

        const assignTo = effectiveScope === "individual" ? "owner" : "none";
        const revRaw = revisionInput.value.trim();
        validateBtn.disabled = true;
        validateBtn.textContent = "Validating…";
        importBtn.disabled = true;
        try {
          const res = await importCurriculumBundle({
            bundle: normalized.bundle,
            scope: effectiveScope,
            ownerUserId: effectiveOwnerId,
            assignTo,
            commit: false,
            expectedRevision: revRaw !== "" ? Number(revRaw) : null,
          });
          const previewCurrentRev =
            res && res.preview
              ? (res.preview.current_revision ?? res.preview.existing_revision)
              : null;
          if (previewCurrentRev != null && !revisionInput.value.trim()) {
            revisionInput.value = String(previewCurrentRev);
          }
          renderPreviewResult(res);
          if (res && res.valid) {
            validatedBundle = normalized.bundle;
            validatedSignature = computeSignature();
            importBtn.disabled = false;
          } else {
            validatedBundle = null;
            validatedSignature = null;
            importBtn.disabled = true;
          }
        } catch (err) {
          renderPreviewResult(null, err);
          showToast((err && err.message) || "Validation failed.", "error");
        } finally {
          validateBtn.disabled = false;
          validateBtn.textContent = "Validate & Preview";
        }
      });

      importBtn.addEventListener("click", async () => {
        if (importBtn.disabled || !validatedBundle || validatedSignature !== computeSignature()) {
          showToast("Run Validate & Preview on the current bundle first.", "error");
          return;
        }
        const revRaw = revisionInput.value.trim();
        const assignTo = effectiveScope === "individual" ? "owner" : "none";
        importBtn.disabled = true;
        importBtn.textContent = "Importing…";
        try {
          const res = await importCurriculumBundle({
            bundle: validatedBundle,
            scope: effectiveScope,
            ownerUserId: effectiveOwnerId,
            assignTo,
            commit: true,
            expectedRevision: revRaw !== "" ? Number(revRaw) : null,
          });
          if (res && res.committed === false) {
            renderPreviewResult(res);
            showToast("Bundle could not be committed; review validation errors.", "error");
            importBtn.textContent = "Import Pack";
            return;
          }
          const packLabel =
            (res && res.pack && (res.pack.name || res.pack.id)) ||
            (validatedBundle && validatedBundle.pack && validatedBundle.pack.id) ||
            "pack";
          const revSuffix = res && res.revision != null ? ` (Rev ${res.revision})` : "";
          showToast(`Imported "${packLabel}"${revSuffix}.`);
          if (typeof onImported === "function") await onImported();

          if (effectiveScope === "shared_db" && res && res.pack) {
            const wasCreate = res.preview && res.preview.action === "create";
            clear(body);
            body.appendChild(
              el("div", { class: "callout-banner info" }, [
                el("strong", { text: `Imported "${packLabel}"${revSuffix}` }),
                el("div", {
                  class: "muted-copy",
                  text: wasCreate
                    ? "Saved to encrypted database storage with 0 active assignments. Choose who should receive this pack now, or manage assignments anytime from Encrypted DB Packs."
                    : "Pack updated cleanly. Existing assignments were preserved.",
                }),
              ])
            );
            body.appendChild(
              el("div", { class: "card-actions-row", style: { marginTop: "12px" } }, [
                el("button", {
                  type: "button",
                  class: "metro-btn accent",
                  text: "Manage assignments →",
                  onClick: () => {
                    close();
                    openDbPackAssignmentsDialog(res.pack, onImported);
                  },
                }),
                el("button", {
                  type: "button",
                  class: "metro-btn subtle",
                  text: "Done",
                  onClick: close,
                }),
              ])
            );
            return;
          }
          close();
        } catch (err) {
          renderPreviewResult(null, err);
          showToast(
            err && err.status === 409
              ? "Revision conflict (409): reload latest revision and re-validate."
              : (err && err.message) || "Could not import pack.",
            "error"
          );
          importBtn.textContent = "Import Pack";
          importBtn.disabled = Boolean(err && err.status === 409);
        }
      });

      if (isLockedIndividual) {
        body.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", { text: `Track owner: ${lockedOwner.name} (#${lockedOwner.id})` }),
            el("div", {
              class: "muted-copy",
              text: `Private individual tracks use pack IDs prefixed with ind-u${lockedOwner.id}- and are automatically assigned only to ${lockedOwner.name}.`,
            }),
          ])
        );
      } else if (isUpdatingIndividual) {
        body.appendChild(
          el("div", { class: "callout-banner info" }, [
            el("strong", {
              text: `Updating private track${initialPack && initialPack.owner_name ? ` (${initialPack.owner_name})` : ""}`,
            }),
            el("div", { class: "muted-copy", text: "Existing owner assignment is preserved." }),
          ])
        );
      } else {
        body.appendChild(
          el("p", {
            class: "muted-copy",
            text: initialPack
              ? "Validate and import an updated bundle revision. Existing assignments are preserved."
              : "Step 1 of 2: Validate and store this pack unassigned in encrypted database storage. Assign it to specific people, manager subtrees, or the entire organization after import.",
          })
        );
      }

      body.appendChild(revisionInput);
      body.appendChild(revisionStatusBadge);

      body.appendChild(
        el("div", { class: "field-group" }, [
          el("label", { class: "field-label", text: "Upload .json bundle file" }),
          fileInput,
        ])
      );

      body.appendChild(
        el("div", { class: "field-group" }, [
          el("label", { class: "field-label", text: "Bundle JSON" }),
          jsonTextarea,
        ])
      );

      body.appendChild(
        el("div", { class: "card-actions-row" }, [
          validateBtn,
          importBtn,
          el("button", {
            type: "button",
            class: "metro-btn subtle",
            text: "Cancel",
            onClick: close,
          }),
        ])
      );

      body.appendChild(previewWrap);
    },
  });
}

function openDbPackAssignmentsDialog(pack, onChanged) {
  const canAssignOrg = Boolean(
    appState.user && (isSuperAdmin(appState.user) || appState.user.can_author_curricula)
  );
  const canTargetPeople = Boolean(
    appState.user && (isSuperAdmin(appState.user) || appState.user.has_reports)
  );

  openDialogModal({
    eyebrow: `DB Pack · ${pack.id}`,
    title: `Assignments — ${pack.name || pack.id}`,
    renderBody: (body) => {
      const listWrap = el("div", { class: "slot-body", style: { padding: "0" } });
      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });

      const targetTypeOpts = [];
      if (canTargetPeople) {
        targetTypeOpts.push(
          el("option", { value: "user", text: "Specific person(s)" }),
          el("option", { value: "subtree", text: "Manager subtree(s)" })
        );
      }
      if (canAssignOrg) {
        targetTypeOpts.push(el("option", { value: "org", text: "Entire organization" }));
      }
      if (targetTypeOpts.length === 0) {
        targetTypeOpts.push(el("option", { value: "org", text: "Entire organization" }));
      }

      const targetTypeSelect = el("select", { class: "metro-select", "aria-label": "Assign to" }, targetTypeOpts);

      // Assignment state tracked live so the picker avoids duplicates
      let assignedOrg = false;
      let assignedUserIds = new Set();
      let assignedSubtreeIds = new Set();

      // Multi-select picker state
      const selectedMap = new Map(); // id -> person object
      let loadedCandidates = [];
      let visibleCandidates = [];
      let highlightedIdx = -1;
      let searchDebounceTimer = null;
      let searchRequestSeq = 0;
      let isSearching = false;

      const searchInput = el("input", {
        type: "search",
        class: "metro-input",
        placeholder: "Filter by name, title, email, or manager…",
        "aria-label": "Search people to assign",
        autocomplete: "off",
      });
      const chipsWrap = el("div", { class: "picker-chips-row", hidden: true });
      const pickerStatusEl = el("div", { class: "muted-copy picker-status" });
      const listboxEl = el("div", {
        class: "picker-listbox",
        role: "listbox",
        "aria-multiselectable": "true",
        tabindex: "0",
      });

      const pickerWrap = el("div", { class: "field-group", hidden: true }, [
        el("label", { class: "field-label", text: "Search & select targets" }),
        searchInput,
        chipsWrap,
        pickerStatusEl,
        listboxEl,
      ]);

      const orgHintEl = el("p", { class: "muted-copy", hidden: true });

      const addBtn = el("button", {
        type: "button",
        class: "metro-btn accent sm",
        text: "Assign",
      });

      const getAssignedSetForMode = () =>
        targetTypeSelect.value === "subtree" ? assignedSubtreeIds : assignedUserIds;

      const updateSubmitButton = () => {
        const mode = targetTypeSelect.value;
        if (mode === "org") {
          orgHintEl.hidden = false;
          if (assignedOrg) {
            orgHintEl.textContent = "This pack is already assigned to the entire organization.";
            addBtn.textContent = "Already assigned to organization";
            addBtn.disabled = true;
          } else {
            orgHintEl.textContent = "Makes this pack visible to every active member in the organization.";
            addBtn.textContent = "Assign to entire organization";
            addBtn.disabled = false;
          }
          return;
        }
        orgHintEl.hidden = true;
        const count = selectedMap.size;
        if (mode === "subtree") {
          addBtn.textContent =
            count === 0
              ? "Select manager subtree(s) to assign"
              : count === 1
                ? "Assign to 1 selected subtree"
                : `Assign to ${count} selected subtrees`;
        } else {
          addBtn.textContent =
            count === 0
              ? "Select people to assign"
              : count === 1
                ? "Assign to 1 selected person"
                : `Assign to ${count} selected people`;
        }
        addBtn.disabled = count === 0;
      };

      const renderSelectedChips = () => {
        clear(chipsWrap);
        if (selectedMap.size === 0) {
          chipsWrap.hidden = true;
          updateSubmitButton();
          return;
        }
        chipsWrap.hidden = false;
        for (const [uid, person] of selectedMap.entries()) {
          const removeBtn = el("button", {
            type: "button",
            class: "picker-chip-remove",
            "aria-label": `Remove ${person.display_name || `Member #${uid}`}`,
            text: "×",
            onClick: () => {
              selectedMap.delete(uid);
              renderSelectedChips();
              renderCandidates();
            },
          });
          chipsWrap.appendChild(
            el("span", { class: "picker-chip" }, [
              el("span", { text: person.display_name || `Member #${uid}` }),
              removeBtn,
            ])
          );
        }
        if (selectedMap.size > 1) {
          chipsWrap.appendChild(
            el("button", {
              type: "button",
              class: "picker-clear-btn",
              text: "Clear all",
              onClick: () => {
                selectedMap.clear();
                renderSelectedChips();
                renderCandidates();
              },
            })
          );
        }
        updateSubmitButton();
      };

      const toggleCandidate = (person) => {
        const uid = Number(person.id);
        const assignedSet = getAssignedSetForMode();
        if (assignedSet.has(uid)) return;
        if (selectedMap.has(uid)) {
          selectedMap.delete(uid);
        } else {
          selectedMap.set(uid, person);
        }
        renderSelectedChips();
        renderCandidates();
      };

      const applyLocalFilter = () => {
        const q = searchInput.value.trim().toLowerCase();
        if (!q) {
          visibleCandidates = loadedCandidates.slice();
        } else {
          visibleCandidates = loadedCandidates.filter((p) => {
            const hay = [p.display_name, p.job_title, p.email, p.manager_name]
              .filter(Boolean)
              .join(" ")
              .toLowerCase();
            return hay.includes(q);
          });
        }
        if (highlightedIdx >= visibleCandidates.length) {
          highlightedIdx = visibleCandidates.length - 1;
        }
      };

      const renderCandidates = () => {
        applyLocalFilter();
        clear(listboxEl);
        const mode = targetTypeSelect.value;
        const assignedSet = getAssignedSetForMode();

        if (isSearching && visibleCandidates.length === 0) {
          pickerStatusEl.textContent = "Searching…";
          listboxEl.appendChild(el("div", { class: "picker-empty muted-copy", text: "Loading…" }));
          return;
        }

        if (visibleCandidates.length === 0) {
          const hasQuery = searchInput.value.trim().length > 0;
          pickerStatusEl.textContent = hasQuery ? "0 matches" : "No eligible targets found";
          listboxEl.appendChild(
            el("div", {
              class: "picker-empty muted-copy",
              text: hasQuery
                ? "No matching people found. Try another name, title, email, or manager."
                : mode === "subtree"
                  ? "No managers with direct reports found in your scope."
                  : "No eligible team members found in your scope.",
            })
          );
          return;
        }

        const selectableCount = visibleCandidates.filter((p) => !assignedSet.has(Number(p.id))).length;
        pickerStatusEl.textContent = `${visibleCandidates.length} shown · ${selectableCount} available${isSearching ? " (updating…)" : ""}`;

        visibleCandidates.forEach((p, idx) => {
          const uid = Number(p.id);
          const alreadyAssigned = assignedSet.has(uid);
          const isSelected = selectedMap.has(uid);
          const isHighlighted = idx === highlightedIdx;

          const checkbox = el("input", {
            type: "checkbox",
            class: "picker-option-check",
            tabindex: "-1",
            checked: alreadyAssigned || isSelected,
            disabled: alreadyAssigned,
          });
          checkbox.checked = alreadyAssigned || isSelected;

          const metaParts = [];
          if (p.job_title) metaParts.push(p.job_title);
          if (p.email) metaParts.push(p.email);
          if (p.manager_name) metaParts.push(`Reports to ${p.manager_name}`);
          if (mode === "subtree") {
            const direct = Number(p.report_count || 0);
            const total = Number(p.subtree_count || direct);
            metaParts.push(
              total > direct
                ? `${total} in subtree (${direct} direct)`
                : `${direct} direct report${direct === 1 ? "" : "s"}`
            );
          }

          const row = el(
            "div",
            {
              class: `picker-option${isSelected ? " is-selected" : ""}${alreadyAssigned ? " is-assigned" : ""}${isHighlighted ? " is-highlighted" : ""}`,
              role: "option",
              "aria-selected": String(isSelected || alreadyAssigned),
              "aria-disabled": String(alreadyAssigned),
              onClick: () => {
                if (alreadyAssigned) return;
                highlightedIdx = idx;
                toggleCandidate(p);
              },
            },
            [
              checkbox,
              el("div", { class: "picker-option-body" }, [
                el("div", { class: "picker-option-name", text: p.display_name || `Member #${uid}` }),
                metaParts.length > 0
                  ? el("div", { class: "picker-option-meta muted-copy", text: metaParts.join(" · ") })
                  : null,
              ]),
              alreadyAssigned
                ? el("span", { class: "badge subtle", text: "Already assigned" })
                : null,
            ]
          );
          listboxEl.appendChild(row);
          if (isHighlighted && typeof row.scrollIntoView === "function") {
            row.scrollIntoView({ block: "nearest" });
          }
        });
      };

      const fetchCandidates = async (query) => {
        if (!canTargetPeople || targetTypeSelect.value === "org") return;
        const seq = ++searchRequestSeq;
        isSearching = true;
        renderCandidates();
        try {
          const res = await searchPeople({
            scope: "subtree",
            query: query || "",
            limit: 100,
            assignableOnly: true,
            managersOnly: targetTypeSelect.value === "subtree",
          });
          if (seq !== searchRequestSeq) return;
          loadedCandidates = Array.isArray(res && res.people) ? res.people : [];
        } catch {
          if (seq !== searchRequestSeq) return;
        } finally {
          if (seq === searchRequestSeq) {
            isSearching = false;
            renderCandidates();
          }
        }
      };

      const scheduleSearch = () => {
        if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
        renderCandidates();
        searchDebounceTimer = setTimeout(() => {
          fetchCandidates(searchInput.value.trim());
        }, 180);
      };

      const moveHighlight = (delta) => {
        if (visibleCandidates.length === 0) return;
        const assignedSet = getAssignedSetForMode();
        const len = visibleCandidates.length;
        let next = highlightedIdx;
        for (let step = 0; step < len; step += 1) {
          next = next < 0 ? (delta > 0 ? 0 : len - 1) : (next + delta + len) % len;
          if (!assignedSet.has(Number(visibleCandidates[next].id))) {
            highlightedIdx = next;
            renderCandidates();
            return;
          }
        }
      };

      const handlePickerKeydown = (evt) => {
        if (evt.key === "ArrowDown") {
          evt.preventDefault();
          moveHighlight(1);
        } else if (evt.key === "ArrowUp") {
          evt.preventDefault();
          moveHighlight(-1);
        } else if (evt.key === "Enter" || (evt.key === " " && evt.target === listboxEl)) {
          if (highlightedIdx >= 0 && visibleCandidates[highlightedIdx]) {
            evt.preventDefault();
            toggleCandidate(visibleCandidates[highlightedIdx]);
          }
        } else if (evt.key === "Escape") {
          if (searchInput.value.trim()) {
            evt.preventDefault();
            evt.stopPropagation();
            searchInput.value = "";
            highlightedIdx = -1;
            fetchCandidates("");
          }
        }
      };

      searchInput.addEventListener("input", scheduleSearch);
      searchInput.addEventListener("keydown", handlePickerKeydown);
      listboxEl.addEventListener("keydown", handlePickerKeydown);

      const syncTargetMode = () => {
        const mode = targetTypeSelect.value;
        errEl.hidden = true;
        selectedMap.clear();
        highlightedIdx = -1;
        searchInput.value = "";
        pickerWrap.hidden = mode === "org";
        if (mode === "subtree") {
          searchInput.placeholder = "Filter managers by name, title, or email…";
        } else {
          searchInput.placeholder = "Filter by name, title, email, or manager…";
        }
        renderSelectedChips();
        updateSubmitButton();
        if (mode !== "org") {
          loadedCandidates = [];
          fetchCandidates("");
        }
      };

      targetTypeSelect.addEventListener("change", syncTargetMode);

      const loadAssignments = async () => {
        clear(listWrap);
        listWrap.appendChild(el("p", { class: "muted-copy", text: "Loading assignments…" }));
        try {
          const res = await fetchCurriculumAssignments({ packId: pack.id });
          const rows = (Array.isArray(res && res.assignments) ? res.assignments : []).filter(
            (a) => !a.revoked_at
          );
          assignedOrg = false;
          assignedUserIds = new Set();
          assignedSubtreeIds = new Set();
          for (const a of rows) {
            if (a.target_type === "org") {
              assignedOrg = true;
            } else if (a.target_type === "user" && a.target_user_id != null) {
              assignedUserIds.add(Number(a.target_user_id));
              selectedMap.delete(Number(a.target_user_id));
            } else if (a.target_type === "subtree" && a.target_user_id != null) {
              assignedSubtreeIds.add(Number(a.target_user_id));
              selectedMap.delete(Number(a.target_user_id));
            }
          }

          clear(listWrap);
          if (rows.length === 0) {
            listWrap.appendChild(
              el("p", {
                class: "muted-copy",
                text: "Not assigned yet (0 active assignments). Choose an assignment target below.",
              })
            );
          } else {
            rows.forEach((a) => {
              const targetDesc =
                a.target_type === "org"
                  ? "Entire organization"
                  : a.target_type === "subtree"
                    ? `Subtree: ${a.target_user_name || `Member #${a.target_user_id}`}`
                    : `Person: ${a.target_user_name || `Member #${a.target_user_id}`}`;
              listWrap.appendChild(
                el(
                  "div",
                  {
                    class: "metro-list-item",
                    style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "10px" },
                  },
                  [
                    el("div", {}, [
                      el("strong", { text: targetDesc }),
                      a.created_at
                        ? el("div", {
                            class: "muted-copy",
                            style: { fontSize: "12px" },
                            text: `Assigned ${formatDate(a.created_at)}`,
                          })
                        : null,
                    ]),
                    el("button", {
                      type: "button",
                      class: "metro-btn danger sm",
                      text: "Remove",
                      onClick: async (evt) => {
                        const b = evt.currentTarget;
                        b.disabled = true;
                        try {
                          await revokeCurriculumAssignment(a.id);
                          showToast("Assignment removed.");
                          await loadAssignments();
                          if (typeof onChanged === "function") await onChanged();
                        } catch (err) {
                          b.disabled = false;
                          showToast((err && err.message) || "Could not remove assignment.", "error");
                        }
                      },
                    }),
                  ]
                )
              );
            });
          }
          renderSelectedChips();
          renderCandidates();
          updateSubmitButton();
        } catch (err) {
          clear(listWrap);
          listWrap.appendChild(
            el("p", { class: "form-error", text: (err && err.message) || "Could not load assignments." })
          );
        }
      };

      addBtn.addEventListener("click", async () => {
        if (addBtn.disabled) return;
        errEl.hidden = true;
        const targetType = targetTypeSelect.value;
        const selectedIds = Array.from(selectedMap.keys());
        if (targetType !== "org" && selectedIds.length === 0) {
          errEl.textContent = "Select at least one person or manager subtree first.";
          errEl.hidden = false;
          return;
        }
        addBtn.disabled = true;
        try {
          if (targetType === "org") {
            await createCurriculumAssignment({
              packId: pack.id,
              targetType: "org",
            });
            showToast("Assigned to entire organization.");
          } else {
            await createCurriculumAssignment({
              packId: pack.id,
              targetType,
              targetUserIds: selectedIds,
            });
            const noun =
              targetType === "subtree"
                ? selectedIds.length === 1
                  ? "manager subtree"
                  : "manager subtrees"
                : selectedIds.length === 1
                  ? "person"
                  : "people";
            showToast(`Assigned to ${selectedIds.length} ${noun}.`);
          }
          selectedMap.clear();
          await loadAssignments();
          if (typeof onChanged === "function") await onChanged();
        } catch (err) {
          errEl.textContent = (err && err.message) || "Could not save assignment.";
          errEl.hidden = false;
          updateSubmitButton();
        }
      });

      body.appendChild(el("span", { class: "section-label", text: "Active assignments" }));
      body.appendChild(listWrap);
      body.appendChild(
        el("div", { class: "field-group", style: { marginTop: "12px" } }, [
          el("label", { class: "field-label", text: "Assign to" }),
          targetTypeSelect,
        ])
      );
      body.appendChild(orgHintEl);
      body.appendChild(pickerWrap);
      body.appendChild(errEl);
      body.appendChild(el("div", { class: "card-actions-row" }, [addBtn]));

      syncTargetMode();
      loadAssignments();
    },
  });
}

export function renderDbPacksSection({ dbPacks = [], onRefresh } = {}) {
  const list = Array.isArray(dbPacks) ? dbPacks : [];
  const listBody = el("div", { class: "slot-body" });

  if (list.length === 0) {
    listBody.appendChild(
      el("p", {
        class: "muted-copy",
        text: "No encrypted database packs stored yet. Import a JSON bundle exported by WorkCurriculumBuilder or tailor a skill from a team member’s profile to create a private individual track.",
      })
    );
  } else {
    for (const pack of list) {
      const isIndiv = pack.scope === "individual" || Boolean(pack.is_individual);
      const rev = pack.revision != null ? pack.revision : 1;
      const metaBits = [pack.id || "db-pack"];
      if (pack.version) metaBits.push(`v${pack.version}`);
      if (pack.domain_count != null) {
        metaBits.push(`${pack.domain_count} domain${pack.domain_count === 1 ? "" : "s"}`);
      }
      if (pack.skill_count != null) {
        metaBits.push(`${pack.skill_count} skill${pack.skill_count === 1 ? "" : "s"}`);
      }
      if (isIndiv) {
        metaBits.push(
          pack.owner_name
            ? `Owner: ${pack.owner_name}`
            : pack.owner_user_id != null
              ? `Owner #${pack.owner_user_id}`
              : "Individual track"
        );
      }
      if (pack.updated_at) {
        metaBits.push(`Updated ${formatDate(pack.updated_at)}`);
      }

      const toggleBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: pack.disabled ? "Enable" : "Disable",
        onClick: async () => {
          toggleBtn.disabled = true;
          try {
            await apiFetch(`/api/curricula/db-packs/${encodeURIComponent(pack.id)}`, {
              method: "PUT",
              body: { expected_revision: rev, disabled: !pack.disabled },
            });
            showToast(pack.disabled ? `Enabled "${pack.name || pack.id}".` : `Disabled "${pack.name || pack.id}".`);
            if (typeof onRefresh === "function") await onRefresh();
          } catch (err) {
            toggleBtn.disabled = false;
            showToast((err && err.message) || "Could not update DB pack.", "error");
          }
        },
      });

      const assignBtn = !isIndiv
        ? el("button", {
            type: "button",
            class: "metro-btn subtle sm",
            text: "Assignments",
            onClick: () => openDbPackAssignmentsDialog(pack, onRefresh),
          })
        : null;

      const updateBtn = el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        text: "Update bundle",
        onClick: () =>
          openBundleImportDialog({
            dbPacks: list,
            initialPack: pack,
            onImported: onRefresh,
          }),
      });

      const deleteBtn = el("button", {
        type: "button",
        class: "metro-btn danger sm",
        text: "Delete",
        onClick: () => {
          confirmActionDialog({
            eyebrow: "Delete DB Pack",
            title: `Delete "${pack.name || pack.id}"?`,
            message:
              "This removes the stored pack definition and assignments. Existing endorsement history in the ledger is preserved.",
            confirmLabel: "Delete pack",
            danger: true,
            onConfirm: async () => {
              await apiFetch(
                `/api/curricula/db-packs/${encodeURIComponent(pack.id)}?expected_revision=${encodeURIComponent(rev)}`,
                { method: "DELETE" }
              );
              showToast(`Deleted "${pack.name || pack.id}".`);
              if (typeof onRefresh === "function") await onRefresh();
            },
          });
        },
      });

      listBody.appendChild(
        el("div", { class: "metro-list-item pack-card-wrap" }, [
          el("div", { class: "pack-card-header" }, [
            el("div", { style: { flex: "1 1 260px" } }, [
              el("div", { class: "chip-list", style: { alignItems: "center" } }, [
                el("strong", { text: pack.name || pack.id }),
                isIndiv
                  ? buildPrivateTrackChip({ label: "Individual" })
                  : el("span", { class: "badge accent", text: "DB Pack" }),
                !isIndiv && pack.active_assignment_count != null
                  ? el("span", {
                      class: "badge subtle tabular",
                      text:
                        pack.active_assignment_count === 0
                          ? "Unassigned"
                          : `${pack.active_assignment_count} assigned`,
                    })
                  : null,
                el("span", { class: "badge subtle tabular", text: `Rev ${rev}` }),
                pack.disabled ? el("span", { class: "badge subtle", text: "Disabled" }) : null,
              ]),
              el("div", { class: "muted-copy", text: metaBits.join(" · ") }),
              pack.description
                ? el("div", { class: "muted-copy", text: pack.description })
                : null,
            ]),
            el("div", { class: "pack-actions-bar" }, [assignBtn, toggleBtn, updateBtn, deleteBtn]),
          ]),
        ])
      );
    }
  }

  return el("div", { class: "metro-slot" }, [
    el("div", { class: "slot-header" }, [
      el("div", { class: "slot-title-group" }, [
        el("span", { class: "eyebrow", text: "Encrypted Database Storage" }),
        el("h3", { class: "slot-title", text: "Encrypted DB Packs & Bundle Import" }),
      ]),
      el("div", { class: "card-actions-row" }, [
        el("button", {
          type: "button",
          class: "metro-btn accent sm",
          text: "+ Import Bundle",
          onClick: () => openBundleImportDialog({ dbPacks: list, onImported: onRefresh }),
        }),
      ]),
    ]),
    listBody,
  ]);
}
