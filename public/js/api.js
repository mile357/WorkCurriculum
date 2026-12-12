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
