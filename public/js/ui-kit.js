/**
 * WorkCurriculum — DOM Primitives, Modals, Confirmation Dialogs & PIN Pad (PIN pad retired in M2)
 */

import { appState, registerSessionResetHook } from "./state.js?v=42";

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  let deferredSelectValue = null;
  for (const [key, val] of Object.entries(attrs || {})) {
    if (val === undefined || val === null || val === false) continue;
    if (key === "class" || key === "className") {
      node.className = String(val);
    } else if (key === "text") {
      node.textContent = String(val);
    } else if (key === "value" && (tag === "textarea" || tag === "input")) {
      node.value = String(val);
    } else if (key === "value" && tag === "select") {
      deferredSelectValue = String(val);
    } else if (key === "style" && typeof val === "object") {
      Object.assign(node.style, val);
    } else if (key.startsWith("on") && typeof val === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), val);
    } else if (val === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(val));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null || child === false) continue;
    if (typeof child === "string" || typeof child === "number") {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
  if (deferredSelectValue !== null) {
    node.value = deferredSelectValue;
  }
  return node;
}

export function clear(node) {
  if (node) node.replaceChildren();
  return node;
}

export function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const banner = el("div", {
    class: `toast-banner${type === "error" ? " error" : ""}`,
    role: type === "error" ? "alert" : "status",
    text: message,
  });
  container.appendChild(banner);
  setTimeout(() => {
    banner.remove();
  }, 4200);
}

// ============================================================================
// Modal Management (with Tab Focus Trap & Nested Focus Restoration)
// ============================================================================

export const modalStack = [];

function trapModalTabKey(evt) {
  if (evt.key !== "Tab" || modalStack.length === 0) return;
  const top = modalStack[modalStack.length - 1];
  const backdrop = document.getElementById(top.backdropId);
  if (!backdrop || backdrop.hidden) return;
  const focusables = Array.from(backdrop.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
    (node) => node instanceof HTMLElement && node.offsetParent !== null
  );
  if (focusables.length === 0) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (evt.shiftKey) {
    if (document.activeElement === first || !backdrop.contains(document.activeElement)) {
      evt.preventDefault();
      last.focus();
    }
  } else if (document.activeElement === last || !backdrop.contains(document.activeElement)) {
    evt.preventDefault();
    first.focus();
  }
}

document.addEventListener("keydown", trapModalTabKey);

export function openModal(backdropId, onClose) {
  const backdrop = document.getElementById(backdropId);
  if (!backdrop) return;
  const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  backdrop.hidden = false;
  const existingIdx = modalStack.findIndex((m) => m.backdropId === backdropId);
  if (existingIdx !== -1) {
    const prev = modalStack.splice(existingIdx, 1)[0];
    modalStack.push({ backdropId, onClose, previouslyFocused: prev.previouslyFocused || previouslyFocused });
  } else {
    modalStack.push({ backdropId, onClose, previouslyFocused });
  }
  const focusTarget = backdrop.querySelector(FOCUSABLE_SELECTOR);
  if (focusTarget instanceof HTMLElement) {
    requestAnimationFrame(() => {
      if (!backdrop.hidden) focusTarget.focus();
    });
  }
}

export function closeModal(backdropId) {
  const backdrop = document.getElementById(backdropId);
  if (backdrop) backdrop.hidden = true;
  const idx = modalStack.findIndex((m) => m.backdropId === backdropId);
  if (idx !== -1) {
    const entry = modalStack.splice(idx, 1)[0];
    if (entry && typeof entry.onClose === "function") {
      entry.onClose();
    }
    if (entry && entry.previouslyFocused && entry.previouslyFocused.isConnected) {
      entry.previouslyFocused.focus();
    }
  }
}

export function closeAllModals() {
  while (modalStack.length > 0) {
    const top = modalStack[modalStack.length - 1];
    closeModal(top.backdropId);
  }
}

registerSessionResetHook(closeAllModals);

export function openDialogModal({ eyebrow = "", title = "", renderBody, onClose } = {}) {
  const eyebrowEl = document.getElementById("dialogModalEyebrow");
  const titleEl = document.getElementById("dialogModalTitle");
  const bodyEl = document.getElementById("dialogModalBody");
  eyebrowEl.textContent = eyebrow;
  titleEl.textContent = title;
  clear(bodyEl);
  if (typeof renderBody === "function") {
    renderBody(bodyEl, () => closeModal("dialogModalBackdrop"));
  }
  openModal("dialogModalBackdrop", onClose);
}

export function confirmActionDialog({
  eyebrow = "Confirm Action",
  title = "Are you sure?",
  message = "",
  confirmLabel = "Confirm",
  danger = false,
  onConfirm,
} = {}) {
  openDialogModal({
    eyebrow,
    title,
    renderBody: (body, close) => {
      const confirmBtn = el("button", {
        type: "button",
        class: `metro-btn${danger ? " danger" : " accent"}`,
        text: confirmLabel,
      });
      const cancelBtn = el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Cancel",
        onClick: close,
      });

      confirmBtn.addEventListener("click", async () => {
        if (confirmBtn.disabled) return;
        confirmBtn.disabled = true;
        cancelBtn.disabled = true;
        try {
          if (typeof onConfirm === "function") {
            await onConfirm();
          }
          close();
        } catch (err) {
          confirmBtn.disabled = false;
          cancelBtn.disabled = false;
          showToast((err && err.message) || "Action failed.", "error");
        }
      });

      const contentNode =
        message instanceof Node
          ? message
          : el("p", { class: "muted-copy", text: String(message || "") });

      body.appendChild(
        el("div", { class: "slot-body" }, [
          contentNode,
          el("div", { class: "card-actions-row", style: { justifyContent: "flex-end", marginTop: "8px" } }, [
            cancelBtn,
            confirmBtn,
          ]),
        ])
      );
    },
  });
}

// ============================================================================
// Reusable Touch + Keyboard 4-Digit PIN Pad
// ============================================================================

export function createPinPad({ submitLabel = "Unlock", autoSubmit = false, onSubmit, onCancel } = {}) {
  let pin = "";
  const dotsRow = el("div", { class: "pin-dots", "aria-label": "4-digit PIN" });
  const dotEls = [0, 1, 2, 3].map(() => el("span", { class: "pin-dot" }));
  dotEls.forEach((d) => dotsRow.appendChild(d));

  const errorEl = el("p", { class: "form-error", role: "alert", hidden: true });
  let busy = false;

  function renderDots() {
    dotEls.forEach((dot, idx) => {
      dot.classList.toggle("filled", idx < pin.length);
    });
    dotsRow.setAttribute("aria-label", `${pin.length} of 4 PIN digits entered`);
  }

  function setError(msg) {
    errorEl.textContent = msg || "";
    errorEl.hidden = !msg;
  }

  function clearPin() {
    pin = "";
    renderDots();
  }

  async function trySubmit() {
    if (busy) return;
    if (!/^\d{4}$/.test(pin)) {
      setError("Enter a 4-digit PIN.");
      return;
    }
    if (!onSubmit) return;
    busy = true;
    setError("");
    try {
      await onSubmit(pin, { clearPin, setError });
    } catch (err) {
      clearPin();
      setError(err.message || "Invalid PIN.");
    } finally {
      busy = false;
    }
  }

  function pushDigit(d) {
    if (busy || pin.length >= 4) return;
    setError("");
    pin += String(d);
    renderDots();
    if (autoSubmit && pin.length === 4) {
      trySubmit();
    }
  }

  function backspace() {
    if (busy || pin.length === 0) return;
    pin = pin.slice(0, -1);
    renderDots();
  }

  const keysGrid = el("div", { class: "pin-keypad" });
  ["1", "2", "3", "4", "5", "6", "7", "8", "9"].forEach((digit) => {
    keysGrid.appendChild(
      el("button", {
        type: "button",
        class: "pin-key",
        text: digit,
        onClick: () => pushDigit(digit),
      })
    );
  });
  keysGrid.appendChild(
    el("button", {
      type: "button",
      class: "pin-key secondary",
      text: "Clear",
      onClick: () => {
        setError("");
        clearPin();
      },
    })
  );
  keysGrid.appendChild(
    el("button", {
      type: "button",
      class: "pin-key",
      text: "0",
      onClick: () => pushDigit("0"),
    })
  );
  keysGrid.appendChild(
    el("button", {
      type: "button",
      class: "pin-key secondary",
      text: "⌫",
      "aria-label": "Backspace",
      onClick: backspace,
    })
  );

  const actions = el("div", { class: "card-actions-row" });
  if (!autoSubmit) {
    actions.appendChild(
      el("button", {
        type: "button",
        class: "metro-btn accent",
        style: { flex: "1" },
        text: submitLabel,
        onClick: trySubmit,
      })
    );
  }
  if (onCancel) {
    actions.appendChild(
      el("button", {
        type: "button",
        class: "metro-btn subtle",
        text: "Cancel",
        onClick: onCancel,
      })
    );
  }

  const root = el("div", { class: "pin-pad-wrap" }, [
    dotsRow,
    errorEl,
    keysGrid,
    actions.childNodes.length ? actions : null,
  ]);

  const handleKey = (evt) => {
    const tag = evt.target && evt.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (/^\d$/.test(evt.key)) {
      evt.preventDefault();
      pushDigit(evt.key);
    } else if (evt.key === "Backspace") {
      evt.preventDefault();
      backspace();
    } else if (evt.key === "Escape" && !onCancel) {
      clearPin();
    } else if (evt.key === "Enter" && pin.length === 4) {
      evt.preventDefault();
      trySubmit();
    }
  };

  return {
    el: root,
    getPin: () => pin,
    clearPin,
    setError,
    handleKey,
    activate: () => {
      appState.activePinHandler = handleKey;
    },
    deactivate: () => {
      if (appState.activePinHandler === handleKey) {
        appState.activePinHandler = null;
      }
    },
  };
}

// ============================================================================
// Slim "Viewing {Name} · ← Team" banner (Home + Skill Tree when viewing a report)
// ============================================================================

export function buildViewingBanner({ name, onBack }) {
  return el("div", { class: "inspect-banner-row" }, [
    el("span", { class: "inspect-banner-label" }, [
      "Viewing ",
      el("strong", { text: name }),
    ]),
    el("span", { class: "inspect-banner-sep", "aria-hidden": "true", text: "\u00b7" }),
    el("button", {
      type: "button",
      class: "metro-btn subtle sm",
      text: "\u2190 Team",
      onClick: onBack,
    }),
  ]);
}

// ============================================================================
// Equal-size icon action button (glyph + accessible tooltip)
// ============================================================================

export function iconActionButton({ glyph, label, onClick, active = false, disabled = false }) {
  return el(
    "button",
    {
      type: "button",
      class: `icon-action-btn${active ? " active" : ""}`,
      title: label,
      "aria-label": label,
      "aria-pressed": active ? "true" : undefined,
      disabled,
      onClick,
    },
    [el("span", { class: "icon-glyph", "aria-hidden": "true", text: glyph })]
  );
}

// ============================================================================
// Collapsible Manager Helper: Calm 3.0 Check
// ============================================================================

export function buildCalmCheckTip() {
  return el("details", { class: "calm-check-tip" }, [
    el("summary", { text: "Manager tip: how to run a calm 3.0 check" }),
    el("ul", { class: "calm-check-list" }, [
      el("li", {
        text: "Observe without interrupting. Self-chosen checklists and reference tools are fine.",
      }),
      el("li", {
        text: "Step in only for critical risk. If coaching was needed, record 2.5 and name what already went well.",
      }),
      el("li", {
        text: "Debrief together: what felt solid, and what to change next time. 3.0 is a proficiency level, not a grade.",
      }),
    ]),
  ]);
}
