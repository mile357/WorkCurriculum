/**
 * WorkCurriculum — Team: Person & PIN Dialog Helpers
 */

import { apiFetch } from "../api.js?v=42";
import { confirmActionDialog, el, openDialogModal, showToast } from "../ui-kit.js?v=42";

export function confirmDeletePerson(user, onDeleted) {
  confirmActionDialog({
    eyebrow: "Archive Profile",
    title: `Archive ${user.name}?`,
    message: `${user.name} will be hidden from sign-in and active rosters, while all sign-off history stays intact. You can restore them anytime from Archived.`,
    confirmLabel: "Archive Person",
    danger: true,
    onConfirm: async () => {
      await apiFetch(`/api/admin/users/${user.id}`, { method: "DELETE" });
      showToast(`Archived ${user.name}.`);
      if (typeof onDeleted === "function") await onDeleted();
    },
  });
}

export async function restorePerson(user, onRestored) {
  await apiFetch(`/api/admin/users/${user.id}/restore`, { method: "POST" });
  showToast(`Restored ${user.name}.`);
  if (typeof onRestored === "function") await onRestored();
}

export function openPersonDialog(user, onSaved) {
  const isEdit = Boolean(user);
  const nameInput = el("input", {
    id: "personNameInput",
    type: "text",
    class: "metro-input",
    value: (user && user.name) || "",
    maxlength: "64",
    autocomplete: "off",
  });
  const roleSelect = el("select", { id: "personRoleSelect", class: "metro-select" }, [
    el("option", { value: "learner", text: "Team member" }),
    el("option", { value: "admin", text: "Org Admin (full access)" }),
  ]);
  if (user && user.role) roleSelect.value = user.role;

  const pinInput = el("input", {
    id: "personPinInput",
    type: "password",
    class: "metro-input tabular",
    maxlength: "4",
    inputmode: "numeric",
    placeholder: isEdit ? "Leave blank to keep existing PIN" : "4-digit PIN (e.g., 1234)",
  });
  const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
  const submitBtn = el("button", {
    type: "submit",
    class: "metro-btn accent",
    text: isEdit ? "Save Changes" : "Create Profile",
  });

  openDialogModal({
    eyebrow: isEdit ? `Profile #${user.id}` : "New Profile",
    title: isEdit ? `Edit ${user.name}` : "Add Person",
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
            const name = nameInput.value.trim();
            if (!name) {
              errEl.textContent = "Please enter a name.";
              errEl.hidden = false;
              nameInput.focus();
              return;
            }
            const payload = {
              name,
              role: roleSelect.value,
            };
            const pin = pinInput.value.trim();
            if (!isEdit || pin) {
              if (!/^\d{4}$/.test(pin)) {
                errEl.textContent = "PIN must be exactly 4 digits.";
                errEl.hidden = false;
                pinInput.focus();
                return;
              }
              payload.pin = pin;
            }
            submitBtn.disabled = true;
            submitBtn.textContent = isEdit ? "Saving…" : "Creating…";
            try {
              if (isEdit) {
                await apiFetch(`/api/admin/users/${user.id}`, { method: "PUT", body: payload });
                showToast(`Updated ${payload.name}.`);
              } else {
                await apiFetch("/api/admin/users", { method: "POST", body: payload });
                showToast(`Created ${payload.name}.`);
              }
              close();
              if (typeof onSaved === "function") await onSaved();
            } catch (err) {
              errEl.textContent = err.message;
              errEl.hidden = false;
              submitBtn.disabled = false;
              submitBtn.textContent = isEdit ? "Save Changes" : "Create Profile";
            }
          },
        },
        [
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personNameInput", text: "Name" }),
            nameInput,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personRoleSelect", text: "Role" }),
            roleSelect,
          ]),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "personPinInput", text: "4-Digit PIN" }),
            pinInput,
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
