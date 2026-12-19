const params = new URLSearchParams(location.search);
const fromQuery = params.get("api");
if (fromQuery) localStorage.setItem("harness.apiBase", fromQuery);
const stored = localStorage.getItem("harness.apiBase") || "";
const configured = (window.HARNESS_CONFIG && window.HARNESS_CONFIG.apiBase) || "";
export const apiBase = String(fromQuery || stored || configured || "").replace(/\/+$/, "");

export async function api(path, body) {
  const res = await fetch(apiBase + path, body === undefined
    ? undefined
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let data = {};
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) throw new Error(data.error || res.statusText || "Request failed");
  return data;
}

export function openEvents(path) {
  return new EventSource(apiBase + path);
}
