/**
 * WorkCurriculum — First-Run Setup, Microsoft Entra SSO, Local Password & TOTP Sign-In
 */

import { apiFetch } from "./api.js?v=43";
import { appHooks, appState, syncThemeFromUser, userDisplayName } from "./state.js?v=43";
import { clear, el, showToast } from "./ui-kit.js?v=43";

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
          text: "Minimum 12 characters (15+ recommended until 2FA is enabled).",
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

  const oidcEnabled = Boolean(appState.oidcEnabled);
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
        inputmode: "numeric",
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
      const ssoBtn = el(
        "button",
        {
          type: "button",
          class: "metro-btn accent sso-microsoft-btn",
          onClick: () => {
            window.location.assign("/api/auth/oidc/login");
          },
        },
        [microsoftLogoSvg(), el("span", { text: "Sign in with Microsoft" })]
      );
      stack.appendChild(ssoBtn);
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
