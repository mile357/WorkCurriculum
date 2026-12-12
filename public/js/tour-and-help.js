/**
 * WorkCurriculum — First-Time Use Tour & Comprehensive Help Modal
 *
 * Self-contained ES module:
 * - Auto-launches a crisp 4–5 step tour once per signed-in user (tracked in localStorage).
 * - Exposes manual launchers for both Quick Tour and Comprehensive Help from Settings (•••).
 */

import { appState, canSeeTeamNav, isSuperAdmin } from "./state.js?v=43";
import { clear, el, modalStack, openDialogModal } from "./ui-kit.js?v=43";

const TOUR_STORAGE_PREFIX = "lc_tour_seen_v1_";

function tourKeyForUser(user) {
  if (!user || user.id === undefined || user.id === null) return null;
  return `${TOUR_STORAGE_PREFIX}${user.id}`;
}

export function hasSeenTour(user) {
  const key = tourKeyForUser(user);
  if (!key) return true;
  try {
    return window.localStorage.getItem(key) === "1";
  } catch {
    return true;
  }
}

export function markTourSeen(user) {
  const key = tourKeyForUser(user);
  if (!key) return;
  try {
    window.localStorage.setItem(key, "1");
  } catch {
    // Ignore private-mode or storage quota errors
  }
}

function buildTourSteps(isManager) {
  const steps = [
    {
      eyebrow: "Welcome to WorkCurriculum",
      title: "Rings and your frontier",
      lead: "Your skill map grows outward in rings, from core foundations to applied and advanced work.",
      bullets: [
        isManager
          ? "Navigation sits in the top-right bar: Home (house), Skill Tree (globe), Team (people), Sign out (exit door), and Settings / Help (\u2022\u2022\u2022)."
          : "Navigation sits in the top-right bar: Home (house), Skill Tree (globe), Sign out (exit door), and Settings / Help (\u2022\u2022\u2022).",
        "Start in Ring 1: pick a skill that matters to your work now and set it as a Focus.",
        "Frontier mode keeps the map calm by showing what you can work on now plus the next domains ahead. Switch to the full map anytime from the map controls.",
      ],
    },
    {
      eyebrow: "Proficiency scale",
      title: "The 0.0\u20134.0 scale",
      lead: "WorkCurriculum records what you can do on your own. It is not a grade and not a performance rating.",
      bullets: [
        "Foundations (2.0): you know the core concepts, rules, and steps, and can apply them with light guidance.",
        "Proficient (3.0): you do the skill independently and reliably. This is the target for every skill.",
        "Advanced (4.0): optional. You transfer the skill to new situations or teach it, and become a Peer Mentor for it.",
      ],
    },
    {
      eyebrow: "Two ways to record progress",
      title: "Knowledge checks and sign-off",
      lead: "A knowledge check finds your starting point. A sign-off records what you have demonstrated.",
      bullets: [
        "Knowledge check: a short optional quiz that can place you up to 2.0. A manager confirms it.",
        "Sign-off: show a manager (or two Peer Mentors) the skill in real work to record 0.5 to 4.0.",
        "Every sign-off is saved in a transparent, reversible ledger. Progress is never lost.",
      ],
    },
    {
      eyebrow: "Daily rhythm",
      title: "Focus: 2 domains \u00d7 2 skills",
      lead: "A small focus keeps the next step obvious.",
      bullets: [
        "Set up to 2 domains with up to 2 skills in each (4 skills at most) as your Focus.",
        "Open any focused skill to see its 2.0 / 3.0 / 4.0 criteria, matching resources, and a printable skill sheet.",
        "Change your focus whenever your priorities change.",
      ],
    },
  ];

  if (isManager) {
    steps.push({
      eyebrow: "For managers",
      title: "The Manager Pledge",
      lead: "How you use this tool decides whether people trust it.",
      bullets: [
        ["Keep ownership with the person doing the work.", " Co-design bespoke tracks together, and let team members decide when they are ready to walk through a skill for sign-off."],
        ["Protect developmental trust \u2014 never weaponize scores.", " Never tie proficiency levels, badges, or skill counts to compensation, performance ratings, rankings, or quotas."],
        ["Treat 2.5 as normal progress, not a strike.", " When a skill isn't quite at 3.0 yet, record 2.5 calmly, name one specific criterion to focus on next, and agree on how you can support them."],
      ],
    });
  }

  return steps;
}

function renderTourBullet(line) {
  if (Array.isArray(line)) {
    return el("li", {}, [el("strong", { text: line[0] }), line[1]]);
  }
  return el("li", { text: line });
}

/**
 * Opens the interactive 4–5 step Quick Tour modal.
 * Marks the tour as seen for the signed-in user when dismissed or completed.
 */
export function openTourModal({ user = appState.user, manual = false } = {}) {
  const isManager = Boolean(user && (user.has_reports || isSuperAdmin(user)));
  const steps = buildTourSteps(isManager);
  let stepIdx = 0;

  const markIfUser = () => {
    if (user && user.id !== undefined && user.id !== null) {
      markTourSeen(user);
    }
  };

  openDialogModal({
    eyebrow: manual ? "Quick tour" : "First-time tour",
    title: steps[0].title,
    onClose: markIfUser,
    renderBody: (body, close) => {
      const eyebrowEl = document.getElementById("dialogModalEyebrow");
      const titleEl = document.getElementById("dialogModalTitle");

      const renderStep = () => {
        const step = steps[stepIdx];
        const isFirst = stepIdx === 0;
        const isLast = stepIdx === steps.length - 1;

        if (eyebrowEl) {
          eyebrowEl.textContent = `${step.eyebrow} · Step ${stepIdx + 1} of ${steps.length}`;
        }
        if (titleEl) {
          titleEl.textContent = step.title;
        }

        clear(body);

        const dots = el(
          "div",
          { class: "tour-step-dots", role: "tablist", "aria-label": "Tour progress" },
          steps.map((s, idx) =>
            el("button", {
              type: "button",
              role: "tab",
              class: `tour-step-dot${idx === stepIdx ? " is-active" : idx < stepIdx ? " is-done" : ""}`,
              "aria-selected": idx === stepIdx ? "true" : "false",
              "aria-label": `Step ${idx + 1}: ${s.title}`,
              onClick: () => {
                stepIdx = idx;
                renderStep();
              },
            })
          )
        );

        const card = el("div", { class: "tour-card" }, [
          el("p", { class: "tour-lead", text: step.lead }),
          el(
            "ul",
            { class: "tour-bullet-list" },
            step.bullets.map(renderTourBullet)
          ),
        ]);

        const skipBtn = el("button", {
          type: "button",
          class: "metro-btn subtle tour-nav-btn",
          text: "Skip",
          onClick: () => {
            markIfUser();
            close();
          },
        });

        const backBtn = el("button", {
          type: "button",
          class: "metro-btn subtle tour-nav-btn",
          text: "← Back",
          disabled: isFirst,
          onClick: () => {
            if (stepIdx > 0) {
              stepIdx -= 1;
              renderStep();
            }
          },
        });

        const nextBtn = el("button", {
          type: "button",
          class: "metro-btn accent tour-nav-btn",
          text: isLast ? "Done" : "Next →",
          onClick: () => {
            if (isLast) {
              markIfUser();
              close();
            } else {
              stepIdx += 1;
              renderStep();
            }
          },
        });

        const footer = el("div", { class: "tour-footer" }, [
          el("div", { class: "tour-footer-left" }, [skipBtn]),
          el("div", { class: "tour-footer-right" }, [backBtn, nextBtn]),
        ]);

        body.appendChild(el("div", { class: "tour-shell" }, [dots, card, footer]));
      };

      renderStep();
    },
  });
}

/**
 * Auto-launches the Quick Tour on a user's first sign-in after login/boot completes.
 * Never interrupts setup, login, or an already-open modal.
 */
export function maybeLaunchFirstTimeTour(user = appState.user) {
  if (!user || user.id === undefined || user.id === null) return false;
  if (appState.needsSetup) return false;
  if (appState.view === "setup" || appState.view === "login" || appState.view === "loading") {
    return false;
  }
  if (modalStack.length > 0) return false;
  if (hasSeenTour(user)) return false;

  requestAnimationFrame(() => {
    if (
      appState.user &&
      Number(appState.user.id) === Number(user.id) &&
      modalStack.length === 0 &&
      !hasSeenTour(user)
    ) {
      openTourModal({ user, manual: false });
    }
  });
  return true;
}

function buildHelpSection(id, heading, children) {
  return el("section", { class: "help-section", id }, [
    el("h3", { class: "help-section-title", text: heading }),
    ...children,
  ]);
}

/**
 * Opens the comprehensive, scannable Help documentation modal.
 */
export function openHelpModal() {
  const isManager = canSeeTeamNav(appState.user);
  const isAdmin = isSuperAdmin(appState.user);

  openDialogModal({
    eyebrow: "Reference",
    title: "WorkCurriculum help",
    renderBody: (body, close) => {
      const sections = [
        { id: "help-scale", label: "0.0\u20134.0 scale" },
        { id: "help-rings", label: "Rings & unlocks" },
        { id: "help-checks", label: "Checks & sign-off" },
        { id: "help-peers", label: "Peer Mentors" },
        { id: "help-focus", label: "Focus" },
        { id: "help-managers", label: "For managers" },
        { id: "help-packs", label: "Backups & packs" },
        { id: "help-shortcuts", label: "Shortcuts & print" },
      ];

      const jumpNav = el(
        "nav",
        { class: "help-jump-nav", "aria-label": "Help topics" },
        sections.map((s) =>
          el("button", {
            type: "button",
            class: "help-jump-pill",
            text: s.label,
            onClick: () => {
              const target = body.querySelector(`#${s.id}`);
              if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
            },
          })
        )
      );

      const content = el("div", { class: "help-doc" }, [
        buildHelpSection("help-scale", "The 0.0\u20134.0 proficiency scale", [
          el("p", {
            class: "help-copy",
            text: "WorkCurriculum uses a criterion-referenced 0.0\u20134.0 scale. It records what a person can do independently. It is not a grade and not a performance rating.",
          }),
          el("ul", { class: "help-list" }, [
            el("li", {}, [
              el("strong", { text: "0.5\u20131.5 (Exploring): " }),
              "Getting started or working through early steps with support.",
            ]),
            el("li", {}, [
              el("strong", { text: "Foundations (2.0): " }),
              "Core vocabulary, rules, and steps with light guidance. Unlocks downstream prerequisites.",
            ]),
            el("li", {}, [
              el("strong", { text: "2.5 (Nearly independent): " }),
              "A strong attempt that needed light coaching. Normal progress toward 3.0.",
            ]),
            el("li", {}, [
              el("strong", { text: "Proficient (3.0): " }),
              "Independent, reliable performance. This is the target for every skill. (Entrusted for applied-work skills.)",
            ]),
            el("li", {}, [
              el("strong", { text: "3.5\u20134.0 (Advanced): " }),
              "Transfer to new situations, systematizing, or teaching others. 4.0 makes you a Peer Mentor for that skill.",
            ]),
          ]),
        ]),

        buildHelpSection("help-rings", "Rings & unlocks", [
          el("ul", { class: "help-list" }, [
            el("li", {
              text: "Skills are organized into concentric rings, from foundations in Ring 1 to advanced and capstone domains in the outer rings.",
            }),
            el("li", {
              text: "Frontier mode shows unlocked domains and the next ones ahead. Use the globe control on the map to view the full map.",
            }),
            el("li", {
              text: "Prerequisites: some domains unlock when specific skills reach 2.0 or 3.0, or when a pack's breadth milestones are met.",
            }),
            el("li", {
              text: "Non-destructive ledger: if an Org Admin rolls back a prerequisite, downstream progress is suspended rather than deleted, and restores once prerequisites are met again.",
            }),
          ]),
        ]),

        buildHelpSection("help-checks", "Knowledge checks & sign-off", [
          el("ul", { class: "help-list" }, [
            el("li", {}, [
              el("strong", { text: "Knowledge check (about 90 seconds): " }),
              "A short scenario quiz inside a domain. It can propose a starting level up to 2.0, confirmed by a manager. Critical-risk questions cap a skill at 1.0 until you talk it through with your manager.",
            ]),
            el("li", {}, [
              el("strong", { text: "Sign-off: " }),
              "A manager (or two Peer Mentors) confirms what you demonstrated in real work and records a level from 0.5 to 4.0. Sign-offs carry no notes or attachments.",
            ]),
          ]),
        ]),

        buildHelpSection("help-peers", "Peer Mentors (4.0)", [
          el("p", {
            class: "help-copy",
            text: "Anyone who reaches 4.0 in a skill becomes a Peer Mentor for it. Two Peer Mentors together can sign off another person up to 3.0.",
          }),
        ]),

        buildHelpSection("help-focus", "Focus (2\u00d72 limit)", [
          el("p", {
            class: "help-copy",
            text: "Home keeps your focus to 2 domains with up to 2 skills each (4 skills at most). Keeping work in progress small makes the next step obvious. Use \u2606 Focus on a skill to add it and \u2605 Focused to remove it.",
          }),
        ]),

        buildHelpSection("help-managers", "For managers", [
          el("ul", { class: "help-list" }, [
            el("li", {
              text: "Let the person choose when they are ready. Walk through the skill together before you record a level.",
            }),
            el("li", {
              text: "Observe without interrupting. Self-chosen checklists and reference notes are fine.",
            }),
            el("li", {
              text: "Step in only for critical risk. If coaching was needed, record 2.5, name what went well, and agree on one specific next step.",
            }),
            el("li", {
              text: "Never tie proficiency levels, badges, or skill counts to compensation, performance ratings, rankings, or quotas.",
            }),
          ]),
        ]),

        buildHelpSection("help-packs", "Backups & curriculum packs", [
          el("ul", { class: "help-list" }, [
            el("li", {}, [
              el("strong", { text: "Backup: " }),
              isAdmin
                ? "In Team, click the backup icon to download a consistent snapshot of the database and any local custom packs."
                : "Org Admins can download a full .zip snapshot of progress and custom packs from Team.",
            ]),
            el("li", {}, [
              el("strong", { text: "Curriculum packs & sync: " }),
              "Enable or disable packs, edit skill wording inline, or install packs from public GitHub repositories in Team \u2192 Curriculum & Sync.",
            ]),
            el("li", {}, [
              el("strong", { text: "Custom ring titles: " }),
              "Packs can define ring names and horizon labels in pack.json, which update the skill tree pills and orbit labels.",
            ]),
          ]),
        ]),

        buildHelpSection("help-shortcuts", "Navigation, shortcuts & printing", [
          el("ul", { class: "help-list" }, [
            el("li", {}, [
              el("strong", { text: "Top-right bar: " }),
              isManager
                ? "Switch between Home (house), Skill Tree (globe), and Team (people). Use the exit door to sign out and \u2022\u2022\u2022 for appearance, quick tour, and help."
                : "Switch between Home (house) and Skill Tree (globe). Use the exit door to sign out and \u2022\u2022\u2022 for appearance, quick tour, and help.",
            ]),
            el("li", {}, [
              el("strong", { text: "Dialogs & flyouts: " }),
              "Press Escape to close the active dialog or Settings flyout. Tab and Shift+Tab cycle focus inside dialogs.",
            ]),
            el("li", {}, [
              el("strong", { text: "Account security: " }),
              "Open Settings (\u2022\u2022\u2022) to enable two-factor authentication (TOTP), opt in or out of Peer Mentor discovery, change a local password, or sign out all devices.",
            ]),
            el("li", {}, [
              el("strong", { text: "Skill tree: " }),
              "Drag to pan, scroll or pinch to zoom, click ring pills to focus a ring, or press / to search for a domain or skill.",
            ]),
            el("li", {}, [
              el("strong", { text: "Printing: " }),
              "Open any skill and use the print icon to generate a clean 2.0 / 3.0 / 4.0 skill sheet for a 1-on-1 or desk-side reference.",
            ]),
          ]),
        ]),
      ]);

      const footer = el("div", { class: "help-footer" }, [
        el("button", {
          type: "button",
          class: "metro-btn subtle",
          text: "Launch quick tour",
          onClick: () => {
            close();
            openTourModal({ manual: true });
          },
        }),
        el("button", {
          type: "button",
          class: "metro-btn accent",
          text: "Close",
          onClick: close,
        }),
      ]);

      body.appendChild(el("div", { class: "help-shell" }, [jumpNav, content, footer]));
    },
  });
}
