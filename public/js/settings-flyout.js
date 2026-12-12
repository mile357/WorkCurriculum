/**
 * WorkCurriculum — Settings & Appearance Flyout
 */

import {
  CANONICAL_THEME_ID,
  applyThemeAndAccent,
  getActiveThemeDef,
  getEffectiveThemeAccent,
  getEffectiveThemeMode,
  getThemeAccents,
} from "../theme-engine.js?v=42";
import { apiFetch } from "./api.js?v=42";
import { appHooks, appState, registerSessionResetHook } from "./state.js?v=42";
import { openHelpModal, openTourModal } from "./tour-and-help.js?v=42";
import { clear, el } from "./ui-kit.js?v=42";

async function persistThemeSettings(nextSettings) {
  const normalized = {
    ...nextSettings,
    themeId: CANONICAL_THEME_ID,
  };
  appState.themeSettings = normalized;
  applyThemeAndAccent(normalized);
  if (appState.user) {
    try {
      await apiFetch("/api/me/preferences", {
        method: "PUT",
        body: normalized,
      });
    } catch {
      // Non-fatal if offline or transient
    }
  }
}

export function renderSettingsFlyout() {
  const body = document.getElementById("settingsFlyoutBody");
  clear(body);

  const activeTheme = getActiveThemeDef(appState.themeSettings);
  const effectiveMode = getEffectiveThemeMode(appState.themeSettings, activeTheme);
  const effectiveAccent = getEffectiveThemeAccent(appState.themeSettings, activeTheme);

  // Appearance Mode Cards: Field Atlas (Light) & Star Chart (Dark)
  const modeChoices = [
    {
      mode: "light",
      title: "Light \u2014 Field Atlas",
      subtitle: "Warm paper & roadmap",
      canvas: "#F4F0E6",
      tile: "#FAF7F0",
    },
    {
      mode: "dark",
      title: "Dark \u2014 Star Chart",
      subtitle: "Midnight observatory",
      canvas: "#0B111A",
      tile: "#131C2A",
    },
  ];

  const modeSection = el("div", {}, [
    el("h3", { class: "flyout-section-title", text: "Appearance" }),
    el(
      "div",
      { class: "mode-picker-grid", role: "group", "aria-label": "Appearance mode" },
      modeChoices.map((choice) => {
        const isSelected = effectiveMode === choice.mode;
        return el(
          "button",
          {
            type: "button",
            class: `mode-card-btn${isSelected ? " selected" : ""}`,
            "aria-pressed": isSelected ? "true" : "false",
            onClick: async () => {
              await persistThemeSettings({ ...appState.themeSettings, theme: choice.mode });
              renderSettingsFlyout();
            },
          },
          [
            el("div", {}, [
              el("div", { class: "mode-card-title", text: choice.title }),
              el("div", { class: "mode-card-subtitle", text: choice.subtitle }),
            ]),
            el("div", { class: "mode-preview-strip", "aria-hidden": "true" }, [
              el("span", { class: "mode-preview-chip", style: { backgroundColor: choice.canvas } }),
              el("span", { class: "mode-preview-chip", style: { backgroundColor: choice.tile } }),
              el("span", { class: "mode-preview-chip", style: { backgroundColor: effectiveAccent } }),
            ]),
          ]
        );
      })
    ),
  ]);

  // Curated Explorer Accent Swatches
  const accents = getThemeAccents(activeTheme);
  const activeAccentObj = accents.find(
    (a) => String(a.hex || a).toUpperCase() === String(effectiveAccent).toUpperCase()
  );
  const accentGrid = el(
    "div",
    { class: "accent-grid", role: "group", "aria-label": "Accent color" },
    accents.map((a) => {
      const hex = a.hex || a;
      const isSelected = String(effectiveAccent).toUpperCase() === String(hex).toUpperCase();
      return el("button", {
        type: "button",
        class: `accent-swatch-btn${isSelected ? " selected" : ""}`,
        style: { backgroundColor: hex },
        title: a.name || hex,
        "aria-label": `Accent ${a.name || hex}`,
        "aria-pressed": isSelected ? "true" : "false",
        onClick: async () => {
          await persistThemeSettings({ ...appState.themeSettings, accentColor: hex });
          renderSettingsFlyout();
        },
      });
    })
  );

  body.appendChild(modeSection);
  body.appendChild(
    el("div", {}, [
      el("div", { class: "accent-header-row" }, [
        el("h3", { class: "flyout-section-title", text: "Accent color" }),
        el("span", {
          class: "accent-active-label",
          text: activeAccentObj ? activeAccentObj.name : effectiveAccent,
        }),
      ]),
      accentGrid,
    ])
  );

  body.appendChild(
    el("div", {}, [
      el("h3", { class: "flyout-section-title", text: "Help" }),
      el("div", { class: "flyout-help-row" }, [
        el("button", {
          type: "button",
          class: "metro-btn subtle flyout-help-btn",
          text: "Quick tour",
          onClick: () => {
            closeSettingsFlyout({ restoreFocus: false });
            openTourModal({ manual: true });
          },
        }),
        el("button", {
          type: "button",
          class: "metro-btn subtle flyout-help-btn",
          text: "Help",
          onClick: () => {
            closeSettingsFlyout({ restoreFocus: false });
            openHelpModal();
          },
        }),
      ]),
    ])
  );

  if (appState.user) {
    body.appendChild(
      el("div", {}, [
        el("h3", { class: "flyout-section-title", text: "Account" }),
        el("div", { class: "slot-body" }, [
          el("p", {
            class: "muted-copy",
            text: `Signed in as ${appState.user.name}${appState.user.role === "admin" ? " (Org Admin)" : ""}.`,
          }),
          el("button", {
            type: "button",
            class: "metro-btn subtle",
            text: "Sign out",
            onClick: async () => {
              closeSettingsFlyout({ restoreFocus: false });
              await appHooks.logout();
            },
          }),
        ]),
      ])
    );
  }
}

export function openSettingsFlyout() {
  renderSettingsFlyout();
  document.getElementById("settingsBackdrop").hidden = false;
  const flyout = document.getElementById("settingsFlyout");
  flyout.classList.add("open");
  flyout.setAttribute("aria-hidden", "false");
  document.getElementById("settingsToggleBtn").setAttribute("aria-expanded", "true");
  const closeBtn = document.getElementById("settingsCloseBtn");
  if (closeBtn instanceof HTMLElement) {
    requestAnimationFrame(() => {
      if (flyout.classList.contains("open")) closeBtn.focus();
    });
  }
}

export function closeSettingsFlyout({ restoreFocus = true } = {}) {
  const flyout = document.getElementById("settingsFlyout");
  const wasOpen = flyout.classList.contains("open");
  document.getElementById("settingsBackdrop").hidden = true;
  flyout.classList.remove("open");
  flyout.setAttribute("aria-hidden", "true");
  const toggleBtn = document.getElementById("settingsToggleBtn");
  toggleBtn.setAttribute("aria-expanded", "false");
  if (restoreFocus && wasOpen && toggleBtn instanceof HTMLElement) {
    toggleBtn.focus();
  }
}

registerSessionResetHook(() => closeSettingsFlyout({ restoreFocus: false }));
