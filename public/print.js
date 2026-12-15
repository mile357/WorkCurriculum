/**
 * WorkCurriculum — CSP-Safe Printable 0.0–4.0 Proficiency Skill Sheet
 */

import {
  RESOURCE_MODALITY_LABELS,
  formatExperienceLevel,
  halfStepGuideFor,
  isIndividualTrack,
  isSafeHttpsUrl,
  tierFallbackLabel,
} from "./js/constants.js?v=47";

function escHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getSafeHttpsUrl(rawUrl) {
  return isSafeHttpsUrl(rawUrl) ? String(rawUrl).trim() : "";
}

function renderResourcesFooter(resources) {
  if (!Array.isArray(resources) || resources.length === 0) return "";
  const rows = resources
    .filter((r) => r && typeof r === "object" && r.title)
    .map((r) => {
      const typeKey = String(r.type || "").toLowerCase();
      const typeLabel = RESOURCE_MODALITY_LABELS[typeKey] || "Resource";
      const author = r.author_or_source ? ` — ${escHtml(r.author_or_source)}` : "";
      const metaParts = [];
      const expLabel = formatExperienceLevel(r.experience_level);
      if (expLabel) metaParts.push(escHtml(expLabel));
      if (r.duration_or_scope) metaParts.push(escHtml(r.duration_or_scope));
      if (r.isbn) metaParts.push(`ISBN ${escHtml(r.isbn)}`);
      if (r.co_review_recommended === true) metaParts.push("Discuss with your manager");
      const metaHtml = metaParts.length ? ` <span class="res-meta">(${metaParts.join(" · ")})</span>` : "";
      const safeUrl = getSafeHttpsUrl(r.url);
      const urlHtml = safeUrl ? `<div class="res-url">${escHtml(safeUrl)}</div>` : "";
      return `<li><span class="res-tag">${escHtml(typeLabel)}</span> <strong>${escHtml(r.title)}</strong>${author}${metaHtml}${urlHtml}</li>`;
    })
    .join("");

  if (!rows) return "";
  return `
      <section class="resources-block">
        <h2>Resources</h2>
        <ul class="resources-list">${rows}</ul>
      </section>
  `;
}

function renderTierSection(levelKey, fallbackLabel, tierData) {
  // Pack-authored tier label is authoritative; the fallback is skill_type-keyed.
  const label = (tierData && tierData.label) || fallbackLabel;
  const criteria = Array.isArray(tierData && tierData.criteria) ? tierData.criteria : [];
  const itemsHtml =
    criteria.length > 0
      ? criteria
          .map(
            (item) =>
              `<li><span class="box" aria-hidden="true"></span><span>${escHtml(item)}</span></li>`
          )
          .join("")
      : `<li><span class="box" aria-hidden="true"></span><span>No criteria specified.</span></li>`;

  return `
    <section class="tier-block">
      <div class="tier-head">
        <span class="tier-score">${escHtml(levelKey)}</span>
        <span class="tier-title">${escHtml(label)}</span>
      </div>
      <ul class="criteria-list">${itemsHtml}</ul>
    </section>
  `;
}

function renderWorkContextsBlock(skill) {
  const contexts = Array.isArray(skill && skill.work_context)
    ? skill.work_context.map((item) => String(item || "").trim()).filter(Boolean)
    : [];
  if (contexts.length === 0) return "";
  const eff = Number(skill && skill.effective_level);
  let statusNote = "Unlocks at 2.0 Foundations";
  if (Number.isFinite(eff) && eff >= 3.0) {
    statusNote = "Entrusted (3.0+)";
  } else if (Number.isFinite(eff) && eff === 2.5) {
    statusNote = "With review (2.5)";
  } else if (Number.isFinite(eff) && eff >= 2.0) {
    statusNote = "Cleared for supervised work (2.0+)";
  }
  const items = contexts
    .map((c) => `<li><span class="box" aria-hidden="true"></span><span>${escHtml(c)}</span></li>`)
    .join("");
  return `
      <section class="work-context-block">
        <div class="work-context-head">
          <h2>Applied Work Contexts (2.0+)</h2>
          <span class="work-context-status">${escHtml(statusNote)}</span>
        </div>
        <ul class="criteria-list">${items}</ul>
      </section>
  `;
}

function buildWorksheetBody(skill, domain, learnerName) {
  const domainName = (domain && domain.name) || (skill && skill.domain_id) || "WorkCurriculum";
  const ringLabel = domain && domain.ring ? `Ring ${domain.ring}` : "";
  const skillName = (skill && skill.name) || "Skill";
  const summary = (skill && skill.summary) || "";
  const scale = (skill && skill.scale) || {};
  const nameDisplay = learnerName ? escHtml(learnerName) : "______________________________";
  const skillType = skill && skill.skill_type;
  const isWork = skillType === "work_activity";
  const isIndividual = isIndividualTrack(skill) || isIndividualTrack(domain);
  const peerMentorable = skill && skill.peer_mentorable !== false && !isIndividual;

  let currentLvl = "____";
  if (skill && typeof skill.effective_level === "number") {
    const lvlStr = skill.effective_level.toFixed(1);
    if (isWork && skill.effective_level === 2.5) {
      currentLvl = `${lvlStr} (With review)`;
    } else if (isWork && skill.effective_level >= 3.0 && skill.effective_level < 4.0) {
      currentLvl = `${lvlStr} (Entrusted)`;
    } else {
      currentLvl = lvlStr;
    }
  }

  const guideRows = halfStepGuideFor(skillType).map(
    ([score, desc]) =>
      `<tr><td class="g-score">${escHtml(score)}</td><td>${escHtml(desc)}</td></tr>`
  ).join("");

  const privateBadgeHtml = isIndividual
    ? `<span class="private-track-badge"><svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 7V5a3 3 0 0 1 6 0v2"></path><rect x="3.2" y="7" width="9.6" height="7" rx="1.6"></rect></svg> Private individual track</span>`
    : "";

  const tier3Fallback = isWork ? "Entrusted (3.0)" : tierFallbackLabel(skillType, "3.0");

  const signoffNoteHtml = peerMentorable
    ? `Two distinct Peer Mentors (4.0) may sign off up to <strong>3.0</strong>. Levels <strong>3.5</strong> and <strong>4.0</strong> require a manager.`
    : `<strong>Manager sign-off only.</strong> This skill is endorsed directly by a manager (0.5–4.0).`;

  const signoffGridHtml = peerMentorable
    ? `
        <div class="signoff-grid">
          <div class="signoff-card">
            <div class="signoff-role">Peer Mentor 1 (max 3.0)</div>
            <div class="line-field"><span>Approver name:</span><span class="rule"></span></div>
            <div class="line-field"><span>Level recorded:</span><span class="rule"></span></div>
            <div class="line-field"><span>Date &amp; initials:</span><span class="rule"></span></div>
          </div>
          <div class="signoff-card">
            <div class="signoff-role">Peer Mentor 2 (max 3.0)</div>
            <div class="line-field"><span>Approver name:</span><span class="rule"></span></div>
            <div class="line-field"><span>Level recorded:</span><span class="rule"></span></div>
            <div class="line-field"><span>Date &amp; initials:</span><span class="rule"></span></div>
          </div>
          <div class="signoff-card">
            <div class="signoff-role">Manager (0.5–4.0)</div>
            <div class="line-field"><span>Manager name:</span><span class="rule"></span></div>
            <div class="line-field"><span>Level recorded:</span><span class="rule"></span></div>
            <div class="line-field"><span>Date &amp; initials:</span><span class="rule"></span></div>
          </div>
        </div>`
    : `
        <div class="signoff-grid signoff-grid--single">
          <div class="signoff-card">
            <div class="signoff-role">Manager (0.5–4.0)</div>
            <div class="line-field"><span>Manager name:</span><span class="rule"></span></div>
            <div class="line-field"><span>Level recorded:</span><span class="rule"></span></div>
            <div class="line-field"><span>Date &amp; initials:</span><span class="rule"></span></div>
          </div>
        </div>`;

  return `
    <div class="sheet">
      <header class="sheet-header">
        <div>
          <div class="eyebrow">${escHtml(domainName)}${ringLabel ? ` · ${escHtml(ringLabel)}` : ""}${privateBadgeHtml ? ` ${privateBadgeHtml}` : ""}</div>
          <h1>${escHtml(skillName)}</h1>
          ${summary ? `<p class="summary">${escHtml(summary)}</p>` : ""}
        </div>
        <div class="meta-box">
          <div class="meta-row"><span>Name:</span><strong>${nameDisplay}</strong></div>
          <div class="meta-row"><span>Current level:</span><strong>${escHtml(currentLvl)}</strong></div>
          <div class="meta-row"><span>Date:</span><strong>__________________</strong></div>
        </div>
      </header>

      ${renderWorkContextsBlock(skill)}

      <div class="tiers-grid">
        ${renderTierSection("2.0", tierFallbackLabel(skillType, "2.0"), scale["2.0"])}
        ${renderTierSection("3.0", tier3Fallback, scale["3.0"])}
        ${renderTierSection("4.0", tierFallbackLabel(skillType, "4.0"), scale["4.0"])}
      </div>

      <section class="guide-block">
        <h2>0.0–4.0 proficiency reference</h2>
        <table class="guide-table">
          <tbody>${guideRows}</tbody>
        </table>
      </section>

      <section class="signoff-block">
        <h2>Sign-off (record in app)</h2>
        <p class="signoff-note">${signoffNoteHtml}</p>
        ${signoffGridHtml}
      </section>
      ${renderResourcesFooter(skill && skill.resources)}
    </div>
  `;
}

const PRINT_STYLES = `
  @page { size: letter portrait; margin: 0.5in; }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #111111;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    font-size: 10.5pt;
    line-height: 1.38;
  }
  .print-toolbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 10px 18px;
    background: #f3f4f6;
    border-bottom: 1px solid #d1d5db;
    font-size: 13px;
    color: #374151;
  }
  .sheet {
    max-width: 7.5in;
    margin: 0 auto;
    padding: 14px 18px;
  }
  .sheet-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 16px;
    border-bottom: 2px solid #111111;
    padding-bottom: 10px;
    margin-bottom: 12px;
  }
  .eyebrow {
    font-size: 9pt;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #444444;
    margin-bottom: 3px;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }
  .private-track-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 7.5pt;
    font-weight: 700;
    text-transform: none;
    letter-spacing: 0.02em;
    border: 1px solid #222222;
    padding: 1px 6px;
    border-radius: 3px;
    color: #111111;
    background: #f5f5f5;
  }
  .work-context-block {
    border: 1.2px solid #222222;
    background: #fafafa;
    padding: 7px 10px;
    margin-bottom: 10px;
    break-inside: avoid;
  }
  .work-context-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    border-bottom: 1px solid #cccccc;
    padding-bottom: 4px;
    margin-bottom: 5px;
  }
  .work-context-head h2 {
    margin: 0;
    font-size: 9.5pt;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .work-context-status {
    font-size: 8.5pt;
    font-weight: 700;
    color: #222222;
  }
  h1 {
    margin: 0 0 4px 0;
    font-size: 18pt;
    line-height: 1.15;
    color: #000000;
  }
  .summary {
    margin: 0;
    font-size: 10pt;
    color: #333333;
  }
  .meta-box {
    min-width: 210px;
    border: 1px solid #222222;
    padding: 7px 10px;
    font-size: 9.5pt;
  }
  .meta-row {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 3px;
  }
  .meta-row:last-child { margin-bottom: 0; }
  .tiers-grid {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-bottom: 12px;
  }
  .tier-block {
    border: 1.2px solid #222222;
    padding: 8px 10px;
    break-inside: avoid;
  }
  .tier-head {
    display: flex;
    align-items: baseline;
    gap: 8px;
    border-bottom: 1px solid #cccccc;
    padding-bottom: 4px;
    margin-bottom: 6px;
  }
  .tier-score {
    display: inline-block;
    font-weight: 800;
    font-size: 11pt;
    border: 1.5px solid #111111;
    padding: 1px 6px;
  }
  .tier-title {
    font-weight: 700;
    font-size: 10.5pt;
  }
  .criteria-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .criteria-list li {
    display: flex;
    align-items: flex-start;
    gap: 7px;
  }
  .box {
    display: inline-block;
    width: 11px;
    height: 11px;
    min-width: 11px;
    border: 1.4px solid #111111;
    margin-top: 2px;
  }
  .guide-block {
    margin-bottom: 12px;
    break-inside: avoid;
  }
  .guide-block h2,
  .signoff-block h2,
  .resources-block h2 {
    margin: 0 0 5px 0;
    font-size: 10.5pt;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .guide-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 8.8pt;
  }
  .guide-table td {
    border: 1px solid #bbbbbb;
    padding: 3px 6px;
    vertical-align: top;
  }
  .g-score {
    width: 44px;
    font-weight: 700;
    text-align: center;
  }
  .signoff-block {
    border-top: 2px solid #111111;
    padding-top: 8px;
    break-inside: avoid;
  }
  .signoff-note {
    margin: 0 0 8px 0;
    font-size: 8.8pt;
    color: #333333;
  }
  .signoff-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
  }
  .signoff-grid--single {
    grid-template-columns: minmax(0, 280px);
  }
  .signoff-card {
    border: 1.2px solid #222222;
    padding: 7px 8px;
  }
  .signoff-role {
    font-size: 8.5pt;
    font-weight: 700;
    margin-bottom: 6px;
    border-bottom: 1px solid #dddddd;
    padding-bottom: 3px;
  }
  .line-field {
    display: flex;
    align-items: flex-end;
    gap: 4px;
    font-size: 8.5pt;
    margin-top: 7px;
  }
  .rule {
    flex: 1;
    border-bottom: 1px solid #333333;
    min-height: 11px;
  }
  .resources-block {
    margin-top: 10px;
    border: 1px solid #888888;
    padding: 7px 10px;
    background: #fafafa;
    break-inside: avoid;
  }
  .resources-block h2 {
    font-size: 9pt;
    margin-bottom: 4px;
    color: #222222;
  }
  .resources-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 8.3pt;
    line-height: 1.3;
  }
  .res-tag {
    display: inline-block;
    font-size: 7.5pt;
    font-weight: 700;
    text-transform: uppercase;
    border: 1px solid #555555;
    padding: 0 4px;
    margin-right: 3px;
  }
  .res-meta {
    color: #444444;
  }
  .res-url {
    font-family: ui-monospace, Menlo, Consolas, monospace;
    font-size: 7.5pt;
    color: #333333;
    word-break: break-all;
    margin-top: 1px;
  }
  @media print {
    .print-toolbar { display: none !important; }
    .sheet { padding: 0; max-width: none; }
  }
`;

export function printProficiencyScale(skill, domain, learnerName) {
  if (!skill) return;

  const title = `${skill.name || "Skill"} — Skill sheet`;
  const bodyHtml = buildWorksheetBody(skill, domain, learnerName);

  const docHtml = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
  <title>${escHtml(title)}</title>
  <style>${PRINT_STYLES}</style>
</head>
<body>
  <div class="print-toolbar">
    <span><strong>WorkCurriculum · Skill sheet</strong> — ${escHtml(skill.name || "")}</span>
    <span>Use Ctrl+P / Cmd+P if the print dialog does not open automatically.</span>
  </div>
  ${bodyHtml}
</body>
</html>`;

  const blob = new Blob([docHtml], { type: "text/html;charset=utf-8" });
  const blobUrl = URL.createObjectURL(blob);
  let opened = null;

  try {
    opened = window.open(blobUrl, "_blank");
  } catch (e) {
    opened = null;
  }

  if (opened) {
    const triggerPrint = () => {
      try {
        opened.focus();
        opened.print();
      } catch (e) {
        // User can trigger print manually from the opened tab
      }
    };
    if (opened.document && opened.document.readyState === "complete") {
      setTimeout(triggerPrint, 60);
    } else {
      opened.addEventListener("load", triggerPrint);
    }
    setTimeout(() => URL.revokeObjectURL(blobUrl), 60000);
    return;
  }

  URL.revokeObjectURL(blobUrl);

  // Fallback for popup-blocked kiosks/tablets: render inside an isolated @media print root and clean up afterward
  const fallbackRoot = document.getElementById("printFallbackRoot");
  if (fallbackRoot) {
    const scopedStyles = `
      @media print {
        #printFallbackRoot {
          display: block !important;
          background: #ffffff;
          color: #111111;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
          font-size: 10.5pt;
          line-height: 1.38;
        }
        #printFallbackRoot .sheet { max-width: none; margin: 0; padding: 0; }
        #printFallbackRoot .sheet-header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; border-bottom: 2px solid #111111; padding-bottom: 10px; margin-bottom: 12px; }
        #printFallbackRoot .eyebrow { font-size: 9pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; color: #444444; margin-bottom: 3px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
        #printFallbackRoot .private-track-badge { display: inline-flex; align-items: center; gap: 4px; font-size: 7.5pt; font-weight: 700; text-transform: none; letter-spacing: 0.02em; border: 1px solid #222222; padding: 1px 6px; border-radius: 3px; color: #111111; background: #f5f5f5; }
        #printFallbackRoot .work-context-block { border: 1.2px solid #222222; background: #fafafa; padding: 7px 10px; margin-bottom: 10px; break-inside: avoid; }
        #printFallbackRoot .work-context-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; border-bottom: 1px solid #cccccc; padding-bottom: 4px; margin-bottom: 5px; }
        #printFallbackRoot .work-context-head h2 { margin: 0; font-size: 9.5pt; text-transform: uppercase; letter-spacing: 0.04em; }
        #printFallbackRoot .work-context-status { font-size: 8.5pt; font-weight: 700; color: #222222; }
        #printFallbackRoot h1 { margin: 0 0 4px 0; font-size: 18pt; line-height: 1.15; color: #000000; }
        #printFallbackRoot .summary { margin: 0; font-size: 10pt; color: #333333; }
        #printFallbackRoot .meta-box { min-width: 210px; border: 1px solid #222222; padding: 7px 10px; font-size: 9.5pt; }
        #printFallbackRoot .meta-row { display: flex; justify-content: space-between; gap: 8px; margin-bottom: 3px; }
        #printFallbackRoot .meta-row:last-child { margin-bottom: 0; }
        #printFallbackRoot .tiers-grid { display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px; }
        #printFallbackRoot .tier-block { border: 1.2px solid #222222; padding: 8px 10px; break-inside: avoid; }
        #printFallbackRoot .tier-head { display: flex; align-items: baseline; gap: 8px; border-bottom: 1px solid #cccccc; padding-bottom: 4px; margin-bottom: 6px; }
        #printFallbackRoot .tier-score { display: inline-block; font-weight: 800; font-size: 11pt; border: 1.5px solid #111111; padding: 1px 6px; }
        #printFallbackRoot .tier-title { font-weight: 700; font-size: 10.5pt; }
        #printFallbackRoot .criteria-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
        #printFallbackRoot .criteria-list li { display: flex; align-items: flex-start; gap: 7px; }
        #printFallbackRoot .box { display: inline-block; width: 11px; height: 11px; min-width: 11px; border: 1.4px solid #111111; margin-top: 2px; }
        #printFallbackRoot .guide-block { margin-bottom: 12px; break-inside: avoid; }
        #printFallbackRoot .guide-block h2, #printFallbackRoot .signoff-block h2, #printFallbackRoot .resources-block h2 { margin: 0 0 5px 0; font-size: 10.5pt; text-transform: uppercase; letter-spacing: 0.04em; }
        #printFallbackRoot .guide-table { width: 100%; border-collapse: collapse; font-size: 8.8pt; }
        #printFallbackRoot .guide-table td { border: 1px solid #bbbbbb; padding: 3px 6px; vertical-align: top; }
        #printFallbackRoot .g-score { width: 44px; font-weight: 700; text-align: center; }
        #printFallbackRoot .signoff-block { border-top: 2px solid #111111; padding-top: 8px; break-inside: avoid; }
        #printFallbackRoot .signoff-note { margin: 0 0 8px 0; font-size: 8.8pt; color: #333333; }
        #printFallbackRoot .signoff-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
        #printFallbackRoot .signoff-grid--single { grid-template-columns: minmax(0, 280px); }
        #printFallbackRoot .signoff-card { border: 1.2px solid #222222; padding: 7px 8px; }
        #printFallbackRoot .signoff-role { font-size: 8.5pt; font-weight: 700; margin-bottom: 6px; border-bottom: 1px solid #dddddd; padding-bottom: 3px; }
        #printFallbackRoot .line-field { display: flex; align-items: flex-end; gap: 4px; font-size: 8.5pt; margin-top: 7px; }
        #printFallbackRoot .rule { flex: 1; border-bottom: 1px solid #333333; min-height: 11px; }
        #printFallbackRoot .resources-block { margin-top: 10px; border: 1px solid #888888; padding: 7px 10px; background: #fafafa; break-inside: avoid; }
        #printFallbackRoot .resources-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: 8.3pt; line-height: 1.3; }
        #printFallbackRoot .res-tag { display: inline-block; font-size: 7.5pt; font-weight: 700; text-transform: uppercase; border: 1px solid #555555; padding: 0 4px; margin-right: 3px; }
        #printFallbackRoot .res-meta { color: #444444; }
        #printFallbackRoot .res-url { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 7.5pt; color: #333333; word-break: break-all; margin-top: 1px; }
      }
    `;
    const cleanup = () => {
      fallbackRoot.replaceChildren();
    };
    window.addEventListener("afterprint", cleanup, { once: true });
    setTimeout(cleanup, 60000);
    fallbackRoot.innerHTML = `<style>${scopedStyles}</style>${bodyHtml}`;
    window.print();
  }
}
