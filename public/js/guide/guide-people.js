/**
 * WorkCurriculum — Super Admin: Directory & Visibility Grants (People CRUD, CSV Import, Grants, Archive/Purge)
 */

import { apiFetch } from "../api.js?v=47";
import { formatDate } from "../constants.js?v=47";
import { appState, userDisplayName } from "../state.js?v=47";
import { clear, confirmActionDialog, el, openDialogModal, showToast } from "../ui-kit.js?v=47";

const SVG_NS = "http://www.w3.org/2000/svg";

function dirIcon(name) {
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
  } else if (name === "restore") {
    add("path", { d: "M21 12a9 9 0 1 1-3-6.7L21 8" });
    add("path", { d: "M21 3v5h-5" });
  }
  return svg;
}

function dirIconBtn({ icon, label, danger = false, onClick }) {
  const btn = el("button", {
    type: "button",
    class: `icon-action-btn${danger ? " danger" : ""}`,
    title: label,
    "aria-label": label,
    onClick,
  });
  btn.appendChild(dirIcon(icon));
  return btn;
}

export function confirmDeletePerson(user, onDeleted) {
  const name = userDisplayName(user);
  confirmActionDialog({
    eyebrow: "Archive user",
    title: `Archive ${name}?`,
    message: `${name} will be signed out and hidden from active teams, while all sign-off history stays intact. You can restore them or permanently purge their records later from Archived users.`,
    confirmLabel: "Archive user",
    danger: true,
    onConfirm: async () => {
      await apiFetch(`/api/admin/users/${encodeURIComponent(user.id)}`, { method: "DELETE" });
      showToast(`Archived ${name}.`);
      if (typeof onDeleted === "function") await onDeleted();
    },
  });
}

export async function restorePerson(user, onRestored) {
  const name = userDisplayName(user);
  await apiFetch(`/api/admin/users/${encodeURIComponent(user.id)}/restore`, { method: "POST" });
  showToast(`Restored ${name}.`);
  if (typeof onRestored === "function") await onRestored();
}

export function confirmPurgePerson(user, onPurged) {
  const name = userDisplayName(user) || `User #${user.id}`;
  openDialogModal({
    eyebrow: "Permanent deletion",
    title: `Permanently purge ${name}?`,
    renderBody: (body, close) => {
      const confirmInput = el("input", {
        id: "purgeConfirmInput",
        type: "text",
        class: "metro-input",
        placeholder: 'Type PURGE to confirm',
        autocomplete: "off",
      });
      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
      const purgeBtn = el("button", {
        type: "button",
        class: "metro-btn danger",
        disabled: true,
        text: "Permanently purge",
      });
      const cancelBtn = el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Cancel",
        onClick: close,
      });

      confirmInput.addEventListener("input", () => {
        const val = confirmInput.value.trim();
        purgeBtn.disabled = val !== "PURGE" && val.toLowerCase() !== name.toLowerCase();
      });

      purgeBtn.addEventListener("click", async () => {
        if (purgeBtn.disabled) return;
        errEl.hidden = true;
        purgeBtn.disabled = true;
        cancelBtn.disabled = true;
        purgeBtn.textContent = "Purging…";
        try {
          await apiFetch(`/api/admin/users/${encodeURIComponent(user.id)}/purge`, {
            method: "POST",
          });
          showToast(`Permanently purged ${name}. Coworkers' earned mastery is preserved as "Former member".`);
          close();
          if (typeof onPurged === "function") await onPurged();
        } catch (err) {
          errEl.textContent = err.message || "Could not purge user.";
          errEl.hidden = false;
          purgeBtn.disabled = false;
          cancelBtn.disabled = false;
          purgeBtn.textContent = "Permanently purge";
        }
      });

      body.appendChild(
        el("div", { class: "slot-body", style: { padding: "0" } }, [
          el("div", { class: "callout-banner warning" }, [
            el("strong", { text: "This action cannot be undone." }),
            el("span", {
              class: "muted-copy",
              text: `Purging ${name} permanently deletes their own progress, sessions, credentials, and sign-off requests.`,
            }),
          ]),
          el("p", {
            class: "muted-copy",
            text: `Any sign-offs ${name} previously gave to coworkers are kept intact and anonymized as "Former member", so nobody loses earned mastery or breaks 2-peer quorum.`,
          }),
          el("div", { class: "field-group" }, [
            el("label", {
              class: "field-label",
              for: "purgeConfirmInput",
              text: `Step 2: Type PURGE (or "${name}") to confirm`,
            }),
            confirmInput,
          ]),
          errEl,
          el("div", { class: "card-actions-row", style: { justifyContent: "flex-end" } }, [
            cancelBtn,
            purgeBtn,
          ]),
        ])
      );
      requestAnimationFrame(() => confirmInput.focus());
    },
  });
}

export function openPersonDialog(user, activeUsers = [], onSaved) {
  const isEdit = Boolean(user);
  const existingName = userDisplayName(user);

  const nameInput = el("input", {
    id: "personNameInput",
    type: "text",
    class: "metro-input",
    value: existingName,
    maxlength: "120",
    autocomplete: "off",
    placeholder: "e.g., Priya Shah",
  });
  const emailInput = el("input", {
    id: "personEmailInput",
    type: "email",
    class: "metro-input",
    value: (user && user.email) || "",
    maxlength: "160",
    autocomplete: "off",
    placeholder: "priya@company.com (optional)",
  });
  const titleInput = el("input", {
    id: "personTitleInput",
    type: "text",
    class: "metro-input",
    value: (user && user.job_title) || "",
    maxlength: "120",
    autocomplete: "off",
    placeholder: "e.g., Security Analyst",
  });

  const managerCandidates = (activeUsers || []).filter(
    (u) => !u.archived_at && (!isEdit || Number(u.id) !== Number(user.id))
  );
  const managerSelect = el(
    "select",
    {
      id: "personManagerSelect",
      class: "metro-select",
      value: user && user.manager_id != null ? String(user.manager_id) : "",
    },
    [
      el("option", { value: "", text: "No manager (top-level)" }),
      ...managerCandidates.map((m) =>
        el("option", {
          value: String(m.id),
          text: `${userDisplayName(m)}${m.job_title ? ` — ${m.job_title}` : ""}`,
        })
      ),
    ]
  );

  const superAdminCb = el("input", {
    id: "personSuperAdminCb",
    type: "checkbox",
    checked: Boolean(user && user.is_super_admin),
  });
  const authorCb = el("input", {
    id: "personAuthorCb",
    type: "checkbox",
    checked: Boolean(user && user.can_author_curricula),
  });

  const usernameInput = el("input", {
    id: "personUsernameInput",
    type: "text",
    class: "metro-input",
    value: (user && user.username) || "",
    maxlength: "64",
    autocomplete: "off",
    placeholder: isEdit ? "Leave blank to keep existing" : "Optional local username",
  });
  const passwordInput = el("input", {
    id: "personPasswordInput",
    type: "password",
    class: "metro-input",
    autocomplete: "new-password",
    placeholder: isEdit ? "Leave blank to keep existing password" : "Optional local password (12+ chars)",
  });

  const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
  const submitBtn = el("button", {
    type: "submit",
    class: "metro-btn accent",
    text: isEdit ? "Save changes" : "Add person",
  });

  openDialogModal({
    eyebrow: isEdit ? `Directory · #${user.id}` : "Directory",
    title: isEdit ? `Edit ${existingName}` : "Add person",
    renderBody: (body, close) => {
      const form = el(
        "form",
        {
          class: "slot-body",
          style: { padding: "0" },
          onSubmit: async (evt) => {
            evt.preventDefault();
            if (submitBtn.disabled) return;
            errEl.hidden = true;

            const display_name = nameInput.value.trim();
            if (!display_name) {
              errEl.textContent = "Please enter a name.";
              errEl.hidden = false;
              nameInput.focus();
              return;
            }

            const username = usernameInput.value.trim();
            const password = passwordInput.value;
            if (password && password.length < 12) {
              errEl.textContent = "Local password must be at least 12 characters.";
              errEl.hidden = false;
              passwordInput.focus();
              return;
            }
            if (!isEdit && password && !username) {
              errEl.textContent = "Enter a username when setting a local password.";
              errEl.hidden = false;
              usernameInput.focus();
              return;
            }

            const payload = {
              display_name,
              email: emailInput.value.trim() || null,
              job_title: titleInput.value.trim(),
              manager_id: managerSelect.value ? Number(managerSelect.value) : null,
              is_super_admin: Boolean(superAdminCb.checked),
              can_author_curricula: Boolean(authorCb.checked),
            };
            if (username) payload.username = username;
            if (password) payload.password = password;

            submitBtn.disabled = true;
            submitBtn.textContent = isEdit ? "Saving…" : "Adding…";
            try {
              if (isEdit) {
                await apiFetch(`/api/admin/users/${encodeURIComponent(user.id)}`, {
                  method: "PUT",
                  body: payload,
                });
                showToast(`Updated ${display_name}.`);
              } else {
                await apiFetch("/api/admin/users", {
                  method: "POST",
                  body: payload,
                });
                showToast(`Added ${display_name}.`);
              }
              close();
              if (typeof onSaved === "function") await onSaved();
            } catch (err) {
              errEl.textContent = err.message || "Could not save person.";
              errEl.hidden = false;
              submitBtn.disabled = false;
              submitBtn.textContent = isEdit ? "Save changes" : "Add person";
            }
          },
        },
        [
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personNameInput", text: "Display name" }),
            nameInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personEmailInput", text: "Email" }),
            emailInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personTitleInput", text: "Job title" }),
            titleInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personManagerSelect", text: "Manager" }),
            managerSelect,
          ]),
          el("div", { class: "field-group" }, [
            el("span", { class: "field-label", text: "Capabilities" }),
            el("label", { class: "checkbox-row" }, [
              superAdminCb,
              el("span", { text: "Org Admin (directory, grants, audit, backups & full visibility)" }),
            ]),
            el("label", { class: "checkbox-row" }, [
              authorCb,
              el("span", { text: "Curriculum author (edit/sync packs; zero people visibility)" }),
            ]),
          ]),
          el("details", { class: "dir-creds-details", open: !isEdit && !appState.oidcEnabled }, [
            el("summary", {
              class: "field-label half-step-summary",
              text: isEdit ? "Reset local credentials (optional)" : "Local credentials (optional if using SSO)",
            }),
            el("div", { class: "slot-body", style: { padding: "10px 0 0" } }, [
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "personUsernameInput", text: "Username" }),
                usernameInput,
              ]),
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "personPasswordInput", text: "Password" }),
                passwordInput,
              ]),
            ]),
          ]),
          errEl,
          submitBtn,
        ]
      );
      body.appendChild(form);
      requestAnimationFrame(() => nameInput.focus());
    },
  });
}

function openCsvImportDialog(onImported) {
  openDialogModal({
    eyebrow: "Directory · Bulk import",
    title: "Import people from CSV",
    renderBody: (body, close) => {
      const textarea = el("textarea", {
        id: "csvImportTextarea",
        class: "metro-input",
        rows: "8",
        placeholder:
          "display_name,email,job_title,manager_email\nDana Lee,dana@company.com,Engineering Manager,\nPriya Shah,priya@company.com,Security Analyst,dana@company.com",
      });
      const fileInput = el("input", {
        type: "file",
        accept: ".csv,text/csv",
        class: "metro-input",
      });
      fileInput.addEventListener("change", () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
          textarea.value = String(reader.result || "");
        };
        reader.readAsText(file);
      });

      const resultBox = el("div", { hidden: true });
      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
      const importBtn = el("button", {
        type: "button",
        class: "metro-btn accent",
        text: "Import CSV",
      });

      importBtn.addEventListener("click", async () => {
        if (importBtn.disabled) return;
        errEl.hidden = true;
        resultBox.hidden = true;
        const csv_text = textarea.value.trim();
        if (!csv_text) {
          errEl.textContent = "Paste CSV rows or select a .csv file first.";
          errEl.hidden = false;
          return;
        }
        importBtn.disabled = true;
        importBtn.textContent = "Importing…";
        try {
          const res = await apiFetch("/api/admin/users/import-csv", {
            method: "POST",
            body: { csv_text },
          });
          const created = Number(res.created || 0);
          const updated = Number(res.updated || 0);
          const skipped = Number(res.skipped || 0);
          const errors = Array.isArray(res.errors) ? res.errors : [];
          showToast(`Imported CSV: ${created} created, ${updated} updated.`);
          if (typeof onImported === "function") await onImported();
          if (errors.length === 0) {
            close();
            return;
          }
          clear(resultBox);
          resultBox.hidden = false;
          resultBox.appendChild(
            el("div", { class: "callout-banner warning" }, [
              el("strong", {
                text: `Completed (${created} created, ${updated} updated, ${skipped} skipped) with ${errors.length} warning${errors.length === 1 ? "" : "s"}`,
              }),
              el(
                "ul",
                { class: "criteria-ul" },
                errors.slice(0, 10).map((e) => el("li", { text: typeof e === "string" ? e : JSON.stringify(e) }))
              ),
            ])
          );
        } catch (err) {
          errEl.textContent = err.message || "CSV import failed.";
          errEl.hidden = false;
        } finally {
          importBtn.disabled = false;
          importBtn.textContent = "Import CSV";
        }
      });

      body.appendChild(
        el("div", { class: "slot-body", style: { padding: "0" } }, [
          el("p", {
            class: "muted-copy",
            text: "Columns: display_name, email, job_title, manager_email (optional: is_super_admin, can_author_curricula). Existing emails are updated cleanly without overwriting omitted capability flags.",
          }),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", text: "Load .csv file (optional)" }),
            fileInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "csvImportTextarea", text: "CSV content" }),
            textarea,
          ]),
          errEl,
          resultBox,
          el("div", { class: "card-actions-row", style: { justifyContent: "flex-end" } }, [
            el("button", { type: "button", class: "metro-btn subtle", text: "Close", onClick: close }),
            importBtn,
          ]),
        ])
      );
      requestAnimationFrame(() => textarea.focus());
    },
  });
}

function openAddGrantDialog(activeUsers, onSaved) {
  openDialogModal({
    eyebrow: "Visibility grants",
    title: "Add expiring visibility grant",
    renderBody: (body, close) => {
      const options = () =>
        activeUsers.map((u) =>
          el("option", {
            value: String(u.id),
            text: `${userDisplayName(u)}${u.job_title ? ` — ${u.job_title}` : ""}`,
          })
        );

      const viewerSelect = el("select", { id: "grantViewerSelect", class: "metro-select" }, options());
      const subjectSelect = el("select", { id: "grantSubjectSelect", class: "metro-select" }, options());
      if (activeUsers.length > 1) subjectSelect.value = String(activeUsers[1].id);

      const subtreeCb = el("input", {
        id: "grantSubtreeCb",
        type: "checkbox",
        checked: true,
      });
      const daysSelect = el("select", { id: "grantDaysSelect", class: "metro-select", value: "90" }, [
        el("option", { value: "30", text: "30 days" }),
        el("option", { value: "90", text: "90 days" }),
        el("option", { value: "180", text: "180 days" }),
        el("option", { value: "365", text: "1 year" }),
      ]);

      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
      const submitBtn = el("button", {
        type: "submit",
        class: "metro-btn accent",
        text: "Grant visibility",
      });

      const form = el(
        "form",
        {
          class: "slot-body",
          style: { padding: "0" },
          onSubmit: async (evt) => {
            evt.preventDefault();
            if (submitBtn.disabled) return;
            errEl.hidden = true;
            if (!viewerSelect.value || !subjectSelect.value) {
              errEl.textContent = "Select both a viewer and a subject.";
              errEl.hidden = false;
              return;
            }
            submitBtn.disabled = true;
            submitBtn.textContent = "Saving…";
            try {
              await apiFetch("/api/admin/visibility-grants", {
                method: "POST",
                body: {
                  viewer_id: Number(viewerSelect.value),
                  subject_root_id: Number(subjectSelect.value),
                  include_subtree: Boolean(subtreeCb.checked),
                  expires_days: Number(daysSelect.value),
                },
              });
              showToast("Visibility grant created.");
              close();
              if (typeof onSaved === "function") await onSaved();
            } catch (err) {
              errEl.textContent = err.message || "Could not create visibility grant.";
              errEl.hidden = false;
              submitBtn.disabled = false;
              submitBtn.textContent = "Grant visibility";
            }
          },
        },
        [
          el("p", {
            class: "muted-copy",
            text: "Grant temporary downward visibility for dotted-line managers, cross-team leads, or mentors. Grants expire automatically and are logged.",
          }),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "grantViewerSelect", text: "Viewer" }),
            viewerSelect,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "grantSubjectSelect", text: "Can view" }),
            subjectSelect,
          ]),
          el("label", { class: "checkbox-row" }, [
            subtreeCb,
            el("span", { text: "Include reporting subtree beneath this person" }),
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "grantDaysSelect", text: "Expires in" }),
            daysSelect,
          ]),
          errEl,
          submitBtn,
        ]
      );

      body.appendChild(form);
    },
  });
}

let directoryLoadSeq = 0;

export async function renderDirectoryAndGrantsTab(container, { onRefreshHub } = {}) {
  const reqId = ++directoryLoadSeq;
  clear(container);
  container.appendChild(el("p", { class: "muted-copy", text: "Loading directory\u2026" }));

  const [usersRes, grantsRes] = await Promise.all([
    apiFetch("/api/admin/users"),
    apiFetch("/api/admin/visibility-grants").catch(() => ({ grants: [] })),
  ]);
  if (reqId !== directoryLoadSeq) return;

  const allUsers = Array.isArray(usersRes.users) ? usersRes.users : [];
  appState.adminUsers = allUsers;
  const grants = Array.isArray(grantsRes.grants) ? grantsRes.grants : [];

  const activeUsers = allUsers
    .filter((u) => !u.archived_at)
    .sort((a, b) => userDisplayName(a).localeCompare(userDisplayName(b)));
  const archivedUsers = allUsers
    .filter((u) => Boolean(u.archived_at))
    .sort((a, b) => userDisplayName(a).localeCompare(userDisplayName(b)));
  const userById = new Map(allUsers.map((u) => [Number(u.id), u]));

  let searchQuery = "";

  const reload = () => renderDirectoryAndGrantsTab(container, { onRefreshHub });

  function draw() {
    clear(container);

    const q = searchQuery.trim().toLowerCase();
    const filteredActive = activeUsers.filter((u) => {
      if (!q) return true;
      return (
        userDisplayName(u).toLowerCase().includes(q) ||
        String(u.email || "").toLowerCase().includes(q) ||
        String(u.job_title || "").toLowerCase().includes(q)
      );
    });

    // Section 1: Active People Directory (update table body in place on filter input)
    const dirTableContainer = el("div", {});

    const renderDirTable = () => {
      clear(dirTableContainer);
      const q = searchQuery.trim().toLowerCase();
      const filtered = activeUsers.filter((u) => {
        if (!q) return true;
        return (
          userDisplayName(u).toLowerCase().includes(q) ||
          String(u.email || "").toLowerCase().includes(q) ||
          String(u.job_title || "").toLowerCase().includes(q)
        );
      });
      if (filtered.length === 0) {
        dirTableContainer.appendChild(
          el("div", { class: "slot-body" }, [
            el("p", { class: "muted-copy", text: "No matching people found." }),
          ])
        );
        return;
      }
      const rows = filtered.map((u) => {
        const name = userDisplayName(u);
        const isSelf = appState.user && Number(u.id) === Number(appState.user.id);
        const mgr = u.manager_id != null ? userById.get(Number(u.manager_id)) : null;

        const capChips = [
          u.is_super_admin ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
          u.can_author_curricula ? el("span", { class: "badge info", text: "Author" }) : null,
        ].filter(Boolean);

        const ssoLinked = Boolean(u.sso_linked || u.entra_linked);
        const ssoProvNames = Array.isArray(u.sso_providers) && u.sso_providers.length
          ? u.sso_providers
              .map((p) => (p === "entra" ? "Microsoft" : p === "google" ? "Google" : "OIDC"))
              .join(", ")
          : "";
        const authChips = [
          ssoLinked
            ? el("span", {
                class: "badge subtle",
                text: "SSO",
                title: ssoProvNames ? `Linked SSO: ${ssoProvNames}` : "SSO linked",
              })
            : null,
          u.has_local_credentials ? el("span", { class: "badge subtle", text: "Local" }) : null,
          u.totp_enabled ? el("span", { class: "badge success", text: "2FA" }) : null,
        ].filter(Boolean);

        return el("tr", {}, [
          el("td", {}, [
            el("strong", { text: name }),
            isSelf ? el("span", { class: "badge info", style: { marginLeft: "6px" }, text: "You" }) : null,
            u.email ? el("div", { class: "muted-copy", style: { fontSize: "12px" }, text: u.email }) : null,
          ]),
          el("td", { class: "muted-copy", text: u.job_title || "—" }),
          el("td", { class: "muted-copy", text: mgr ? userDisplayName(mgr) : "—" }),
          el("td", {}, [
            capChips.length > 0
              ? el("div", { class: "chip-list" }, capChips)
              : el("span", { class: "muted-copy", text: "—" }),
          ]),
          el("td", {}, [
            authChips.length > 0
              ? el("div", { class: "chip-list" }, authChips)
              : el("span", { class: "muted-copy", text: "—" }),
          ]),
          el("td", { style: { textAlign: "right", whiteSpace: "nowrap" } }, [
            el("div", { class: "pack-actions-bar", style: { justifyContent: "flex-end" } }, [
              dirIconBtn({
                icon: "pencil",
                label: `Edit ${name}`,
                onClick: () => openPersonDialog(u, activeUsers, reload),
              }),
              !isSelf
                ? dirIconBtn({
                    icon: "trash",
                    label: `Archive ${name}`,
                    danger: true,
                    onClick: () => confirmDeletePerson(u, reload),
                  })
                : null,
            ]),
          ]),
        ]);
      });

      dirTableContainer.appendChild(
        el("div", { class: "data-table-wrap" }, [
          el("table", { class: "data-table" }, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "Name" }),
                el("th", { text: "Title" }),
                el("th", { text: "Manager" }),
                el("th", { text: "Capabilities" }),
                el("th", { text: "Sign-in" }),
                el("th", { style: { textAlign: "right" }, text: "Actions" }),
              ]),
            ]),
            el("tbody", {}, rows),
          ]),
        ])
      );
    };

    const searchInput = el("input", {
      type: "search",
      class: "metro-input",
      style: { maxWidth: "260px" },
      placeholder: "Filter directory…",
      value: searchQuery,
      "aria-label": "Filter directory",
    });
    searchInput.addEventListener("input", () => {
      searchQuery = searchInput.value;
      renderDirTable();
    });

    renderDirTable();

    container.appendChild(
      el("section", { class: "metro-slot" }, [
        el("div", { class: "slot-header" }, [
          el("div", { class: "slot-title-group" }, [
            el("span", { class: "eyebrow", text: "Org Directory" }),
            el("h3", { class: "slot-title", text: `People (${activeUsers.length})` }),
          ]),
          el("div", { class: "card-actions-row" }, [
            searchInput,
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Import CSV",
              onClick: () => openCsvImportDialog(reload),
            }),
            el("button", {
              type: "button",
              class: "metro-btn accent sm",
              text: "+ Add person",
              onClick: () => openPersonDialog(null, activeUsers, reload),
            }),
          ]),
        ]),
        dirTableContainer,
      ])
    );

    // Section 2: Visibility Grants
    const activeGrants = grants.filter((g) => g.active !== false && !g.revoked_at);
    container.appendChild(
      el("section", { class: "metro-slot" }, [
        el("div", { class: "slot-header" }, [
          el("div", { class: "slot-title-group" }, [
            el("span", { class: "eyebrow", text: "Dotted-Line Access" }),
            el("h3", { class: "slot-title", text: `Visibility grants (${activeGrants.length})` }),
          ]),
          el("button", {
            type: "button",
            class: "metro-btn subtle sm",
            disabled: activeUsers.length < 2,
            text: "+ Add grant",
            onClick: () => openAddGrantDialog(activeUsers, reload),
          }),
        ]),
        el("div", { class: "slot-body" }, [
          activeGrants.length === 0
            ? el("p", {
                class: "muted-copy",
                text: "No active visibility grants. Reporting chain visibility is always active automatically.",
              })
            : el(
                "div",
                { class: "slot-body", style: { padding: "0" } },
                activeGrants.map((g) =>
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
                          el("strong", { text: g.viewer_name || `User #${g.viewer_id}` }),
                          el("span", { class: "muted-copy", text: "\u2192" }),
                          el("strong", { text: g.subject_root_name || `User #${g.subject_root_id}` }),
                          el("span", {
                            class: "badge subtle",
                            text: g.include_subtree ? "Subtree" : "Person only",
                          }),
                        ]),
                        el("div", {
                          class: "muted-copy tabular",
                          text: `Expires ${formatDate(g.expires_at)}`,
                        }),
                      ]),
                      el("button", {
                        type: "button",
                        class: "metro-btn danger sm",
                        text: "Revoke",
                        onClick: () =>
                          confirmActionDialog({
                            eyebrow: "Revoke grant",
                            title: "Revoke visibility grant?",
                            message: `${g.viewer_name || "This viewer"} will immediately lose granted visibility to ${g.subject_root_name || "this subject"}.`,
                            confirmLabel: "Revoke grant",
                            danger: true,
                            onConfirm: async () => {
                              await apiFetch(`/api/admin/visibility-grants/${encodeURIComponent(g.id)}`, {
                                method: "DELETE",
                              });
                              showToast("Visibility grant revoked.");
                              await reload();
                            },
                          }),
                      }),
                    ]
                  )
                )
              ),
        ]),
      ])
    );

    // Section 3: Archived Users (Restore or Permanently Purge)
    if (archivedUsers.length > 0) {
      container.appendChild(
        el("section", { class: "metro-slot" }, [
          el("div", { class: "slot-header" }, [
            el("div", { class: "slot-title-group" }, [
              el("span", { class: "eyebrow", text: "Departed & Archived" }),
              el("h3", { class: "slot-title", text: `Archived users (${archivedUsers.length})` }),
            ]),
          ]),
          el(
            "div",
            { class: "slot-body" },
            archivedUsers.map((person) => {
              const pName = userDisplayName(person);
              return el(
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
                      el("strong", { text: pName }),
                      person.is_super_admin ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
                    ]),
                    el("div", {
                      class: "muted-copy",
                      text: `${person.email ? `${person.email} · ` : ""}Archived ${String(person.archived_at || "").slice(0, 10)}`,
                    }),
                  ]),
                  el("div", { class: "card-actions-row" }, [
                    el("button", {
                      type: "button",
                      class: "metro-btn subtle sm",
                      text: "Restore",
                      onClick: async (evt) => {
                        const btn = evt.currentTarget;
                        if (btn.disabled) return;
                        btn.disabled = true;
                        try {
                          await restorePerson(person, reload);
                        } catch (err) {
                          btn.disabled = false;
                          showToast((err && err.message) || `Could not restore ${pName}.`, "error");
                        }
                      },
                    }),
                    el("button", {
                      type: "button",
                      class: "metro-btn danger sm",
                      text: "Permanently purge",
                      onClick: () => confirmPurgePerson(person, reload),
                    }),
                  ]),
                ]
              );
            })
          ),
        ])
      );
    }
  }

  draw();
}
