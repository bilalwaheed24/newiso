// Auth lives in an httpOnly cookie set by the server; the browser sends it
// automatically (same origin). We never read the token in JS.
const OFFLINE = "We can't reach the panel right now. Check your internet connection and try again.";
function offline() { const e = new Error(OFFLINE); e.status = 0; throw e; }

export function api(path, { method = "GET", body } = {}) {
  return fetch(path, {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  }).then((r) => handle(r, path), offline);
}

export function apiForm(path, formData) {
  return fetch(path, {
    method: "POST", credentials: "same-origin", body: formData,
  }).then((r) => handle(r, path), offline);
}

// Plain-word messages for people who do not know HTTP codes.
export const PLAIN_ERRORS = {
  401: "Your session has ended. Please sign in again.",
  403: "You don't have permission to do that.",
  404: "We couldn't find that. It may have been removed.",
  413: "That file is too large.",
  422: "Some details are missing or not valid. Please check the form.",
  429: "Too many attempts. Please wait a few minutes and try again.",
  500: "Something went wrong on our side. Please try again in a minute.",
  502: "The dialer did not answer. Please try again in a minute.",
  503: "The service is busy. Please try again in a minute.",
};
// set when the server says the session is over, so the sign-in page can say why
let sessionEnded = false;
async function handle(r, path = "") {
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "/api/login" && path !== "/api/me") sessionEnded = true;
  if (!r.ok) {
    const d = typeof data.detail === "string" ? data.detail : "";
    // server messages are already plain for 4xx; never show raw 5xx internals or codes
    const useServer = d && d.length < 200 && r.status < 500 && (r.status !== 401 || path === "/api/login");
    const err = new Error(useServer ? d : (PLAIN_ERRORS[r.status] || "Something went wrong. Please try again."));
    err.status = r.status;
    throw err;
  }
  return data;
}

export function takeSessionEnded() {
  const n = sessionEnded;
  sessionEnded = false;
  return n;
}
