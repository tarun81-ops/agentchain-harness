const params = new URLSearchParams(location.search);
const fromQuery = params.get("api");
if (fromQuery) localStorage.setItem("harness.apiBase", fromQuery);
const stored = localStorage.getItem("harness.apiBase") || "";
const configured = (window.HARNESS_CONFIG && window.HARNESS_CONFIG.apiBase) || "";
export const apiBase = String(fromQuery || stored || configured || "").replace(/\/+$/, "");

// Access token for a publicly hosted backend: read once from ?token=, kept in this browser, removed from the address bar.
if (params.has("token")) {
  localStorage.setItem("harness.token", params.get("token"));
  params.delete("token");
  history.replaceState(null, "", location.pathname + (params.toString() ? "?" + params : "") + location.hash);
}
const token = localStorage.getItem("harness.token") || "";

export async function api(path, body) {
  const headers = token ? { Authorization: "Bearer " + token } : {};
  const res = await fetch(apiBase + path, body === undefined
    ? { headers }
    : { method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error(data.error || res.statusText || "Request failed");
  return data;
}

export function openEvents(path) {
  // EventSource cannot send headers, so the token goes in the query string for the live event stream only.
  return new EventSource(apiBase + path + (token ? (path.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(token) : ""));
}
