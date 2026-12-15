/**
 * WorkCurriculum — DOM Primitives, Modals, Confirmation Dialogs & Shared UI Components
 */

import { registerSessionResetHook } from "./state.js?v=47";

const SVG_NS = "http://www.w3.org/2000/svg";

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
  if (evt.key !== "Tab") return;
  let container = null;
  if (modalStack.length > 0) {
    const top = modalStack[modalStack.length - 1];
    const backdrop = document.getElementById(top.backdropId);
    if (backdrop && !backdrop.hidden) container = backdrop;
  } else {
    const flyout = document.getElementById("settingsFlyout");
    if (flyout && flyout.classList.contains("open")) container = flyout;
  }
  if (!container) return;
  const focusables = Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
    (node) => node instanceof HTMLElement && node.offsetParent !== null
  );
  if (focusables.length === 0) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (evt.shiftKey) {
    if (document.activeElement === first || !container.contains(document.activeElement)) {
      evt.preventDefault();
      last.focus();
    }
  } else if (document.activeElement === last || !container.contains(document.activeElement)) {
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

function createActionIconSvg(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("width", "17");
  svg.setAttribute("height", "17");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const addPath = (d) => {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("d", d);
    svg.appendChild(p);
  };
  if (name === "quiz") {
    const r = document.createElementNS(SVG_NS, "rect");
    r.setAttribute("x", "3.5");
    r.setAttribute("y", "3");
    r.setAttribute("width", "13");
    r.setAttribute("height", "14");
    r.setAttribute("rx", "2");
    svg.appendChild(r);
    addPath("M7 8.5l1.5 1.5 3-3M7 13h6");
    return svg;
  }
  if (name === "scale") {
    addPath("M4 6h12M4 10h12M4 14h8");
    return svg;
  }
  return null;
}

export function iconActionButton({ glyph, svgIcon, label, onClick, active = false, disabled = false }) {
  const visual = svgIcon ? createActionIconSvg(svgIcon) : null;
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
    [visual || el("span", { class: "icon-glyph", "aria-hidden": "true", text: glyph })]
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

// ============================================================================
// Bespoke Individual-Track Lock Glyph & Chip (CSP-safe inline SVG)
// ============================================================================

export function createLockGlyphSvg({ size = 12, className = "private-track-lock-svg" } = {}) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.6");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  if (className) svg.setAttribute("class", className);

  const shackle = document.createElementNS(SVG_NS, "path");
  shackle.setAttribute("d", "M5 7V5a3 3 0 0 1 6 0v2");
  const lockBody = document.createElementNS(SVG_NS, "rect");
  lockBody.setAttribute("x", "3.2");
  lockBody.setAttribute("y", "7");
  lockBody.setAttribute("width", "9.6");
  lockBody.setAttribute("height", "7");
  lockBody.setAttribute("rx", "1.6");

  svg.append(shackle, lockBody);
  return svg;
}

export function buildPrivateTrackChip({
  label = "Private track",
  title = "Individual bespoke track — visible only to this member and their reporting chain; manager sign-off only",
} = {}) {
  return el(
    "span",
    {
      class: "badge private-track-chip",
      title,
    },
    [createLockGlyphSvg({ size: 12 }), el("span", { text: label })]
  );
}
