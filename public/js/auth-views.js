/**
 * WorkCurriculum — First-Run Setup, Sign-In (PIN, Phase 0) & Manager Profile Lookup
 */

import { apiFetch } from "./api.js?v=42";
import { appHooks, appState, syncThemeFromUser } from "./state.js?v=42";
import { clear, createPinPad, el, showToast } from "./ui-kit.js?v=42";

export async function getGuideProfiles() {
  const byId = new Map();
  const addAdmin = (u) => {
    if (u && u.role === "admin" && u.id != null) {
      byId.set(Number(u.id), { id: Number(u.id), name: u.name || `Manager #${u.id}`, role: "admin" });
    }
  };
  (appState.profiles || []).forEach(addAdmin);
  const bySkill = (appState.learnerState && appState.learnerState.eligible_approvers_by_skill) || {};
  Object.values(bySkill).forEach((arr) => {
    if (Array.isArray(arr)) arr.forEach(addAdmin);
  });
  if (byId.size === 0) {
    try {
      const bs = await apiFetch("/api/auth/bootstrap-status");
      if (Array.isArray(bs.profiles)) {
        appState.profiles = bs.profiles;
        bs.profiles.forEach(addAdmin);
      }
    } catch {
      // ignore
    }
  }
  return Array.from(byId.values());
}

export function renderSetupView() {
  const container = document.getElementById("setupView");
  clear(container);

  const nameInput = el("input", {
    id: "setupNameInput",
    type: "text",
    class: "metro-input",
    placeholder: "e.g., Alex Rivera",
    maxlength: "64",
    autocomplete: "off",
  });
  const pinInput = el("input", {
    id: "setupPinInput",
    type: "password",
    class: "metro-input tabular",
    placeholder: "4-digit PIN (e.g., 1234)",
    maxlength: "4",
    inputmode: "numeric",
    pattern: "\\d{4}",
  });
  const errorEl = el("p", { class: "form-error", role: "alert", hidden: true });
  const submitBtn = el("button", {
    type: "submit",
    class: "metro-btn accent",
    text: "Create administrator",
  });

  const form = el(
    "form",
    {
      class: "slot-body",
      onSubmit: async (evt) => {
        evt.preventDefault();
        if (submitBtn.disabled) return;
        errorEl.hidden = true;
        const name = nameInput.value.trim();
        const pin = pinInput.value.trim();
        if (!name) {
          errorEl.textContent = "Please enter your name.";
          errorEl.hidden = false;
          return;
        }
        if (!/^\d{4}$/.test(pin)) {
          errorEl.textContent = "PIN must be exactly 4 digits.";
          errorEl.hidden = false;
          return;
        }
        submitBtn.disabled = true;
        submitBtn.textContent = "Creating…";
        try {
          const data = await apiFetch("/api/auth/bootstrap", {
            method: "POST",
            body: { name, pin },
          });
          appState.user = data.user;
          appState.needsSetup = false;
          syncThemeFromUser(data.user);
          showToast(`Welcome, ${data.user.name}.`);
          await appHooks.navigateTo("admin");
        } catch (err) {
          errorEl.textContent = err.message;
          errorEl.hidden = false;
          submitBtn.disabled = false;
          submitBtn.textContent = "Create administrator";
        }
      },
    },
    [
      el("p", {
        class: "muted-copy",
        text: "Create the first administrator account to add team members, review knowledge checks, and sign off skills.",
      }),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupNameInput", text: "Your name" }),
        nameInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupPinInput", text: "4-digit PIN" }),
        pinInput,
      ]),
      errorEl,
      submitBtn,
    ]
  );

  container.appendChild(
    el("div", { class: "metro-slot setup-card" }, [
      el("div", { class: "slot-header" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: "First-run setup" }),
          el("h2", { class: "slot-title", text: "Set up WorkCurriculum" }),
        ]),
      ]),
      form,
    ])
  );
  nameInput.focus();
}

export function renderLoginView() {
  const container = document.getElementById("loginView");
  clear(container);

  const profiles = appState.profiles || [];
  const sortedProfiles = [...profiles].sort((a, b) =>
    String(a.name || "").localeCompare(String(b.name || ""))
  );
  const defaultProfile = sortedProfiles[0] || null;
  let selectedId = defaultProfile ? defaultProfile.id : null;

  const selectedLabel = el("p", {
    class: "muted-copy",
    text: defaultProfile ? `Enter 4-digit PIN for ${defaultProfile.name}` : "No people found.",
  });

  const pinPad = createPinPad({
    submitLabel: "Sign In",
    autoSubmit: true,
    onSubmit: async (pin) => {
      if (!selectedId) throw new Error("Select a profile first.");
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        body: { user_id: selectedId, pin },
      });
      appState.user = res.user;
      syncThemeFromUser(res.user);
      pinPad.deactivate();
      await appHooks.routeAfterAuth(res);
    },
  });

  const profilePickerWrap = el("div", { class: "profile-picker-wrap" });
  const tileButtons = [];

  function selectProfile(p) {
    selectedId = p.id;
    selectedLabel.textContent = `Enter 4-digit PIN for ${p.name}`;
    pinPad.clearPin();
    pinPad.setError("");
    tileButtons.forEach(({ id, btn }) => {
      const isSelected = id === selectedId;
      btn.classList.toggle("selected", isSelected);
      btn.setAttribute("aria-pressed", String(isSelected));
    });
  }

  const allProfiles = sortedProfiles;
  if (allProfiles.length > 0) {
    const sashGrid = el("div", { class: "profile-sash-grid" });
    for (const p of allProfiles) {
      const isOrgAdmin = p.role === "admin";
      const initial = (p.name || "?").trim().charAt(0).toUpperCase();

      const tile = el(
        "button",
        {
          type: "button",
          class: `profile-tile profile-tile--sash${p.id === selectedId ? " selected" : ""}`,
          "aria-pressed": String(p.id === selectedId),
          onClick: () => selectProfile(p),
        },
        [
          el("div", { class: "profile-sash-head" }, [
            el("span", { class: "profile-avatar", text: initial }),
            el("div", { class: "profile-sash-identity" }, [
              el("div", { class: "profile-name", text: p.name }),
              isOrgAdmin
                ? el("div", { class: "profile-sash-sub" }, [
                    el("span", { class: "badge accent", text: "Org Admin" }),
                  ])
                : null,
            ]),
          ]),
        ]
      );
      tileButtons.push({ id: p.id, btn: tile });
      sashGrid.appendChild(tile);
    }
    profilePickerWrap.appendChild(sashGrid);
  }

  container.appendChild(
    el("div", { class: "metro-slot auth-card" }, [
      el("div", { class: "slot-header" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: "Sign in" }),
          el("h2", { class: "slot-title", text: "Sign in to WorkCurriculum" }),
        ]),
      ]),
      el("div", { class: "slot-body" }, [
        el("div", { class: "login-layout" }, [
          el("div", { class: "field-group" }, [
            el("span", { class: "field-label", text: "Select your name" }),
            profilePickerWrap,
          ]),
          el("div", { class: "field-group" }, [
            el("span", { class: "field-label", text: "4-digit PIN" }),
            selectedLabel,
            pinPad.el,
          ]),
        ]),
      ]),
    ])
  );

  pinPad.activate();
}

