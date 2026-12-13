/**
 * WorkCurriculum — Shared Scale, Resource & Knowledge-Check Constants/Helpers
 */

export const LEVELS_ALL = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0];
export const QUIZ_LEVELS = [0.0, 0.5, 1.0, 1.5, 2.0];

// Half-step reference tables (plain declarative adult voice). Pack-authored
// `scale[*].label` stays authoritative; these are skill_type-keyed fallbacks.
export const HALF_STEP_GUIDE = [
  ["4.0", "Advanced. Transfers the skill to new situations, improves the system, or coaches others. Unlocks Peer Mentor sign-off up to 3.0."],
  ["3.5", "Meets all 3.0 criteria and shows partial success on 4.0 criteria."],
  ["3.0", "Proficient. Meets all 3.0 criteria independently, with no major errors or omissions. Self-chosen checklists and tools are fine."],
  ["2.5", "Meets all 2.0 criteria and part of 3.0. Needs occasional prompting, or a major error needs safe re-practice before 3.0."],
  ["2.0", "Foundations. Meets all 2.0 criteria independently: the key rules and basics."],
  ["1.5", "Meets some, but not all, 2.0 criteria independently."],
  ["1.0", "With coaching, succeeds on 2.0 foundations or completes 3.0 steps with step-by-step guidance."],
  ["0.5", "With coaching, recognizes or completes some 2.0 basics."],
  ["0.0", "Not started, or no success yet even with coaching."],
];

export const HALF_STEP_GUIDE_WORK = [
  ["4.0", "Advanced. Transfers the work to new contexts, systematizes it, or mentors others."],
  ["3.5", "Entrusted on this class of work, with partial success on 4.0 criteria."],
  ["3.0", "Entrusted. Does the real work end-to-end independently. Self-chosen checklists, templates, and runbooks are welcome."],
  ["2.5", "Doing the work with review. Building toward solo entrustment."],
  ["2.0", "Foundations. Cleared for supervised work."],
  ["1.5", "Meets some, but not all, 2.0 criteria independently."],
  ["1.0", "With direct pairing, completes the steps."],
  ["0.5", "With direct pairing, recognizes or completes some basics."],
  ["0.0", "Not started, or no success yet even with direct pairing."],
];

export function halfStepGuideFor(skillType) {
  return skillType === "work_activity" ? HALF_STEP_GUIDE_WORK : HALF_STEP_GUIDE;
}

// Fallback tier labels, used only when a pack tier has no `label`.
export const TIER_FALLBACK_LABELS = {
  capability: { "2.0": "Foundations", "3.0": "Proficient", "4.0": "Advanced" },
  habit: { "2.0": "Foundations", "3.0": "Proficient", "4.0": "Advanced" },
  work_activity: { "2.0": "Foundations", "3.0": "Entrusted", "4.0": "Advanced" },
};

export function tierFallbackLabel(skillType, key) {
  const map = TIER_FALLBACK_LABELS[skillType] || TIER_FALLBACK_LABELS.capability;
  return map[key] || "";
}

export const SKILL_TYPE_CHIP_LABELS = {
  habit: "Habit experiment",
  work_activity: "Applied work",
};

export const RESOURCE_MODALITY_LABELS = {
  book: "Book",
  video: "Video",
  guide: "Guide",
  interactive: "Interactive",
  runbook: "Runbook",
  sandbox: "Sandbox",
  internal: "Internal",
};

export const EXPERIENCE_LEVEL_LABELS = {
  foundational: "Foundational",
  practitioner: "Practitioner",
  senior: "Senior",
  "all-levels": "All levels",
};

export function formatExperienceLevel(level) {
  const key = String(level || "").trim().toLowerCase();
  return EXPERIENCE_LEVEL_LABELS[key] || "";
}

export function isIndividualTrack(entity) {
  return Boolean(entity && (entity.is_individual || entity.pack_scope === "individual"));
}

export function formatSkillTierWord(skillType, level) {
  const lvl = Number(level || 0);
  const isWork = skillType === "work_activity";
  if (lvl >= 4.0) return "Advanced";
  if (lvl >= 3.0) return isWork ? "Entrusted" : "Proficient";
  if (isWork && lvl === 2.5) return "With review";
  if (lvl >= 2.0) return "Foundations";
  if (lvl > 0) return "In progress";
  return "Available";
}

export function formatAuthorityLabel(authority) {
  const key = String(authority || "").toLowerCase();
  if (key === "line") return "Manager";
  if (key === "guide") return "Org Admin";
  if (key === "peer" || key === "mentor") return "Peer Mentor";
  return "Manager";
}

export function formatLevel(val) {
  const num = Number(val || 0);
  return Number.isFinite(num) ? num.toFixed(1) : "0.0";
}

export function formatDate(isoStr) {
  if (!isoStr) return "—";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return String(isoStr);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function clampQuizLevel(val) {
  const num = Number(val);
  if (!Number.isFinite(num) || num <= 0) return 0.0;
  const clamped = Math.min(2.0, Math.max(0.0, num));
  return Math.round(clamped * 2) / 2;
}

export function isSafeHttpsUrl(rawUrl) {
  if (typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export function formatModalityLabel(type) {
  const key = String(type || "").toLowerCase();
  return RESOURCE_MODALITY_LABELS[key] || "Resource";
}

export function formatCoversLevels(levels) {
  if (!Array.isArray(levels) || levels.length === 0) return "";
  const cleaned = levels
    .map((l) => String(l).trim())
    .filter(Boolean)
    .sort((a, b) => Number(a) - Number(b));
  if (cleaned.length === 0) return "";
  if (cleaned.length === 1) return cleaned[0];
  const isContiguous =
    (cleaned.length === 2 && Number(cleaned[1]) - Number(cleaned[0]) <= 1.0) ||
    (cleaned.length === 3 && cleaned[0] === "2.0" && cleaned[1] === "3.0" && cleaned[2] === "4.0");
  return isContiguous ? `${cleaned[0]}–${cleaned[cleaned.length - 1]}` : cleaned.join(", ");
}

export function getQuestionOptionKey(opt, origIdx) {
  if (opt && opt.id != null && String(opt.id) !== "") {
    return String(opt.id);
  }
  return String(origIdx);
}

export function shuffleQuestionOptions(options) {
  const list = Array.isArray(options)
    ? options.map((opt, origIdx) => ({
        ...(opt && typeof opt === "object" ? opt : { label: String(opt || "") }),
        _optKey: getQuestionOptionKey(opt, origIdx),
      }))
    : [];
  const regular = list.filter((opt) => opt.is_unsure !== true);
  const unsure = list.filter((opt) => opt.is_unsure === true);
  for (let i = regular.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    const tmp = regular[i];
    regular[i] = regular[j];
    regular[j] = tmp;
  }
  return [...regular, ...unsure];
}

export function scoreSkillCheck(questions, selectedOptionByQId) {
  const list = Array.isArray(questions) ? questions : [];
  const total = list.length;
  let correct = 0;
  let safetyReviewRequired = false;

  const items = list.map((q) => {
    const chosenId = selectedOptionByQId.get(q.id);
    const opts = Array.isArray(q.options) ? q.options : [];
    const chosenOpt =
      chosenId != null
        ? opts.find((o, origIdx) => o && getQuestionOptionKey(o, origIdx) === String(chosenId)) || null
        : null;
    const correctOpt = opts.find((o) => o && o.correct === true) || null;
    const isCorrect = Boolean(chosenOpt && chosenOpt.correct === true);
    const isUnsure = Boolean(!chosenOpt || chosenOpt.is_unsure === true);
    if (isCorrect) {
      correct += 1;
    } else if (q.critical_safety === true) {
      safetyReviewRequired = true;
    }
    return {
      question: q,
      chosenOpt,
      correctOpt,
      isCorrect,
      isUnsure,
      criticalSafetyMissed: !isCorrect && q.critical_safety === true,
    };
  });

  let proposed = 0.0;
  if (total === 3) {
    proposed = [0.0, 0.5, 1.5, 2.0][correct] ?? 0.0;
  } else if (total === 4) {
    proposed = [0.0, 0.5, 1.0, 1.5, 2.0][correct] ?? 0.0;
  } else if (total > 0) {
    proposed = Math.min(2.0, Math.round((correct / total) * 4) / 2);
  }

  if (safetyReviewRequired) {
    proposed = Math.min(proposed, 1.0);
  }
  proposed = clampQuizLevel(proposed);

  return {
    correct,
    total,
    score: `${correct}/${total}`,
    proposed_level: proposed,
    safety_review_required: safetyReviewRequired,
    items,
  };
}
