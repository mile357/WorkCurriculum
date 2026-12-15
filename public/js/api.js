/**
 * WorkCurriculum — Fetch Wrapper & Global 401 Session-Expiry Hook
 */

let sessionExpiredHandler = null;
let sessionExpiryInFlight = false;

export function setSessionExpiredHandler(fn) {
  sessionExpiredHandler = typeof fn === "function" ? fn : null;
}

function isExcludedFromSessionExpiry(url) {
  const pathOnly = String(url || "").split("?")[0];
  if (pathOnly.startsWith("/api/auth/")) {
    return true;
  }
  if (pathOnly === "/api/me/password" || pathOnly === "/api/me/mfa/totp") {
    return true;
  }
  return false;
}

export async function apiFetch(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  const rawBody = options.body;
  let body = rawBody;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const res = await fetch(url, {
    credentials: "same-origin",
    cache: "no-store",
    ...options,
    headers,
    body,
  });
  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text };
    }
  }
  if (!res.ok) {
    const msg = (data && data.error) || `Request failed (${res.status})`;
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;

    if (
      res.status === 401 &&
      !isExcludedFromSessionExpiry(url) &&
      typeof sessionExpiredHandler === "function" &&
      !sessionExpiryInFlight
    ) {
      err.sessionExpired = true;
      sessionExpiryInFlight = true;
      Promise.resolve()
        .then(() => sessionExpiredHandler(err))
        .catch(() => {
          // ignore handler errors
        })
        .finally(() => {
          sessionExpiryInFlight = false;
        });
    }

    throw err;
  }
  return data || {};
}

// ============================================================================
// M4 Scoped Curricula, Encrypted DB Packs, Bundle Import & Individual Clones
// ============================================================================

export async function fetchDbPacks(opts = {}) {
  const params = new URLSearchParams();
  const scope = opts.scope;
  const ownerUserId = opts.ownerUserId ?? opts.owner_user_id;
  if (scope) params.set("scope", String(scope));
  if (ownerUserId != null && ownerUserId !== "") {
    params.set("owner_user_id", String(ownerUserId));
  }
  const qs = params.toString();
  return apiFetch(`/api/curricula/db-packs${qs ? `?${qs}` : ""}`);
}

export async function importCurriculumBundle(opts = {}) {
  const body = {
    bundle: opts.bundle,
    scope: opts.scope || "shared_db",
    commit: Boolean(opts.commit),
  };
  const ownerUserId = opts.ownerUserId ?? opts.owner_user_id;
  const expectedRevision = opts.expectedRevision ?? opts.expected_revision;
  const assignTo = opts.assignTo ?? opts.assign_to;
  if (ownerUserId != null && ownerUserId !== "") {
    body.owner_user_id = Number(ownerUserId);
  }
  if (expectedRevision != null && expectedRevision !== "") {
    body.expected_revision = Number(expectedRevision);
  }
  if (assignTo != null) {
    body.assign_to = assignTo;
  }
  return apiFetch("/api/curricula/import", {
    method: "POST",
    body,
  });
}

export async function cloneSkillToIndividual(opts = {}) {
  const ownerUserId = opts.ownerUserId ?? opts.owner_user_id;
  const sourceSkillId = opts.sourceSkillId ?? opts.source_skill_id;
  const packId = opts.packId ?? opts.pack_id;
  const expectedRevision = opts.expectedRevision ?? opts.expected_revision;
  const overrides = opts.overrides;

  const body = {
    owner_user_id: Number(ownerUserId),
    source_skill_id: String(sourceSkillId || ""),
  };
  if (packId) body.pack_id = String(packId);
  if (expectedRevision != null && expectedRevision !== "") {
    body.expected_revision = Number(expectedRevision);
  }
  if (overrides && typeof overrides === "object") {
    body.overrides = overrides;
  }
  return apiFetch("/api/curricula/db-packs/clone-skill", {
    method: "POST",
    body,
  });
}

export async function fetchCurriculumAssignments(opts = {}) {
  const normalized =
    typeof opts === "string" ? { packId: opts } : opts && typeof opts === "object" ? opts : {};
  const params = new URLSearchParams();
  const packId = normalized.packId ?? normalized.pack_id;
  const includeRevoked = normalized.includeRevoked ?? normalized.include_revoked;
  if (packId) params.set("pack_id", String(packId));
  if (includeRevoked) params.set("include_revoked", "1");
  const qs = params.toString();
  return apiFetch(`/api/curricula/assignments${qs ? `?${qs}` : ""}`);
}

export async function createCurriculumAssignment(payload = {}) {
  const src = payload && typeof payload === "object" ? payload : {};
  const packId = src.packId ?? src.pack_id ?? "";
  const targetType = src.targetType ?? src.target_type ?? "";
  const targetUserId = src.targetUserId ?? src.target_user_id;
  const targetUserIds = src.targetUserIds ?? src.target_user_ids;

  const body = {
    pack_id: String(packId),
    target_type: String(targetType),
  };
  if (Array.isArray(targetUserIds)) {
    body.target_user_ids = targetUserIds.map((id) => Number(id));
  } else if (targetUserId != null && targetUserId !== "") {
    body.target_user_id = Number(targetUserId);
  }
  return apiFetch("/api/curricula/assignments", {
    method: "POST",
    body,
  });
}

export async function revokeCurriculumAssignment(assignmentId) {
  return apiFetch(`/api/curricula/assignments/${encodeURIComponent(assignmentId)}`, {
    method: "DELETE",
  });
}

export async function searchPeople(opts = {}) {
  const src = opts && typeof opts === "object" ? opts : {};
  const params = new URLSearchParams();
  const scope = src.scope || "subtree";
  const query = src.q ?? src.query ?? "";
  const skillId = src.skillId ?? src.skill_id;
  const limit = src.limit;
  const managersOnly = src.managersOnly ?? src.managers_only;
  const assignableOnly = src.assignableOnly ?? src.assignable_only;
  params.set("scope", String(scope));
  params.set("q", String(query));
  if (skillId) params.set("skill_id", String(skillId));
  if (limit != null && limit !== "") params.set("limit", String(Number(limit)));
  if (managersOnly) params.set("managers_only", "1");
  if (assignableOnly) params.set("assignable_only", "1");
  return apiFetch(`/api/people/search?${params.toString()}`);
}
