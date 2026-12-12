/**
 * WorkCurriculum — Team & Admin Surface Orchestrator (Capability-Gated Tabs)
 */

import { apiFetch } from "../api.js?v=44";
import {
  appState,
  canAuthorCurricula,
  canSeeMyTeamTab,
  isSuperAdmin,
} from "../state.js?v=44";
import { clear, el, showToast } from "../ui-kit.js?v=44";
import { renderGuideAuditTab } from "./guide-audit.js?v=44";
import { renderGuideCurriculumTab } from "./guide-curriculum.js?v=44";
import { renderGuideOverviewTab } from "./guide-overview.js?v=44";
import { renderDirectoryAndGrantsTab } from "./guide-people.js?v=44";

const SVG_NS = "http://www.w3.org/2000/svg";

function backupIconSvg() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const add = (tag, attrs) => {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.appendChild(n);
  };
  add("path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" });
  add("polyline", { points: "7 10 12 15 17 10" });
  add("line", { x1: "12", y1: "15", x2: "12", y2: "3" });
  return svg;
}

async function downloadAdminBackup(btn) {
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  btn.classList.add("is-busy");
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
    btn.classList.remove("is-busy");
  }
}

function getVisibleTabsForUser(user) {
  const tabs = [];
  if (canSeeMyTeamTab(user)) {
    tabs.push(["overview", "My team"]);
  }
  if (isSuperAdmin(user)) {
    tabs.push(["directory", "Directory & Grants"]);
  }
  if (canAuthorCurricula(user)) {
    tabs.push(["curriculum", "Curriculum & Sync"]);
  }
  if (isSuperAdmin(user)) {
    tabs.push(["audit", "Audit & Rollback"]);
  }
  return tabs;
}

let guideRenderSeq = 0;

export async function renderGuideHub() {
  const reqId = ++guideRenderSeq;
  const container = document.getElementById("adminView");
  if (!container) return;
  clear(container);

  const user = appState.user;
  const visibleTabs = getVisibleTabsForUser(user);

  if (visibleTabs.length === 0) {
    container.appendChild(
      el("div", { class: "metro-slot" }, [
        el("div", { class: "slot-body" }, [
          el("p", {
            class: "muted-copy",
            text: "You do not have any direct reports, pending requests, or admin tools right now.",
          }),
        ]),
      ])
    );
    return;
  }

  const validKeys = new Set(visibleTabs.map(([k]) => k));
  if (!validKeys.has(appState.adminTab)) {
    appState.adminTab = visibleTabs[0][0];
  }

  // Only Super Admins may load the full user directory (and only when needed by Audit tab)
  if (isSuperAdmin(user) && appState.adminTab === "audit") {
    try {
      const userRes = await apiFetch("/api/admin/users");
      if (reqId !== guideRenderSeq) return;
      appState.adminUsers = userRes.users || [];
    } catch {
      if (reqId !== guideRenderSeq) return;
      appState.adminUsers = [];
    }
  }

  const switchTab = (key) => {
    if (!validKeys.has(key)) return;
    appState.adminTab = key;
    renderGuideHub();
  };

  const backupBtn = isSuperAdmin(user)
    ? (() => {
        const b = el("button", {
          type: "button",
          class: "icon-action-btn",
          title: "Download backup (.zip)",
          "aria-label": "Download backup (.zip)",
          onClick: (evt) => downloadAdminBackup(evt.currentTarget),
        });
        b.appendChild(backupIconSvg());
        return b;
      })()
    : null;

  const headingText = visibleTabs.length === 1 ? visibleTabs[0][1] : "Team";
  const toolbar = el("div", { class: "admin-toolbar" }, [
    el("h2", { class: "section-title", text: headingText }),
    backupBtn,
  ]);

  container.appendChild(toolbar);

  if (visibleTabs.length > 1) {
    const pivotBar = el("div", { class: "sub-pivots", role: "tablist" });
    visibleTabs.forEach(([key, label]) => {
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
    container.appendChild(pivotBar);
  }

  const tabContent = el("div", { class: "slot-body" });
  container.appendChild(tabContent);

  try {
    if (appState.adminTab === "overview") {
      await renderGuideOverviewTab(tabContent, { switchTab, onRefreshHub: renderGuideHub });
    } else if (appState.adminTab === "directory") {
      await renderDirectoryAndGrantsTab(tabContent, { onRefreshHub: renderGuideHub });
    } else if (appState.adminTab === "curriculum") {
      await renderGuideCurriculumTab(tabContent);
    } else if (appState.adminTab === "audit") {
      await renderGuideAuditTab(tabContent);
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
