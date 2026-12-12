/**
 * WorkCurriculum — Team Orchestrator (Overview, Audit & Rollback, Curriculum & Sync)
 */

import { apiFetch } from "../api.js?v=42";
import { appState } from "../state.js?v=42";
import { clear, el, showToast } from "../ui-kit.js?v=42";
import { renderGuideAuditTab } from "./guide-audit.js?v=42";
import { renderGuideCurriculumTab } from "./guide-curriculum.js?v=42";
import { renderGuideOverviewTab } from "./guide-overview.js?v=42";

async function downloadAdminBackup(btn) {
  if (!btn || btn.disabled) return;
  const origText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Preparing backup…";
  try {
    const res = await fetch("/api/admin/backup", {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
    });
    if (!res.ok) {
      let msg = `Backup failed (${res.status})`;
      try {
        const errData = await res.json();
        if (errData && errData.error) msg = errData.error;
      } catch {
        // non-JSON error body
      }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const disp = res.headers.get("Content-Disposition") || "";
    const match = disp.match(/filename="?([^";]+)"?/i);
    const filename = (match && match[1]) || "workcurriculum-backup.zip";
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    showToast(`Downloaded ${filename}`, "info");
  } catch (err) {
    showToast((err && err.message) || "Could not download backup.", "error");
  } finally {
    btn.disabled = false;
    btn.textContent = origText;
  }
}

const GUIDE_TABS = [
  ["overview", "Team"],
  ["audit", "Audit & Rollback"],
  ["curriculum", "Curriculum & Sync"],
];

const VALID_TAB_KEYS = new Set(GUIDE_TABS.map(([k]) => k));

let guideRenderSeq = 0;

export async function renderGuideHub() {
  const reqId = ++guideRenderSeq;
  const container = document.getElementById("adminView");
  if (!container) return;
  clear(container);

  if (!VALID_TAB_KEYS.has(appState.adminTab)) {
    appState.adminTab = "overview";
  }

  // Load user directory quietly so tabs and Team cards have fresh data
  try {
    const userRes = await apiFetch("/api/admin/users");
    if (reqId !== guideRenderSeq) return;
    appState.adminUsers = userRes.users || [];
  } catch {
    if (reqId !== guideRenderSeq) return;
    appState.adminUsers = [];
  }

  const switchTab = (key) => {
    if (!VALID_TAB_KEYS.has(key)) return;
    appState.adminTab = key;
    renderGuideHub();
  };

  const pivotBar = el("div", { class: "sub-pivots", role: "tablist" });
  GUIDE_TABS.forEach(([key, label]) => {
    pivotBar.appendChild(
      el("button", {
        type: "button",
        role: "tab",
        class: `pivot-tab${appState.adminTab === key ? " active" : ""}`,
        "aria-selected": String(appState.adminTab === key),
        text: label,
        onClick: () => switchTab(key),
      })
    );
  });

  const isAdmin = Boolean(appState.user && appState.user.role === "admin");
  const backupBtn = isAdmin
    ? el("button", {
        type: "button",
        class: "metro-btn subtle sm",
        style: { minHeight: "44px" },
        text: "Download backup (.zip)",
        title: "Download a snapshot of the database and local custom packs",
        onClick: (evt) => downloadAdminBackup(evt.currentTarget),
      })
    : null;

  const toolbar = el("div", { class: "admin-toolbar" }, [
    el("h2", { class: "section-title", text: "Team" }),
    backupBtn,
  ]);

  const tabContent = el("div", { class: "slot-body" });

  container.appendChild(toolbar);
  container.appendChild(pivotBar);
  container.appendChild(tabContent);

  try {
    if (appState.adminTab === "overview") {
      await renderGuideOverviewTab(tabContent, { switchTab, onRefreshHub: renderGuideHub });
    } else if (appState.adminTab === "audit") {
      await renderGuideAuditTab(tabContent);
    } else if (appState.adminTab === "curriculum") {
      await renderGuideCurriculumTab(tabContent);
    }
  } catch (err) {
    if (reqId !== guideRenderSeq) return;
    clear(tabContent);
    tabContent.appendChild(
      el("div", { class: "metro-slot" }, [
        el("p", {
          class: "form-error",
          text: err.message || "Could not load this tab.",
        }),
      ])
    );
  }
}

export { renderGuideHub as renderAdminView };
