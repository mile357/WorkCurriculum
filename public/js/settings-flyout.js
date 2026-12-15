/**
 * WorkCurriculum — Settings, Appearance & Account Security Flyout
 */

import {
  CANONICAL_THEME_ID,
  applyThemeAndAccent,
  getActiveThemeDef,
  getEffectiveThemeAccent,
  getEffectiveThemeMode,
  getThemeAccents,
} from "../theme-engine.js?v=47";
import { apiFetch } from "./api.js?v=47";
import {
  appHooks,
  appState,
  isSuperAdmin,
  registerSessionResetHook,
  userDisplayName,
} from "./state.js?v=47";
import { openHelpModal, openTourModal } from "./tour-and-help.js?v=47";
import { clear, el, showToast } from "./ui-kit.js?v=47";

let totpSetupState = null; // { secret, otpauth_uri, qr_rows?, recovery_codes? } | null

function buildTotpQrSvg(qrRows) {
  if (!Array.isArray(qrRows) || qrRows.length === 0) return null;
  const n = qrRows.length;
  const quiet = 4;
  const total = n + quiet * 2;
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${total} ${total}`);
  svg.setAttribute("width", "184");
  svg.setAttribute("height", "184");
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "QR code to scan with your authenticator app");
  svg.setAttribute("class", "totp-qr-svg");

  const bg = document.createElementNS(ns, "rect");
  bg.setAttribute("x", "0");
  bg.setAttribute("y", "0");
  bg.setAttribute("width", String(total));
  bg.setAttribute("height", String(total));
  bg.setAttribute("fill", "#ffffff");
  svg.appendChild(bg);

  const segs = [];
  for (let r = 0; r < n; r += 1) {
    const row = String(qrRows[r] || "");
    let c = 0;
    while (c < row.length) {
      if (row[c] === "1") {
        let run = 1;
        while (c + run < row.length && row[c + run] === "1") {
          run += 1;
        }
        segs.push(`M${c + quiet} ${r + quiet}h${run}v1h-${run}z`);
        c += run;
      } else {
        c += 1;
      }
    }
  }
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", segs.join(""));
  path.setAttribute("fill", "#111111");
  svg.appendChild(path);
  return svg;
}

async function copyToClipboard(text, label) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      showToast(`Copied ${label}.`);
      return;
    }
  } catch {
    // fall through to execCommand fallback (plain-HTTP LAN origins)
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = String(text || "");
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand && document.execCommand("copy");
    document.body.removeChild(ta);
    if (ok) {
      showToast(`Copied ${label}.`);
      return;
    }
  } catch {
    // fall through to manual instruction
  }
  showToast(`Select and copy the ${label} manually.`);
}

function downloadTextFile(filename, text) {
  const blob = new Blob([String(text || "")], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function ssoProviderDisplayName(user) {
  const method = String((user && user.auth_method) || "").toLowerCase();
  const providers = Array.isArray(appState.oidcProviders) ? appState.oidcProviders : [];
  const matched = providers.find((p) => String(p.id || "").toLowerCase() === method);
  if (matched && matched.label) return matched.label;
  if (method === "google") return "Google Workspace";
  if (method === "entra") return "Microsoft Entra ID";
  if (providers.length === 1 && providers[0].label) return providers[0].label;
  return "your SSO identity provider";
}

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

function buildAccountSecuritySection() {
  const user = appState.user;
  if (!user) return null;

  const stack = el("div", { class: "flyout-security-stack" });

  // Identity summary
  const nameLine = el("div", { class: "flyout-account-id" }, [
    el("strong", { text: userDisplayName(user) }),
    isSuperAdmin(user) ? el("span", { class: "badge accent", text: "Org Admin" }) : null,
  ]);
  stack.appendChild(nameLine);
  if (user.email) {
    stack.appendChild(el("div", { class: "muted-copy", style: { fontSize: "12.5px" }, text: user.email }));
  }

  // 1. Peer Mentor discovery opt-in toggle
  const mentorOptIn = Boolean(user.mentor_listing_opt_in);
  const mentorSwitch = el(
    "button",
    {
      type: "button",
      role: "switch",
      "aria-checked": mentorOptIn ? "true" : "false",
      "aria-label": "Allow Peer Mentor sign-off requests",
      class: `metro-switch${mentorOptIn ? " is-on" : ""}`,
      onClick: async () => {
        if (mentorSwitch.disabled) return;
        const nextVal = !Boolean(appState.user && appState.user.mentor_listing_opt_in);
        mentorSwitch.disabled = true;
        try {
          await apiFetch("/api/me/mentor-opt-in", {
            method: "PUT",
            body: { opt_in: nextVal },
          });
          if (appState.user) appState.user.mentor_listing_opt_in = nextVal;
          showToast(
            nextVal
              ? "Peer Mentor discovery enabled."
              : "Peer Mentor discovery paused."
          );
          renderSettingsFlyout();
        } catch (err) {
          mentorSwitch.disabled = false;
          showToast(err.message || "Could not update Peer Mentor preference.", "error");
        }
      },
    },
    [el("span", { class: "metro-switch-thumb" })]
  );

  stack.appendChild(
    el("div", { class: "flyout-security-card" }, [
      el("div", { class: "flyout-toggle-row" }, [
        el("div", {}, [
          el("strong", { class: "flyout-card-title", text: "Peer Mentor discovery" }),
          el("p", {
            class: "muted-copy",
            style: { fontSize: "12px", marginTop: "2px" },
            text: "Let colleagues request 4.0 Peer Mentor sign-offs from me on shared skills.",
          }),
        ]),
        mentorSwitch,
      ]),
    ])
  );

  // 2. Two-Factor Auth (TOTP) — local-credential accounts only; SSO-only users manage MFA via their IdP
  const totpEnabled = Boolean(user.totp_enabled);
  const hasLocalCreds = Boolean(user.has_local_credentials);
  const totpCard = el("div", { id: "flyoutTotpCard", class: "flyout-security-card" });

  if (!hasLocalCreds) {
    totpCard.appendChild(
      el("div", {}, [
        el("strong", { class: "flyout-card-title", text: "Two-factor auth" }),
        el("p", {
          class: "muted-copy",
          style: { fontSize: "12px", marginTop: "4px" },
          text: `Two-factor authentication is managed by ${ssoProviderDisplayName(user)}.`,
        }),
      ])
    );
  } else {
    const totpHead = el("div", { class: "flyout-toggle-row" }, [
      el("div", {}, [
        el("strong", { class: "flyout-card-title", text: "Two-factor auth (TOTP)" }),
        el("div", { style: { marginTop: "4px" } }, [
          el("span", {
            class: `badge ${totpEnabled ? "success" : "subtle"}`,
            text: totpEnabled ? "Enabled" : "Not enabled",
          }),
        ]),
      ]),
      !totpEnabled && !totpSetupState
        ? el("button", {
            type: "button",
            class: "metro-btn accent sm",
            text: "Set up",
            onClick: async (evt) => {
              const btn = evt.currentTarget;
              if (btn.disabled) return;
              btn.disabled = true;
              btn.textContent = "Loading…";
              try {
                const res = await apiFetch("/api/me/mfa/totp?setup=1");
                totpSetupState = {
                  secret: res.secret || res.base32_secret || "",
                  otpauth_uri: res.otpauth_uri || res.uri || "",
                  qr_rows: Array.isArray(res.qr_rows) ? res.qr_rows : null,
                  recovery_codes: null,
                };
                renderSettingsFlyout();
              } catch (err) {
                btn.disabled = false;
                btn.textContent = "Set up";
                showToast(err.message || "Could not start 2FA setup.", "error");
              }
            },
          })
        : null,
    ]);
    totpCard.appendChild(totpHead);

    if (totpSetupState && Array.isArray(totpSetupState.recovery_codes)) {
      const codes = totpSetupState.recovery_codes;
      totpCard.appendChild(
        el("div", { class: "totp-setup-box" }, [
          el("strong", { text: "Save your one-time recovery codes" }),
          el("p", {
            class: "muted-copy",
            style: { fontSize: "12px" },
            text: "Store these somewhere safe. Each code can be used once if you lose access to your authenticator app.",
          }),
          el(
            "div",
            { class: "recovery-codes-grid tabular" },
            codes.map((c) => el("code", { class: "recovery-code-item", text: c }))
          ),
          el("div", { class: "card-actions-row" }, [
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Copy codes",
              onClick: () => copyToClipboard(codes.join("\n"), "recovery codes"),
            }),
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Download .txt",
              onClick: () => {
                downloadTextFile(
                  "workcurriculum-recovery-codes.txt",
                  `WorkCurriculum Recovery Codes\nKeep these in a secure password manager. Each code works once.\n\n${codes.join("\n")}\n`
                );
                showToast("Downloaded recovery codes.");
              },
            }),
            el("button", {
              type: "button",
              class: "metro-btn accent sm",
              text: "I've saved these",
              onClick: () => {
                totpSetupState = null;
                renderSettingsFlyout();
              },
            }),
          ]),
        ])
      );
    } else if (totpSetupState && !totpEnabled) {
      const codeInput = el("input", {
        id: "totpVerifyCodeInput",
        type: "text",
        class: "metro-input tabular",
        inputmode: "numeric",
        autocomplete: "one-time-code",
        placeholder: "6-digit code from app",
        maxlength: "12",
      });
      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
      const enableBtn = el("button", {
        type: "submit",
        class: "metro-btn accent sm",
        text: "Enable 2FA",
      });

      const verifyForm = el(
        "form",
        {
          class: "totp-setup-box",
          onSubmit: async (evt) => {
            evt.preventDefault();
            if (enableBtn.disabled) return;
            errEl.hidden = true;
            const code = codeInput.value.trim();
            if (!code) {
              errEl.textContent = "Enter the 6-digit code from your authenticator app.";
              errEl.hidden = false;
              return;
            }
            enableBtn.disabled = true;
            enableBtn.textContent = "Verifying…";
            try {
              const res = await apiFetch("/api/me/mfa/totp", {
                method: "POST",
                body: { secret: totpSetupState.secret, code },
              });
              if (appState.user) appState.user.totp_enabled = true;
              appState.mfaSetupRecommended = false;
              appHooks.renderHeader();
              totpSetupState = {
                secret: "",
                otpauth_uri: "",
                qr_rows: null,
                recovery_codes: Array.isArray(res.recovery_codes) ? res.recovery_codes : [],
              };
              showToast("Two-factor authentication enabled.");
              renderSettingsFlyout();
            } catch (err) {
              errEl.textContent = err.message || "Invalid verification code.";
              errEl.hidden = false;
              enableBtn.disabled = false;
              enableBtn.textContent = "Enable 2FA";
            }
          },
        },
        [
          el("p", {
            class: "muted-copy",
            style: { fontSize: "12px" },
            text: "Scan this QR code in Microsoft Authenticator, 1Password, or another authenticator app, then enter the 6-digit code below.",
          }),
          totpSetupState.qr_rows && totpSetupState.qr_rows.length
            ? el("div", { class: "totp-qr-wrap" }, [
                el("div", { class: "totp-qr-frame" }, [buildTotpQrSvg(totpSetupState.qr_rows)]),
              ])
            : null,
          el(
            "details",
            {
              class: "flyout-disclosure",
              open: !(totpSetupState.qr_rows && totpSetupState.qr_rows.length),
            },
            [
              el("summary", { text: "Can't scan? Enter setup key manually" }),
              el("div", { class: "totp-manual-body" }, [
                el("div", { class: "field-group" }, [
                  el("span", { class: "field-label", text: "Setup key (Base32)" }),
                  el("div", { class: "totp-copy-row" }, [
                    el("code", { class: "totp-secret-code tabular", text: totpSetupState.secret }),
                    el("button", {
                      type: "button",
                      class: "metro-btn subtle sm",
                      text: "Copy",
                      onClick: () => copyToClipboard(totpSetupState.secret, "setup key"),
                    }),
                  ]),
                ]),
                totpSetupState.otpauth_uri
                  ? el("div", { class: "field-group" }, [
                      el("span", { class: "field-label", text: "otpauth:// URI" }),
                      el("div", { class: "totp-copy-row" }, [
                        el("input", {
                          type: "text",
                          class: "metro-input",
                          style: { fontSize: "11.5px" },
                          value: totpSetupState.otpauth_uri,
                          readonly: true,
                          "aria-label": "otpauth URI",
                        }),
                        el("button", {
                          type: "button",
                          class: "metro-btn subtle sm",
                          text: "Copy",
                          onClick: () => copyToClipboard(totpSetupState.otpauth_uri, "otpauth URI"),
                        }),
                      ]),
                    ])
                  : null,
              ]),
            ]
          ),
          el("div", { class: "field-group" }, [
            el("label", { class: "field-label", for: "totpVerifyCodeInput", text: "Verify 6-digit code" }),
            codeInput,
          ]),
          errEl,
          el("div", { class: "card-actions-row" }, [
            enableBtn,
            el("button", {
              type: "button",
              class: "metro-btn subtle sm",
              text: "Cancel",
              onClick: () => {
                totpSetupState = null;
                renderSettingsFlyout();
              },
            }),
          ]),
        ]
      );
      totpCard.appendChild(verifyForm);
    } else if (totpEnabled) {
      const pwInput = el("input", {
        id: "totpDisablePwInput",
        type: "password",
        class: "metro-input",
        autocomplete: "current-password",
        placeholder: "Current password",
      });
      const codeInput = el("input", {
        id: "totpDisableCodeInput",
        type: "text",
        class: "metro-input tabular",
        inputmode: "text",
        autocapitalize: "characters",
        spellcheck: "false",
        autocomplete: "one-time-code",
        placeholder: "6-digit code or recovery code",
        maxlength: "32",
      });
      const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
      const disableBtn = el("button", {
        type: "submit",
        class: "metro-btn danger sm",
        text: "Disable 2FA",
      });

      totpCard.appendChild(
        el("details", { class: "flyout-disclosure" }, [
          el("summary", { text: "Disable 2FA" }),
          el(
            "form",
            {
              class: "totp-setup-box",
              onSubmit: async (evt) => {
                evt.preventDefault();
                if (disableBtn.disabled) return;
                errEl.hidden = true;
                const code = codeInput.value.trim();
                const password = pwInput.value;
                if (!code) {
                  errEl.textContent = "Enter your current 6-digit code.";
                  errEl.hidden = false;
                  return;
                }
                disableBtn.disabled = true;
                disableBtn.textContent = "Disabling…";
                try {
                  await apiFetch("/api/me/mfa/totp", {
                    method: "DELETE",
                    body: { password, code },
                  });
                  if (appState.user) appState.user.totp_enabled = false;
                  showToast("Two-factor authentication disabled.");
                  renderSettingsFlyout();
                } catch (err) {
                  errEl.textContent = err.message || "Could not disable 2FA.";
                  errEl.hidden = false;
                  disableBtn.disabled = false;
                  disableBtn.textContent = "Disable 2FA";
                }
              },
            },
            [
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "totpDisablePwInput", text: "Password" }),
                pwInput,
              ]),
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "totpDisableCodeInput", text: "6-digit code" }),
                codeInput,
              ]),
              errEl,
              disableBtn,
            ]
          ),
        ])
      );
    }
  }
  stack.appendChild(totpCard);

  // 3. Change Password disclosure (ONLY when user.has_local_credentials is true)
  if (user.has_local_credentials) {
    const curPw = el("input", {
      id: "changePwCurrent",
      type: "password",
      class: "metro-input",
      autocomplete: "current-password",
      placeholder: "Current password",
    });
    const newPw = el("input", {
      id: "changePwNew",
      type: "password",
      class: "metro-input",
      autocomplete: "new-password",
      placeholder: "New password (12+ chars)",
    });
    const confirmPw = el("input", {
      id: "changePwConfirm",
      type: "password",
      class: "metro-input",
      autocomplete: "new-password",
      placeholder: "Confirm new password",
    });
    const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
    const savePwBtn = el("button", {
      type: "submit",
      class: "metro-btn accent sm",
      text: "Update password",
    });

    stack.appendChild(
      el("div", { class: "flyout-security-card" }, [
        el("details", { class: "flyout-disclosure" }, [
          el("summary", { text: "Change password" }),
          el(
            "form",
            {
              class: "totp-setup-box",
              onSubmit: async (evt) => {
                evt.preventDefault();
                if (savePwBtn.disabled) return;
                errEl.hidden = true;
                if (!curPw.value) {
                  errEl.textContent = "Enter your current password.";
                  errEl.hidden = false;
                  return;
                }
                if (newPw.value.length < 12) {
                  errEl.textContent = "New password must be at least 12 characters.";
                  errEl.hidden = false;
                  return;
                }
                if (newPw.value !== confirmPw.value) {
                  errEl.textContent = "New passwords do not match.";
                  errEl.hidden = false;
                  return;
                }
                savePwBtn.disabled = true;
                savePwBtn.textContent = "Updating…";
                try {
                  await apiFetch("/api/me/password", {
                    method: "PUT",
                    body: {
                      current_password: curPw.value,
                      new_password: newPw.value,
                    },
                  });
                  curPw.value = "";
                  newPw.value = "";
                  confirmPw.value = "";
                  showToast("Password updated. Other sessions were signed out.");
                  renderSettingsFlyout();
                } catch (err) {
                  errEl.textContent = err.message || "Could not update password.";
                  errEl.hidden = false;
                  savePwBtn.disabled = false;
                  savePwBtn.textContent = "Update password";
                }
              },
            },
            [
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "changePwCurrent", text: "Current password" }),
                curPw,
              ]),
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "changePwNew", text: "New password" }),
                newPw,
              ]),
              el("div", { class: "field-group" }, [
                el("label", { class: "field-label", for: "changePwConfirm", text: "Confirm new password" }),
                confirmPw,
              ]),
              errEl,
              savePwBtn,
            ]
          ),
        ]),
      ])
    );
  }

  // 4. Sign out & Sign out all devices
  stack.appendChild(
    el("div", { class: "flyout-help-row" }, [
      el("button", {
        type: "button",
        class: "metro-btn subtle flyout-help-btn",
        text: "Sign out",
        onClick: async () => {
          closeSettingsFlyout({ restoreFocus: false });
          await appHooks.logout();
        },
      }),
      el("button", {
        type: "button",
        class: "metro-btn subtle flyout-help-btn",
        text: "Sign out all devices",
        onClick: async () => {
          closeSettingsFlyout({ restoreFocus: false });
          await appHooks.logoutAllDevices();
        },
      }),
    ])
  );

  return el("div", {}, [
    el("h3", { class: "flyout-section-title", text: "Account & Security" }),
    stack,
  ]);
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

  const accountSec = buildAccountSecuritySection();
  if (accountSec) {
    body.appendChild(accountSec);
  }
}

export async function openSettingsFlyout({ openTotpSetup = false } = {}) {
  if (
    openTotpSetup &&
    appState.user &&
    appState.user.has_local_credentials &&
    !appState.user.totp_enabled &&
    !totpSetupState
  ) {
    try {
      const res = await apiFetch("/api/me/mfa/totp?setup=1");
      totpSetupState = {
        secret: res.secret || res.base32_secret || "",
        otpauth_uri: res.otpauth_uri || res.uri || "",
        qr_rows: Array.isArray(res.qr_rows) ? res.qr_rows : null,
        recovery_codes: null,
      };
    } catch (err) {
      showToast(err.message || "Could not start 2FA setup.", "error");
    }
  }

  renderSettingsFlyout();
  document.getElementById("settingsBackdrop").hidden = false;
  const flyout = document.getElementById("settingsFlyout");
  flyout.classList.add("open");
  flyout.setAttribute("aria-hidden", "false");
  document.getElementById("settingsToggleBtn").setAttribute("aria-expanded", "true");
  const closeBtn = document.getElementById("settingsCloseBtn");
  requestAnimationFrame(() => {
    if (!flyout.classList.contains("open")) return;
    if (openTotpSetup) {
      const totpCard = document.getElementById("flyoutTotpCard");
      if (totpCard && typeof totpCard.scrollIntoView === "function") {
        totpCard.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      const verifyInput = document.getElementById("totpVerifyCodeInput");
      if (verifyInput instanceof HTMLElement) {
        verifyInput.focus();
        return;
      }
    }
    if (closeBtn instanceof HTMLElement) closeBtn.focus();
  });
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

registerSessionResetHook(() => {
  totpSetupState = null;
  closeSettingsFlyout({ restoreFocus: false });
});
