/**
 * WorkCurriculum — Team: Curriculum & Sync (Unified Installed Packs View)
 */

import { apiFetch, fetchDbPacks } from "../api.js?v=44";
import { appState } from "../state.js?v=44";
import { clear, el } from "../ui-kit.js?v=44";
import { renderDbPacksSection, renderInstalledPacksSection } from "./guide-packs-panel.js?v=44";

export async function renderGuideCurriculumTab(container) {
  const [curr, srcData, dbPackData] = await Promise.all([
    apiFetch("/api/admin/curriculum"),
    apiFetch("/api/admin/sync/sources"),
    fetchDbPacks().catch(() => ({ packs: [] })),
  ]);
  appState.curriculumData = curr;
  appState.syncSources = srcData.sources || [];
  const dbPacks = Array.isArray(dbPackData && dbPackData.packs) ? dbPackData.packs : [];

  const draw = () => {
    clear(container);
    const packWarnings = Array.isArray(curr.warnings) ? curr.warnings.filter(Boolean) : [];
    if (packWarnings.length > 0) {
      container.appendChild(
        el("div", { class: "callout-banner warning" }, [
          el("strong", {
            text: `Curriculum Pack Warnings (${packWarnings.length})`,
          }),
          el(
            "ul",
            { class: "criteria-ul" },
            packWarnings.map((w) =>
              el("li", {
                text: typeof w === "string" ? w : w.message || JSON.stringify(w),
              })
            )
          ),
        ])
      );
    }

    container.appendChild(
      renderDbPacksSection({
        dbPacks,
        onRefresh: () => renderGuideCurriculumTab(container),
      })
    );

    container.appendChild(
      renderInstalledPacksSection({
        packsMap: curr.packs || {},
        domainsMap: curr.domains || {},
        skillsMap: curr.skills || {},
        syncSources: appState.syncSources,
        onUiChange: draw,
        onRefresh: () => renderGuideCurriculumTab(container),
      })
    );
  };

  draw();
}
