/**
 * WorkCurriculum — Team: Contextual Knowledge Check Review Modal
 */

import { apiFetch } from "../api.js?v=42";
import {
  LEVELS_ALL,
  QUIZ_LEVELS,
  clampQuizLevel,
  formatDate,
  formatLevel,
} from "../constants.js?v=42";
import { clear, el, openDialogModal, showToast } from "../ui-kit.js?v=42";

export function openPlacementReviewModal(submissions, { learnerName = "", onReviewed } = {}) {
  const queue = Array.isArray(submissions) ? [...submissions] : [];
  if (queue.length === 0) return;

  openDialogModal({
    eyebrow: learnerName ? `Knowledge check · ${learnerName}` : "Knowledge check review",
    title:
      queue.length === 1
        ? queue[0].domain_name || queue[0].domain_id || "Review knowledge check"
        : `Knowledge checks to confirm (${queue.length})`,
    renderBody: (body, close) => {
      const renderQueue = () => {
        clear(body);
        if (queue.length === 0) {
          close();
          return;
        }

        queue.forEach((sub, idx) => {
          const proposals = sub.proposals || [];
          const decisions = new Map(
            proposals.map((p) => [p.skill_id, clampQuizLevel(p.proposed_level)])
          );

          const rowsWrap = el("div", { class: "slot-body", style: { padding: "0" } });
          proposals.forEach((p) => {
            const defaultLvl = clampQuizLevel(p.proposed_level);
            const overrideLevels = LEVELS_ALL.filter((lvl) => lvl > 2.0);
            const placementGroup = el(
              "optgroup",
              { label: "Knowledge check (0.0 – 2.0)" },
              QUIZ_LEVELS.map((lvl) => {
                const opt = el("option", {
                  value: lvl,
                  text: lvl === 0 ? "0.0 (Skip / Defer)" : `Approve ${formatLevel(lvl)}`,
                });
                if (Number(lvl) === Number(defaultLvl)) opt.selected = true;
                return opt;
              })
            );
            const overrideGroup = el(
              "optgroup",
              { label: "Direct manager override (2.5 – 4.0)" },
              overrideLevels.map((lvl) =>
                el("option", {
                  value: lvl,
                  text: `Override ${formatLevel(lvl)}`,
                })
              )
            );

            const select = el(
              "select",
              {
                class: "metro-select",
                style: { width: "auto", minWidth: "175px" },
                "aria-label": `Approved level for ${p.skill_name || p.skill_id}`,
                onChange: (evt) => {
                  decisions.set(p.skill_id, Number(evt.target.value));
                },
              },
              [placementGroup, overrideGroup]
            );

            const titleRow = el("div", { class: "chip-list", style: { alignItems: "center" } }, [
              el("strong", { text: p.skill_name || p.skill_id }),
              p.score ? el("span", { class: "badge accent tabular", text: `Score ${p.score}` }) : null,
              p.safety_review_required === true
                ? el("span", { class: "badge warning", text: "Critical risk" })
                : null,
            ]);

            const subNote =
              p.safety_review_required === true
                ? `Proposed: ${formatLevel(defaultLvl)} · Review the critical-risk question together before approving above 1.0`
                : `Proposed: ${formatLevel(defaultLvl)}`;

            rowsWrap.appendChild(
              el(
                "div",
                {
                  class: "metro-list-item",
                  style: {
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "12px",
                    flexWrap: "wrap",
                  },
                },
                [
                  el("div", {}, [
                    titleRow,
                    el("div", { class: "muted-copy", text: subNote }),
                  ]),
                  select,
                ]
              )
            );
          });

          const approveAllBtn = el("button", {
            type: "button",
            class: "metro-btn subtle sm",
            text: "Approve All Proposed",
          });
          const saveBtn = el("button", {
            type: "button",
            class: "metro-btn accent sm",
            text: "Save Decisions",
          });

          const submitReview = async (useProposed) => {
            approveAllBtn.disabled = true;
            saveBtn.disabled = true;
            const payload = proposals.map((p) => ({
              skill_id: p.skill_id,
              approved_level: useProposed
                ? clampQuizLevel(p.proposed_level)
                : Number(decisions.get(p.skill_id) || 0),
            }));
            try {
              await apiFetch(`/api/admin/placements/${sub.id}/review`, {
                method: "POST",
                body: { decisions: payload },
              });
              showToast(
                `Reviewed ${sub.domain_name || sub.domain_id} for ${sub.learner_name || learnerName || "this person"}.`
              );
              queue.splice(idx, 1);
              if (typeof onReviewed === "function") await onReviewed();
              renderQueue();
            } catch (err) {
              showToast(err.message || "Could not save knowledge check review.", "error");
              approveAllBtn.disabled = false;
              saveBtn.disabled = false;
            }
          };

          approveAllBtn.addEventListener("click", () => submitReview(true));
          saveBtn.addEventListener("click", () => submitReview(false));

          body.appendChild(
            el("div", { class: "metro-slot", style: { marginBottom: "12px" } }, [
              el("div", { class: "slot-header" }, [
                el("div", { class: "slot-title-group" }, [
                  el("span", { class: "eyebrow", text: formatDate(sub.created_at) }),
                  el("h4", {
                    class: "slot-title",
                    text:
                      queue.length > 1
                        ? `${sub.learner_name || learnerName || `Learner #${sub.learner_id}`} · ${sub.domain_name || sub.domain_id}`
                        : `${proposals.length} skill${proposals.length === 1 ? "" : "s"} proposed`,
                  }),
                ]),
                el("div", { class: "card-actions-row" }, [approveAllBtn, saveBtn]),
              ]),
              rowsWrap,
            ])
          );
        });
      };

      renderQueue();
    },
  });
}
