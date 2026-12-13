/**
 * WorkCurriculum — First-Run Setup, Enterprise SSO (Entra / Google / OIDC), Local Password & TOTP Sign-In
 */

import { apiFetch } from "./api.js?v=46";
import { appHooks, appState, syncThemeFromUser, userDisplayName } from "./state.js?v=46";
import { clear, el, showToast } from "./ui-kit.js?v=46";

const SVG_NS = "http://www.w3.org/2000/svg";

function microsoftLogoSvg() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 21 21");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("aria-hidden", "true");
  const rects = [
    { x: "1", y: "1", width: "9", height: "9", fill: "#F25022" },
    { x: "11", y: "1", width: "9", height: "9", fill: "#7FBA00" },
    { x: "1", y: "11", width: "9", height: "9", fill: "#00A4EF" },
    { x: "11", y: "11", width: "9", height: "9", fill: "#FFB900" },
  ];
  for (const attrs of rects) {
    const r = document.createElementNS(SVG_NS, "rect");
    for (const [k, v] of Object.entries(attrs)) r.setAttribute(k, v);
    svg.appendChild(r);
  }
  return svg;
}

function googleLogoSvg() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("aria-hidden", "true");
  const paths = [
    {
      fill: "#4285F4",
      d: "M23.49 12.27c0-.79-.07-1.54-.2-2.27H12v4.51h6.47a5.54 5.54 0 0 1-2.4 3.63v3h3.88c2.27-2.09 3.54-5.17 3.54-8.87z",
    },
    {
      fill: "#34A853",
      d: "M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3c-1.08.72-2.45 1.15-4.05 1.15-3.12 0-5.77-2.11-6.72-4.96H1.29v3.09A12 12 0 0 0 12 24z",
    },
    {
      fill: "#FBBC05",
      d: "M5.28 14.28a7.2 7.2 0 0 1 0-4.56V6.63H1.29a12 12 0 0 0 0 10.74l3.99-3.09z",
    },
    {
      fill: "#EA4335",
      d: "M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.29 6.63l3.99 3.09c.95-2.85 3.6-4.97 6.72-4.97z",
    },
  ];
  for (const attrs of paths) {
    const p = document.createElementNS(SVG_NS, "path");
    for (const [k, v] of Object.entries(attrs)) p.setAttribute(k, v);
    svg.appendChild(p);
  }
  return svg;
}

function genericSsoLogoSvg() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const shield = document.createElementNS(SVG_NS, "path");
  shield.setAttribute("d", "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3z");
  const check = document.createElementNS(SVG_NS, "path");
  check.setAttribute("d", "M9.5 12.2l1.8 1.8 3.6-3.8");
  svg.appendChild(shield);
  svg.appendChild(check);
  return svg;
}

function ssoProviderLogoSvg(providerId) {
  if (providerId === "entra") return microsoftLogoSvg();
  if (providerId === "google") return googleLogoSvg();
  return genericSsoLogoSvg();
}

function consumeUrlAuthError() {
  try {
    const params = new URLSearchParams(window.location.search);
    const err = params.get("auth_error");
    if (err) {
      params.delete("auth_error");
      const nextQuery = params.toString();
      const nextUrl = `${window.location.pathname}${nextQuery ? `?${nextQuery}` : ""}${window.location.hash || ""}`;
      window.history.replaceState(null, "", nextUrl);
      return err;
    }
  } catch {
    // ignore URL manipulation failures
  }
  return "";
}

export function renderSetupView() {
  const container = document.getElementById("setupView");
  clear(container);

  const tokenInput = el("input", {
    id: "setupTokenInput",
    type: "password",
    class: "metro-input",
    placeholder: "Paste one-time setup token",
    autocomplete: "one-time-code",
  });
  const nameInput = el("input", {
    id: "setupNameInput",
    type: "text",
    class: "metro-input",
    placeholder: "e.g., Alex Rivera",
    maxlength: "120",
    autocomplete: "name",
  });
  const usernameInput = el("input", {
    id: "setupUsernameInput",
    type: "text",
    class: "metro-input",
    placeholder: "e.g., alex.rivera",
    maxlength: "64",
    autocomplete: "username",
  });
  const emailInput = el("input", {
    id: "setupEmailInput",
    type: "email",
    class: "metro-input",
    placeholder: "alex@company.com (optional)",
    maxlength: "160",
    autocomplete: "email",
  });
  const passwordInput = el("input", {
    id: "setupPasswordInput",
    type: "password",
    class: "metro-input",
    placeholder: "At least 12 characters",
    autocomplete: "new-password",
  });
  const errorEl = el("p", { class: "form-error", role: "alert", hidden: true });
  const submitBtn = el("button", {
    type: "submit",
    class: "metro-btn accent",
    style: { width: "100%" },
    text: "Create Org Admin",
  });

  const form = el(
    "form",
    {
      class: "slot-body",
      onSubmit: async (evt) => {
        evt.preventDefault();
        if (submitBtn.disabled) return;
        errorEl.hidden = true;

        const setup_token = tokenInput.value.trim();
        const display_name = nameInput.value.trim();
        const username = usernameInput.value.trim();
        const email = emailInput.value.trim();
        const password = passwordInput.value;

        if (!setup_token) {
          errorEl.textContent = "Enter the one-time setup token from the server console or environment.";
          errorEl.hidden = false;
          tokenInput.focus();
          return;
        }
        if (!display_name) {
          errorEl.textContent = "Please enter your name.";
          errorEl.hidden = false;
          nameInput.focus();
          return;
        }
        if (!username) {
          errorEl.textContent = "Please choose a username.";
          errorEl.hidden = false;
          usernameInput.focus();
          return;
        }
        if (password.length < 12) {
          errorEl.textContent = "Password must be at least 12 characters.";
          errorEl.hidden = false;
          passwordInput.focus();
          return;
        }

        submitBtn.disabled = true;
        submitBtn.textContent = "Creating…";
        try {
          const payload = { setup_token, display_name, username, password };
          if (email) payload.email = email;
          const data = await apiFetch("/api/auth/bootstrap", {
            method: "POST",
            body: payload,
          });
          appState.user = data.user;
          appState.needsSetup = false;
          appState.mfaSetupRecommended = Boolean(data.mfa_setup_recommended);
          syncThemeFromUser(data.user);
          showToast(`Welcome, ${userDisplayName(data.user)}.`);
          await appHooks.routeAfterAuth(data);
        } catch (err) {
          errorEl.textContent = err.message || "Setup failed.";
          errorEl.hidden = false;
          submitBtn.disabled = false;
          submitBtn.textContent = "Create Org Admin";
        }
      },
    },
    [
      el("p", {
        class: "muted-copy",
        text: "Create the first Org Admin account using the one-time setup token printed in the server console or set in WC_SETUP_TOKEN.",
      }),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupTokenInput", text: "Setup token" }),
        tokenInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupNameInput", text: "Your name" }),
        nameInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupUsernameInput", text: "Username" }),
        usernameInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupEmailInput", text: "Email (optional)" }),
        emailInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "setupPasswordInput", text: "Password" }),
        passwordInput,
        el("span", {
          class: "muted-copy",
          style: { fontSize: "12px" },
          text: "Minimum 15 characters for single-factor passwords (12+ once 2FA is enabled).",
        }),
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
  tokenInput.focus();
}

export function renderLoginView() {
  const container = document.getElementById("loginView");
  clear(container);

  const configuredProviders = Array.isArray(appState.oidcProviders) ? appState.oidcProviders : [];
  const ssoProviders =
    configuredProviders.length > 0
      ? configuredProviders
      : appState.oidcEnabled
        ? [{ id: "entra", label: "Microsoft", login_url: "/api/auth/oidc/login" }]
        : [];
  const oidcEnabled = ssoProviders.length > 0;
  const localAuthMode = appState.localAuthMode || "enabled";
  const isBreakGlassOnly = localAuthMode === "disabled";

  let step = "credentials"; // "credentials" | "mfa"
  let mfaToken = "";
  let initialError = consumeUrlAuthError();

  const cardBody = el("div", { class: "slot-body" });

  function renderStep() {
    clear(cardBody);

    if (step === "mfa") {
      const codeInput = el("input", {
        id: "loginMfaCodeInput",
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
      const verifyBtn = el("button", {
        type: "submit",
        class: "metro-btn accent",
        style: { width: "100%" },
        text: "Verify and sign in",
      });

      const mfaForm = el(
        "form",
        {
          class: "auth-form-stack",
          onSubmit: async (evt) => {
            evt.preventDefault();
            if (verifyBtn.disabled) return;
            errEl.hidden = true;
            const code = codeInput.value.trim();
            if (!code) {
              errEl.textContent = "Enter your 6-digit authenticator code or a recovery code.";
              errEl.hidden = false;
              codeInput.focus();
              return;
            }
            verifyBtn.disabled = true;
            verifyBtn.textContent = "Verifying…";
            try {
              const res = await apiFetch("/api/auth/mfa/verify", {
                method: "POST",
                body: { mfa_token: mfaToken, code },
              });
              appState.user = res.user;
              appState.mfaSetupRecommended = Boolean(res.mfa_setup_recommended);
              syncThemeFromUser(res.user);
              await appHooks.routeAfterAuth(res);
            } catch (err) {
              errEl.textContent = err.message || "Invalid verification code.";
              errEl.hidden = false;
              verifyBtn.disabled = false;
              verifyBtn.textContent = "Verify and sign in";
              codeInput.select();
              codeInput.focus();
            }
          },
        },
        [
          el("p", {
            class: "muted-copy",
            text: "Enter the 6-digit code from your authenticator app, or a one-time recovery code.",
          }),
          el("div", { class: "field-group" }, [
            el("label", {
              class: "field-label",
              for: "loginMfaCodeInput",
              text: "6-digit authenticator code",
            }),
            codeInput,
          ]),
          errEl,
          verifyBtn,
          el("button", {
            type: "button",
            class: "metro-btn subtle",
            style: { width: "100%" },
            text: "\u2190 Back to sign in",
            onClick: () => {
              mfaToken = "";
              step = "credentials";
              renderStep();
            },
          }),
        ]
      );

      cardBody.appendChild(mfaForm);
      requestAnimationFrame(() => codeInput.focus());
      return;
    }

    // Step 1: Credentials (Entra OIDC primary + quiet local / break-glass disclosure)
    const stack = el("div", { class: "auth-form-stack" });

    if (initialError) {
      stack.appendChild(
        el("p", { class: "form-error", role: "alert", text: initialError })
      );
      initialError = "";
    }

    if (oidcEnabled) {
      const ssoStack = el("div", { class: "sso-btn-stack" });
      ssoProviders.forEach((prov, idx) => {
        const pid = String(prov.id || "oidc");
        const label = String(prov.label || "SSO");
        const rawUrl = String(prov.login_url || `/api/auth/oidc/${encodeURIComponent(pid)}/login`);
        const safeUrl = rawUrl.startsWith("/api/auth/oidc/") ? rawUrl : "/api/auth/oidc/login";
        const btnClass =
          idx === 0
            ? "metro-btn accent sso-provider-btn"
            : "metro-btn sso-provider-btn";
        ssoStack.appendChild(
          el(
            "button",
            {
              type: "button",
              class: btnClass,
              onClick: () => {
                window.location.assign(safeUrl);
              },
            },
            [ssoProviderLogoSvg(pid), el("span", { text: `Sign in with ${label}` })]
          )
        );
      });
      stack.appendChild(ssoStack);
    } else if (isBreakGlassOnly) {
      stack.appendChild(
        el("p", {
          class: "muted-copy",
          text: "Single sign-on is not currently configured on this server.",
        })
      );
    }

    const usernameInput = el("input", {
      id: "loginUsernameInput",
      type: "text",
      class: "metro-input",
      autocomplete: "username",
      placeholder: "Username",
      maxlength: "120",
    });
    const passwordInput = el("input", {
      id: "loginPasswordInput",
      type: "password",
      class: "metro-input",
      autocomplete: "current-password",
      placeholder: "Password",
    });
    const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
    const signInBtn = el("button", {
      type: "submit",
      class: oidcEnabled || isBreakGlassOnly ? "metro-btn" : "metro-btn accent",
      style: { width: "100%" },
      text: "Sign in",
    });

    const localFormNote = isBreakGlassOnly
      ? "For break-glass local Org Admins during an identity provider outage."
      : localAuthMode === "admins-only"
        ? "Local sign-in is enabled for administrators only."
        : "";

    const localForm = el(
      "form",
      {
        class: "auth-form-stack",
        onSubmit: async (evt) => {
          evt.preventDefault();
          if (signInBtn.disabled) return;
          errEl.hidden = true;
          const username = usernameInput.value.trim();
          const password = passwordInput.value;
          if (!username || !password) {
            errEl.textContent = "Enter both username and password.";
            errEl.hidden = false;
            (!username ? usernameInput : passwordInput).focus();
            return;
          }
          signInBtn.disabled = true;
          signInBtn.textContent = "Signing in…";
          try {
            const res = await apiFetch("/api/auth/login", {
              method: "POST",
              body: { username, password },
            });
            if (res && res.mfa_required && res.mfa_token) {
              mfaToken = res.mfa_token;
              step = "mfa";
              renderStep();
              return;
            }
            appState.user = res.user;
            appState.mfaSetupRecommended = Boolean(res.mfa_setup_recommended);
            syncThemeFromUser(res.user);
            await appHooks.routeAfterAuth(res);
          } catch (err) {
            errEl.textContent = err.message || "Invalid credentials.";
            errEl.hidden = false;
            signInBtn.disabled = false;
            signInBtn.textContent = "Sign in";
            passwordInput.value = "";
            passwordInput.focus();
          }
        },
      },
      [
        localFormNote
          ? el("p", {
              class: "muted-copy",
              style: { fontSize: "12.5px" },
              text: localFormNote,
            })
          : null,
        el("div", { class: "field-group" }, [
          el("label", { class: "field-label", for: "loginUsernameInput", text: "Username" }),
          usernameInput,
        ]),
        el("div", { class: "field-group" }, [
          el("label", { class: "field-label", for: "loginPasswordInput", text: "Password" }),
          passwordInput,
        ]),
        errEl,
        signInBtn,
      ]
    );

    if (oidcEnabled || isBreakGlassOnly) {
      const summaryLabel = isBreakGlassOnly
        ? "Break-glass administrator sign-in \u25be"
        : "Use username and password \u25be";
      const disclosure = el("details", { class: "login-local-disclosure" }, [
        el("summary", { text: summaryLabel }),
        localForm,
      ]);
      stack.appendChild(disclosure);
    } else {
      stack.appendChild(localForm);
      requestAnimationFrame(() => usernameInput.focus());
    }

    cardBody.appendChild(stack);
  }

  container.appendChild(
    el("div", { class: "metro-slot auth-card auth-card--compact" }, [
      el("div", { class: "slot-header" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: "Sign in" }),
          el("h2", { class: "slot-title", text: "Sign in to WorkCurriculum" }),
        ]),
      ]),
      cardBody,
    ])
  );

  renderStep();
}

export function renderMustChangePasswordView() {
  const container = document.getElementById("loginView");
  clear(container);

  const user = appState.user || {};
  const hasMfa = Boolean(user.totp_enabled);
  const minLen = hasMfa ? 12 : 15;

  const curInput = el("input", {
    id: "forceCurPwInput",
    type: "password",
    class: "metro-input",
    autocomplete: "current-password",
    placeholder: "Current password",
  });
  const newInput = el("input", {
    id: "forceNewPwInput",
    type: "password",
    class: "metro-input",
    autocomplete: "new-password",
    placeholder: `New passphrase (${minLen}+ characters)`,
  });
  const confirmInput = el("input", {
    id: "forceConfirmPwInput",
    type: "password",
    class: "metro-input",
    autocomplete: "new-password",
    placeholder: "Confirm new password",
  });
  const errEl = el("p", { class: "form-error", role: "alert", hidden: true });
  const submitBtn = el("button", {
    type: "submit",
    class: "metro-btn accent",
    style: { width: "100%" },
    text: "Update password and continue",
  });

  const form = el(
    "form",
    {
      class: "auth-form-stack",
      onSubmit: async (evt) => {
        evt.preventDefault();
        if (submitBtn.disabled) return;
        errEl.hidden = true;
        const cur = curInput.value;
        const next = newInput.value;
        if (!cur || next.length < minLen) {
          errEl.textContent = `Enter your current password and a new password (${minLen}+ characters).`;
          errEl.hidden = false;
          return;
        }
        if (next !== confirmInput.value) {
          errEl.textContent = "New passwords do not match.";
          errEl.hidden = false;
          confirmInput.focus();
          return;
        }
        submitBtn.disabled = true;
        submitBtn.textContent = "Updating…";
        try {
          await apiFetch("/api/me/password", {
            method: "PUT",
            body: { current_password: cur, new_password: next },
          });
          const me = await apiFetch("/api/auth/me");
          appState.user = me.user || me;
          showToast("Password updated.");
          await appHooks.routeAfterAuth(me);
        } catch (err) {
          errEl.textContent = err.message || "Could not update password.";
          errEl.hidden = false;
          submitBtn.disabled = false;
          submitBtn.textContent = "Update password and continue";
        }
      },
    },
    [
      el("p", {
        class: "muted-copy",
        text: "Your administrator requires a password update before continuing.",
      }),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "forceCurPwInput", text: "Current password" }),
        curInput,
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "forceNewPwInput", text: "New password" }),
        newInput,
        el("span", {
          class: "muted-copy",
          style: { fontSize: "12px" },
          text: hasMfa
            ? "Minimum 12 characters."
            : "Minimum 15 characters for single-factor passwords (12+ once 2FA is enabled).",
        }),
      ]),
      el("div", { class: "field-group" }, [
        el("label", { class: "field-label", for: "forceConfirmPwInput", text: "Confirm new password" }),
        confirmInput,
      ]),
      errEl,
      submitBtn,
      el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        style: { width: "100%" },
        text: "Sign out",
        onClick: () => appHooks.logout(),
      }),
    ]
  );

  container.appendChild(
    el("div", { class: "metro-slot auth-card auth-card--compact" }, [
      el("div", { class: "slot-header" }, [
        el("div", { class: "slot-title-group" }, [
          el("span", { class: "eyebrow", text: "Account security" }),
          el("h2", { class: "slot-title", text: "Update your password" }),
        ]),
      ]),
      el("div", { class: "slot-body" }, [form]),
    ])
  );
  requestAnimationFrame(() => curInput.focus());
}
