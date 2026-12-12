/**
 * WorkCurriculum — Team: Curriculum & Sync (Unified Installed Packs View)
 */

import { apiFetch } from "../api.js?v=43";
import { appState } from "../state.js?v=43";
import { clear, el } from "../ui-kit.js?v=43";
import { renderInstalledPacksSection } from "./guide-packs-panel.js?v=43";

export async function renderGuideCurriculumTab(container) {
  const [curr, srcData] = await Promise.all([
    apiFetch("/api/admin/curriculum"),
    apiFetch("/api/admin/sync/sources"),
  ]);
  appState.curriculumData = curr;
  appState.syncSources = srcData.sources || [];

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
